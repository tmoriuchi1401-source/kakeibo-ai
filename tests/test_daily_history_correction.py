"""Real existing target/stage/column validator with an isolated daily grid."""
from copy import deepcopy
from hashlib import sha256
import json

import pytest

from app.daily_choices import MARKER as CHOICES_MARKER, render_requests
from app.daily_history_correction import HistoryCorrectionSelection, MARKER
from app.daily_sheets import DailySheets
from app.daily_view import SHEETS
from app.drive_run_state import StateError
from app.monthly_projection import CategoryCatalog, ProjectionError
from test_daily_sheets import Grid
from test_receipt_existing_review import rig


def metadata(*, enabled=True):
    return {'developerMetadata': [dict(metadataKey=key, metadataValue=sha256(b'source').hexdigest())
            for key in ([CHOICES_MARKER, MARKER] if enabled else [CHOICES_MARKER])]}


def daily(store=None, *, enabled=True):
    grid = Grid()
    view = DailySheets(grid, 'source', store)
    view.verify = lambda: metadata(enabled=enabled)
    return view, grid, HistoryCorrectionSelection(view)


def connected(monkeypatch):
    runtime, transport, ai, port, accounting, args, parent, service, before = rig(monkeypatch)
    service.db.sid = runtime.writer.db.sid = 'source'
    view, grid, form = daily(service.store)
    grid.put(64, 2, 'a｜synthetic expense', title='履歴')
    grid.put(65, 2, 1, title='履歴')
    grid.put(61, 2, 'b')  # An old draft is not the selected target.
    grid.put(67, 2, 'retained old draft note')
    grid.put(61, 10, 'REQ-' + 'f' * 32)
    return runtime, transport, ai, port, accounting, service, before, view, grid, form


def test_absent_marker_keeps_existing_render_and_staging_disabled():
    view, grid, form = daily(enabled=False)
    assert view.store is None
    assert form.stage(object()) == dict(history_selection='disabled', financial_write_count=0)
    assert not grid.writes and not grid.gets


@pytest.mark.parametrize('cell', [
    {'userEnteredValue': {'stringValue': 'new draft'}}, {'note': 'retained note'},
    {'dataValidation': {'condition': {'type': 'BOOLEAN'}}},
    {'textFormatRuns': [{'startIndex': 0, 'format': {'bold': True}}]},
    {'chipRuns': [{'startIndex': 0, 'chip': {'personProperties': {'email': 'synthetic@example.test'}}}]},
    {'userEnteredFormat': {'textFormat': {'link': {'uri': 'https://example.test/'}}}},
])
def test_upgrade_stops_over_native_values_notes_validation_and_rich_inputs(cell):
    view, grid, form = daily(enabled=False)
    key = (SHEETS['履歴'][0], 63, 1)
    grid.typed[key] = cell
    grid.data[key] = next(iter(cell.get('userEnteredValue', {}).values()), '')
    with pytest.raises(ProjectionError, match='upgrade_occupied'):
        form.upgrade_requests()
    assert not grid.writes


def test_upgrade_is_only_a_plan_in_the_approved_rectangle_without_new_checkbox():
    view, grid, form = daily(enabled=False)
    requests = form.upgrade_requests()
    assert not grid.writes
    for request in requests:
        assert not set(request) & {'deleteSheet', 'addSheet', 'deleteDimension', 'updateSheetProperties'}
        for value in request.values():
            rect = value.get('range', {})
            if rect:
                assert rect['sheetId'] == SHEETS['履歴'][0]
                assert 62 <= rect['startRowIndex'] < rect['endRowIndex'] <= 70
                assert 0 <= rect['startColumnIndex'] < rect['endColumnIndex'] <= 3
        assert 'BOOLEAN' not in json.dumps(request)


def test_duplicate_or_wrong_source_markers_and_missing_existing_choices_stop():
    view, grid, form = daily()
    for value in ({'developerMetadata': [{'metadataKey': MARKER, 'metadataValue': 'wrong'}]},
                  {'developerMetadata': metadata()['developerMetadata'] * 2},
                  {'developerMetadata': [metadata()['developerMetadata'][1]]}):
        with pytest.raises(ProjectionError, match='binding_invalid'):
            form.installed(value)
    view.verify = lambda: {}
    with pytest.raises(ProjectionError, match='existing_choices_required'):
        form.upgrade_requests()
    assert not grid.writes


