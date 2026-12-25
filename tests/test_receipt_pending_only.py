"""Existing hosted/column/native flow; inbox, AI and finance remain unreachable."""
from copy import deepcopy
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import Mock
import json

import pytest

from app import receipt_pending_only as only
from app.drive_run_state import StateError
from test_daily_history_correction import connected


def env():
    return dict(RECEIPT_EXISTING_REVIEW_ONLY='true', GITHUB_EVENT_NAME='workflow_dispatch',
        GITHUB_RUN_ATTEMPT='1', GITHUB_ACTOR='owner', GITHUB_TRIGGERING_ACTOR='owner',
        GITHUB_REPOSITORY='owner/repo', MANUAL_SCOPE='drive_receipts', MANUAL_MODE='apply',
        RECEIPT_HOSTED_REVIEW_BINDING='existing-bound-review', RECEIPT_CONFIRMATION_BINDING='existing-native-binding',
        GOOGLE_RECEIPT_OWNER_TOKEN_JSON='{}')


def scan():
    return dict(sources=[], multipage_sources=[], hosted_receipts=True, existing_review_only=True)


def wire(monkeypatch):
    runtime, transport, ai, port, accounting, service, before, view, grid, form = connected(monkeypatch)
    runtime.history_selection = view
    from app import google_clients, sheets, receipt_hosted
    readonly = object()
    monkeypatch.setattr(google_clients, 'read_only_sheets_service', lambda: readonly)
    monkeypatch.setattr(sheets, 'SheetsDB', lambda sid, service: SimpleNamespace(sid=sid, svc=service))
    def existing(settings, pipeline, sources, request_env):
        from app.receipt_hosted_writer import ReadOnlyFinancialDB
        assert isinstance(pipeline.db, ReadOnlyFinancialDB)
        assert pipeline.db.svc is readonly and sources == []
        with pytest.raises(StateError):
            pipeline.db.append('支出明細', [['unreachable synthetic write']])
        return runtime
    monkeypatch.setattr(receipt_hosted, 'open_pipeline', existing)
    return runtime, transport, ai, port, accounting, service, before, grid


def test_real_history_selection_column_registration_and_validator_without_inbox_or_finance(monkeypatch):
    runtime, transport, ai, port, accounting, service, before, grid = wire(monkeypatch)
    native_before = before(); drafts = deepcopy(grid.data)
    settings = SimpleNamespace(spreadsheet_id='source')
    first = only.run(settings, env(), scan(), apply=True)
    assert first == dict(found=0, written=0, needs_review=1, review=0, failure=0, financial_write_count=0)
    entry = json.loads(port.state['cases'][1][4]); case_uuid = entry['request_id']
    assert all(grid.data[k] == v for k, v in drafts.items())
    port.register_case(entry, dict(merchant='corrected synthetic merchant'))
    result = only.run(settings, env(), scan(), apply=True)
    assert result['review'] == 1 and result['written'] == result['financial_write_count'] == 0
    assert len(port.state['cases']) == 2 and list(runtime.owner.read()['requests']) == [case_uuid]
    finished = json.loads(port.read(case_uuid)['row'][8])
    assert finished['state'] == '検証済み・未記帳' and finished['issues'] == []
    assert finished['financial_write_count'] == 0
    assert before() == native_before and not service.db.calls
    assert accounting.calls == ai.analyze_receipt.call_count == 0


def test_existing_mode_does_not_stage_unrelated_originals_or_followups(monkeypatch):
    runtime, _, _, _, _, _, _, _=wire(monkeypatch)
    from app import receipt_intake_application
    followup=Mock(side_effect=AssertionError('new source followup forbidden'))
    monkeypatch.setattr(receipt_intake_application,'stage_followups',followup)
    original=runtime.purpose_services._get
    def service(name):
        assert name!='sources', 'unrelated source admission must not run'
        return original(name)
    monkeypatch.setattr(runtime.purpose_services,'_get',service)
    assert only.run(SimpleNamespace(spreadsheet_id='source'),env(),scan(),apply=True)['written']==0
    followup.assert_not_called()


@pytest.mark.parametrize('field,value', [('GITHUB_EVENT_NAME','schedule'), ('GITHUB_RUN_ATTEMPT','2'),
    ('GITHUB_ACTOR','other'), ('GITHUB_TRIGGERING_ACTOR','other'), ('MANUAL_SCOPE','core'),
    ('MANUAL_MODE','preview'), ('RUNNER_DEBUG','1'), ('RECEIPT_HOSTED_REVIEW_BINDING',''),
    ('RECEIPT_CONFIRMATION_BINDING',''),
    ('RECEIPT_EXISTING_REVIEW_ONLY','unknown'), ('RECEIPT_REVIEW_ONLY_PARENT_SHA256','a'*64),
    ('CARD_EXPENSE_REQUEST','synthetic target'), ('BANK_FIXED_BACKFILL_PLAN','synthetic plan')])
def test_owner_scope_attempt_and_operation_boundaries(field, value):
    with pytest.raises(StateError):
        only.requested(dict(env(), **{field:value}))