def test_same_history_selection_reuses_case_drafts_uuid_and_one_registration(monkeypatch):
    runtime, transport, ai, port, accounting, service, before, view, grid, form = connected(monkeypatch)
    native_before = before()
    old_inputs = deepcopy(grid.data)
    first = runtime.stage_history_correction(view)
    entry = json.loads(port.state['cases'][1][4])
    assert entry['native_ref']['key'] == 'a' and first['status'] == 'needs_review'
    assert form.values() == ('a｜synthetic expense', 1)
    for key, value in old_inputs.items():
        assert grid.data[key] == value
    assert grid.data[SHEETS['履歴'][0], 65, 1].startswith('対象 a\n')
    from app.receipt_review_layout import fields
    note = next(i for i, (_, key) in enumerate(fields()) if key == 7)
    port.state['column_grid'][note][1] = 'retained unified note'
    stored, cases, column_grid = transport.read(), deepcopy(port.state['cases']), deepcopy(port.state['column_grid'])
    assert runtime.stage_history_correction(view)['status'] == 'already_staged'
    assert transport.read() == stored and port.state['cases'] == cases and port.state['column_grid'] == column_grid
    assert port.calls.count('intake') == 1 and len(runtime.owner.read()['requests']) == 1
    port.register_case(entry, dict(merchant='synthetic corrected merchant'))
    result = runtime.register(entry['request_id'])
    assert result['state'] == '検証済み・未記帳' and not result['issues']
    assert result['financial_write_count'] == 0 and port.calls.count('claim') == 1
    assert json.loads(port.read(entry['request_id'])['row'][8]) == result
    assert before() == native_before and not service.db.calls
    assert accounting.calls == ai.analyze_receipt.call_count == 0


@pytest.mark.parametrize('old', ['queued', 'pending', 'unknown', 'checked_form'])
def test_old_requests_and_checked_form_are_held_without_adoption(monkeypatch, old):
    runtime, transport, _, port, _, service, before, view, grid, form = connected(monkeypatch)
    if old == 'checked_form':
        grid.put(68, 2, True)
    else:
        service.store.data['corrections'] = {'requests': {'old': {'state': old, 'expense_id': 'b'}}}
    saved, ledger = transport.read(), before()
    inputs = deepcopy(grid.data)
    assert runtime.stage_history_correction(view)['history_selection'] == 'held'
    assert transport.read() == saved and before() == ledger and not port.calls
    assert all(grid.data[key] == value for key, value in inputs.items())


def test_selection_change_during_target_read_does_not_stage(monkeypatch):
    runtime, transport, _, port, _, service, before, view, grid, form = connected(monkeypatch)
    read = runtime.correction_target
    def change(identity):
        target = read(identity)
        grid.put(64, 2, 'b', title='履歴')
        return target
    monkeypatch.setattr(runtime, 'correction_target', change)
    saved = transport.read()
    with pytest.raises(ProjectionError, match='selection_changed'):
        runtime.stage_history_correction(view)
    assert transport.read() == saved and not port.calls and not grid.writes


def test_source_mismatch_and_financial_gate_prevent_native_intake(monkeypatch):
    runtime, transport, _, port, _, service, before, view, grid, form = connected(monkeypatch)
    service.db.sid = 'another source'
    with pytest.raises(ProjectionError, match='source_binding_invalid'):
        runtime.stage_history_correction(view)
    service.db.sid = 'source'
    from app.receipt_hosted import KEY
    runtime.owner.store.value[KEY]['financial_write_enabled'] = True
    with pytest.raises(StateError):
        runtime.stage_history_correction(view)
    assert not port.calls and not grid.writes


def test_lost_native_intake_response_keeps_started_uuid_and_does_not_retry(monkeypatch):
    runtime, transport, _, port, _, service, before, view, grid, form = connected(monkeypatch)
    port.lost_after_write = True
    with pytest.raises(StateError):
        runtime.stage_history_correction(view)
    saved, catalog = transport.read(), deepcopy(port.state['cases'])
    with pytest.raises(StateError, match='unknown_no_retry'):
        runtime.stage_history_correction(view)
    assert transport.read() == saved and port.state['cases'] == catalog and port.calls.count('intake') == 1
    assert not grid.writes and not service.db.calls


def test_lost_result_display_can_read_reconcile_same_case_without_new_uuid(monkeypatch):
    runtime, transport, _, port, _, service, before, view, grid, form = connected(monkeypatch)
    grid.fail_after = True
    with pytest.raises(RuntimeError, match='lost_response'):
        runtime.stage_history_correction(view)
    saved, catalog = transport.read(), deepcopy(port.state['cases'])
    assert runtime.stage_history_correction(view)['status'] == 'already_staged'
    assert transport.read() == saved and port.state['cases'] == catalog and port.calls.count('intake') == 1
    assert not service.db.calls