@pytest.mark.parametrize('key', ['review_only_plan','review_normal_cutover','review_manual_posting',
    'review_pdf_posting','review_column_cutover','review_source_binding_installation'])
def test_legacy_or_competing_configuration_never_falls_through(key):
    with pytest.raises(StateError):
        only.requested(dict(env(), GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps({key:{}})))


@pytest.mark.parametrize('change', ['source','multipage','marker','hosted','extra','missing','flag'])
def test_changed_empty_plan_is_rejected_before_any_client_or_runtime(monkeypatch, change):
    from app import google_clients, receipt_hosted
    client=Mock(side_effect=AssertionError('client must not open'))
    opener=Mock(side_effect=AssertionError('runtime must not open'))
    monkeypatch.setattr(google_clients,'read_only_sheets_service',client)
    monkeypatch.setattr(receipt_hosted,'open_pipeline',opener)
    value=scan();request=env()
    if change=='source':value['sources']=[{'source_id':'synthetic new inbox source'}]
    if change=='multipage':value['multipage_sources']=[{}]
    if change=='marker':value['existing_review_only']=False
    if change=='hosted':value['hosted_receipts']=False
    if change=='extra':value['review_only']=True
    if change=='missing':value.pop('existing_review_only')
    if change=='flag':request.pop(only.FLAG)
    with pytest.raises(StateError):only.run(object(),request,value,apply=True)
    client.assert_not_called();opener.assert_not_called()


@pytest.mark.parametrize('change', ['native_apply','legacy','financial'])
def test_financial_or_legacy_runtime_stops_before_staging(monkeypatch, change):
    runtime, transport, ai, port, accounting, _, before, _=wire(monkeypatch)
    if change=='native_apply':runtime.native_apply=True
    if change=='legacy':runtime.legacy_migration=True
    if change=='financial':runtime.owner.store.value['receipt_hosted_v1']['financial_write_enabled']=True
    saved=transport.read();original=before()
    with pytest.raises(StateError):only.run(SimpleNamespace(spreadsheet_id='source'),env(),scan(),apply=True)
    assert transport.read()==saved and before()==original and not port.calls
    assert accounting.calls==ai.analyze_receipt.call_count==0


def test_lost_existing_intake_keeps_started_fence_without_resend(monkeypatch):
    runtime, transport, ai, port, accounting, _, before, _=wire(monkeypatch)
    port.lost_after_write=True;original=before();settings=SimpleNamespace(spreadsheet_id='source')
    with pytest.raises(StateError):only.run(settings,env(),scan(),apply=True)
    saved=transport.read();cases=deepcopy(port.state['cases'])
    with pytest.raises(StateError):only.run(settings,env(),scan(),apply=True)
    assert transport.read()==saved and port.state['cases']==cases and port.calls.count('intake')==1
    assert before()==original and accounting.calls==ai.analyze_receipt.call_count==0


def test_parent_prepares_empty_scan_without_sending_owner_to_confirmation_child(monkeypatch, tmp_path):
    from app import production_flow as flow
    request=env();request['RUNNER_TEMP']=str(tmp_path)
    calls=[]
    def child(args, **kwargs):
        assert args[-2:]==['receipts','apply']
        assert json.loads(__import__('pathlib').Path(kwargs['env']['RECEIPT_SCAN_PLAN']).read_text())==scan()
        calls.append(args)
        return SimpleNamespace(returncode=0,stdout=json.dumps(dict(found=0,written=0,needs_review=0,unchanged=0,failure=0)),stderr='')
    monkeypatch.setattr(flow.subprocess,'run',child)
    result=flow.invoke('receipts',apply=True,env=request)
    assert len(calls)==1 and result['written']==0


def test_production_source_selects_only_existing_mode_before_ordinary_clients(monkeypatch, tmp_path):
    from app import production_source as source
    request=env();path=tmp_path/'scan.json';path.write_text(json.dumps(scan()))
    request['RECEIPT_SCAN_PLAN']=str(path)
    for key,value in request.items():monkeypatch.setenv(key,value)
    for name in ['SheetsDB','make_receipt_pipeline','process_inbox','download_drive_file','evaluate_receipt_privacy']:
        monkeypatch.setattr(source,name,Mock(side_effect=AssertionError('ordinary route must be unreachable')))
    called=Mock(return_value={'written':0});monkeypatch.setattr(only,'run',called)
    assert source.receipts(SimpleNamespace(validate=lambda **_:None),apply=True)=={'written':0}
    called.assert_called_once()


def test_default_does_not_parse_or_activate_any_new_path():
    assert only.requested({'GOOGLE_RECEIPT_OWNER_TOKEN_JSON':'opaque non-selected value'}) is False