def test_candidate_paging_reuses_existing_helper_and_preserves_old_form_inputs():
    choices = [f'EXP-{i}｜synthetic' for i in range(1201)]
    requests = render_requests(CategoryCatalog([]), choices, dict(choice_pages_enabled=True,
        history_correction_selection_enabled=True, history_expense_choice_page=3,
        history_correction_choice='EXP-retained｜old draft', correction_choice='old form'))
    helper = next(q['updateCells'] for q in requests if q.get('updateCells', {}).get('range', {}).get('sheetId') == SHEETS['_候補'][0]
                  and q['updateCells']['range']['startRowIndex'] == 1)
    displayed = [r['values'][3].get('userEnteredValue', {}).get('stringValue', '') for r in helper['rows']]
    assert set(filter(None, displayed)) == {*choices[1000:], 'EXP-retained｜old draft'}
    for request in requests:
        if 'updateCells' not in request:
            continue
        rect = request['updateCells']['range']
        forbidden={(SHEETS['確認'][0], r, 1) for r in range(60,68)} | {(SHEETS['確認'][0],60,9),(SHEETS['確認'][0],74,1)}
        assert not any(sid==rect['sheetId'] and rect['startRowIndex']<=row<rect['endRowIndex']
                       and rect['startColumnIndex']<=column<rect['endColumnIndex'] for sid,row,column in forbidden)
        assert not (rect['sheetId'] == SHEETS['履歴'][0] and rect['startRowIndex'] < 60 and rect['endRowIndex'] > 10)


def test_real_daily_refresh_uses_history_page_without_staging_or_erasing_inputs():
    from test_projection_refresh import initialized, row
    rows=[row(f'exp-{i}') for i in range(1201)]
    for item in rows:item[10]='one-purchase'
    store,reader,_=initialized(rows)
    view,grid,form=daily(store)
    view.verify=lambda:dict(metadata(),sheets=[{'charts':list(grid.charts.values())}])
    grid.put(64,2,'exp-3｜retained history choice',title='履歴')
    grid.put(65,2,3,title='履歴')
    grid.put(61,2,'old selection');grid.put(67,2,'old note');grid.put(61,10,'REQ-'+'e'*32)
    native_before=deepcopy(store.data);ledger_before=deepcopy(reader.rows)
    view.refresh(current_month='2026-09',updated_at='synthetic now',reviews=[])
    assert form.values()==('exp-3｜retained history choice',3)
    assert grid.data[SHEETS['確認'][0],60,1]=='old selection'
    assert grid.data[SHEETS['確認'][0],66,1]=='old note'
    assert grid.data[SHEETS['確認'][0],60,9]=='REQ-'+'e'*32
    assert store.data==native_before and reader.rows==ledger_before and reader.reads==[]
    displayed=[v for (sid,r,c),v in grid.data.items() if sid==SHEETS['_候補'][0] and c==3 and 0<r<986 and v]
    assert {v.split('｜')[0] for v in displayed}=={*(f'exp-{i}' for i in range(1000,1201)),'exp-3'}


def test_existing_hosted_pending_entry_stages_selection_once_without_registering(monkeypatch):
    runtime,transport,ai,port,accounting,service,before,view,grid,form=connected(monkeypatch)
    runtime.history_selection=view
    ledger_before=before()
    assert runtime.process_pending()==0 and runtime.last_staged_count==1
    saved,columns=transport.read(),deepcopy(port.state['column_grid'])
    assert runtime.process_pending()==0 and runtime.last_staged_count==0
    assert transport.read()==saved and port.state['column_grid']==columns
    assert port.calls.count('intake')==1 and 'claim' not in port.calls
    assert before()==ledger_before and accounting.calls==ai.analyze_receipt.call_count==0


def test_factory_does_not_open_an_unconfigured_copy_or_an_uninstalled_selector(monkeypatch):
    from app.daily_history_correction import open_selection
    assert open_selection(object(),object(),{}) is None
    view,grid,form=daily(enabled=False)
    from types import SimpleNamespace
    service=SimpleNamespace(store=object())
    calls=[]
    monkeypatch.setattr('app.daily_runtime.daily_from_environment',lambda db,store,env:calls.append((db,store,env)) or view)
    services=SimpleNamespace(_get=lambda kind:service)
    assert open_selection('source-db',services,{'KAKEIBO_DAILY_SPREADSHEET_ID':'existing-bound-id'}) is None
    view.verify=lambda:metadata()
    assert open_selection('source-db',services,{'KAKEIBO_DAILY_SPREADSHEET_ID':'existing-bound-id'}) is view
    assert len(calls)==2 and not grid.writes