@pytest.mark.parametrize('outcome', ['validated', 'hold', 'lost_claim'])
def test_pins_one_frozen_pdf_registration_without_polling_or_rearming(monkeypatch, tmp_path, outcome):
    from app.page_receipt_model import digest
    from app.receipt_hosted_writer import ReviewOnlyReceiptAuthority
    from app.receipt_purpose_owner import make_pdf_case
    from test_receipt_registered_pdf import setup

    runtime, bridge, entry, service, db, accounting, ai, parent = setup(monkeypatch, 2)
    other_key = next(key for key, record in service.store.load()['pages'].items() if not record['units'])
    other = make_pdf_case(service, 'pdf_metadata', other_key)
    runtime.stage_native(other)
    bridge.register_case(other, dict(action='種類を確認', kind='一般（非医療）'))
    rid = entry['request_id']
    other_rid = other['request_id']
    old_frozen = deepcopy(runtime.review.read(other_rid))
    frozen = runtime.review.read(rid)
    target = dict(request_id=rid, native_before_sha256=sha256(runtime.owner.store.payload).hexdigest(),
                  entry_digest=digest(entry), snapshot_digest=frozen['row'][6])
    request = dict(env(), GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps({only.PDF_TARGET:target}),
                   RECEIPT_REVIEW_ONLY_PARENT_SHA256=sha256(parent.payload).hexdigest(),
                   RECEIPT_SCAN_PLAN=str(tmp_path/'scan.json'))
    # Exercise the real READY-parent authority and owner-RPC codec; its hosted
    # GitHub identity check is outside this synthetic process.
    monkeypatch.setattr(ReviewOnlyReceiptAuthority, '_execution_boundary', lambda _: None)
    from app.production_ledger import ProductionLedger, initial_ledger
    from test_receipt_reimport_production import MemoryTransport
    parent = ProductionLedger(MemoryTransport(initial_ledger(parent.binding)), parent.binding)
    request['RECEIPT_REVIEW_ONLY_PARENT_SHA256'] = sha256(parent.payload).hexdigest()
    runtime.writer.authority = ReviewOnlyReceiptAuthority(request, parent)
    runtime.legacy_migration = False
    monkeypatch.setattr('app.google_clients.read_only_sheets_service', lambda: object())
    monkeypatch.setattr('app.receipt_hosted.open_pipeline', lambda *_: runtime)
    before = deepcopy((runtime.owner.read(), service.store.load(), db.data, parent.value, bridge.state['cases']))
    settings = SimpleNamespace(spreadsheet_id='source')
    only.prepare_scan(request, apply=True)
    packet = json.loads((tmp_path/'scan.json').read_text())
    assert packet == dict(scan(), **{only.PDF_TARGET:target})
    with pytest.raises(StateError, match='receipt_existing_review_scan_invalid'):
        only.run(settings, request, dict(packet, **{only.PDF_TARGET:dict(target, snapshot_digest='b'*64)}), apply=True)
    changed = dict(target, snapshot_digest='b'*64)
    with pytest.raises(StateError, match='receipt_existing_review_target_changed'):
        only.run(settings, dict(request, GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps({only.PDF_TARGET:changed})),
                 dict(packet, **{only.PDF_TARGET:changed}), apply=True)
    assert not {'pending','claim','finish','rearm'}.intersection(bridge.calls)
    if outcome == 'lost_claim':
        claim = runtime.review.claim
        def lost_ack(*args):
            claim(*args)
            raise TimeoutError('synthetic lost response')
        monkeypatch.setattr(runtime.review, 'claim', lost_ack)
        with pytest.raises(TimeoutError):
            only.run(settings, request, packet, apply=True)
        with pytest.raises(StateError, match='unknown_no_retry'):
            only.run(settings, request, packet, apply=True)
        assert bridge.calls.count('claim') == 1 and 'finish' not in bridge.calls
        assert runtime.owner.store.value['receipt_hosted_v1']['requests'][rid]['state'] == 'started'
        assert runtime.review.read(other_rid) == old_frozen
        assert (service.store.load(), db.data, parent.value, bridge.state['cases']) == before[1:]
        assert not db.writes and accounting.calls == ai.analyze_receipt.call_count == 0
        return
    if outcome == 'hold':
        monkeypatch.setattr('app.receipt_registered_pdf.validate', Mock(side_effect=ValueError('synthetic invalid items')))
    assert only.run(settings, request, packet, apply=True) == dict(
        found=1, written=0, needs_review=int(outcome == 'hold'), review=1, failure=0, financial_write_count=0)
    saved = runtime.owner.read()
    assert saved['requests'][other_rid] == before[0]['requests'][other_rid]
    assert runtime.review.read(other_rid) == old_frozen
    verified = runtime.review.read(rid)['row']
    assert verified[:7] == frozen['row'][:7]
    assert verified[7] == ('保留' if outcome == 'hold' else '検証済み・未記帳')
    assert (service.store.load(), db.data, parent.value, bridge.state['cases']) == before[1:]
    with pytest.raises(StateError, match='receipt_existing_review_target_changed'):
        only.run(settings, request, packet, apply=True)
    assert bridge.calls.count('claim') == bridge.calls.count('finish') == 1
    assert not {'pending','rearm'}.intersection(bridge.calls)
    assert not db.writes and accounting.calls == ai.analyze_receipt.call_count == 0
