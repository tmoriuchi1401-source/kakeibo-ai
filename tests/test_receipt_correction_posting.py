"""Actual Script + fixed-ID native correction; only synthetic IO."""
from copy import deepcopy
import json

import pytest

from app.drive_run_state import StateError
from app.monthly_projection import ProjectionError
from app.receipt_hosted import KEY
from app.receipt_purpose_owner import check_request
from test_receipt_existing_review import rig


def setup(monkeypatch):
    runtime, transport, ai, port, accounting, _, parent, service, _ = rig(monkeypatch)
    value = deepcopy(runtime.owner.store.value); value[KEY]['financial_write_enabled'] = True
    runtime.owner.store.save(value)
    runtime.native_apply = runtime.owner.financial_apply = True
    runtime.start_correction(runtime.correction_target('a'))
    entry = json.loads(port.state['cases'][1][4])
    port.register_case(entry, dict(merchant='Corrected synthetic merchant', amount=120))
    return runtime, transport, ai, port, accounting, parent, service, entry


def test_one_registration_reaches_existing_correction_writer_exact_readback_and_same_case(monkeypatch):
    runtime, transport, ai, port, accounting, _, service, entry = setup(monkeypatch)
    rows = deepcopy(service.db.reader.rows); ledger = deepcopy(accounting.rows)
    result = runtime.register(entry['request_id'])
    assert result['state'] == '記帳済み' and result['financial_write_count'] == 1 and result['exact_readback'] is True
    assert service.db.reader.rows[0][2:5] == ['Corrected synthetic merchant', rows[0][3], 120]
    assert service.db.reader.rows[1:] == rows[1:]
    assert len(service.db.calls) == 1 and accounting.rows == ledger and accounting.calls == 0
    request = runtime.owner.read()['requests'][entry['request_id']]
    assert request['result']['state'] == '検証済み・未記帳' and request['result']['financial_write_count'] == 0
    assert request['posting']['phase'] == 'complete' and request['posting']['result'] == result
    check_request(request, entry['request_id'])
    assert json.loads(port.read(entry['request_id'])['row'][8]) == result
    assert port.calls.count('claim') == port.calls.count('writing') == port.calls.count('finish') == 1
    state = transport.read(); calls = deepcopy(service.db.calls)
    with pytest.raises(StateError):runtime.register(entry['request_id'])
    assert transport.read() == state and service.db.calls == calls and ai.analyze_receipt.call_count == 0


def test_actual_native_service_factory_uses_existing_writable_bindings_only_for_explicit_normal_composition(monkeypatch):
    from types import SimpleNamespace
    from app.receipt_purpose_owner import open_services
    runtime, _, ai, port, accounting, _, service, entry = setup(monkeypatch)
    service.db.sid = runtime.owner.store.spreadsheet_id
    settings = SimpleNamespace(spreadsheet_id=service.db.sid)
    seen = []
    def projection(sid, env, *, read_only):
        assert sid == settings.spreadsheet_id
        seen.append(read_only)
        return service.store
    monkeypatch.setattr('app.projection_store.store_from_environment', projection)
    monkeypatch.setattr('app.google_clients.read_only_sheets_service', lambda: pytest.fail('financial correction must use its bound existing DB'))
    env = dict(KAKEIBO_DAILY_CORRECTIONS_MODE='fixed-id-v1')
    actual = open_services(settings, runtime.owner.store, lambda *_: None, env, financial_db=service.db)
    runtime.purpose_services = actual
    result = runtime.register(entry['request_id'])
    assert result['state'] == '記帳済み' and result['exact_readback'] is True
    assert seen == [False] and len(service.db.calls) == 1 and accounting.calls == ai.analyze_receipt.call_count == 0
    assert actual._get('corrections').db is service.db


def test_service_factory_cannot_take_financial_db_under_off_or_unbound_state(monkeypatch):
    from types import SimpleNamespace
    from app.receipt_purpose_owner import open_services
    runtime, _, _, _, _, _, service, _ = setup(monkeypatch)
    service.db.sid = runtime.owner.store.spreadsheet_id
    for change in ('off', 'stopped', 'wrong_db'):
        value = deepcopy(runtime.owner.store.value)
        if change == 'off':value[KEY]['financial_write_enabled'] = False
        elif change == 'stopped':value[KEY]['stopped'] = True
        else:service.db.sid = 'different-ledger'
        store = SimpleNamespace(value=value)
        with pytest.raises(StateError):
            open_services(SimpleNamespace(spreadsheet_id=runtime.owner.store.spreadsheet_id), store, lambda *_: None, {}, financial_db=service.db)


@pytest.mark.parametrize('when', ['before_write', 'after_write', 'finish'])
def test_unknown_is_not_replayed_by_receipt_or_regular_correction_polling(monkeypatch, when):
    runtime, transport, ai, port, _, parent, service, entry = setup(monkeypatch)
    update = service.db.update_expense_fields
    def fault(number, cells):
        if when == 'before_write':raise TimeoutError()
        update(number, cells)
        if when == 'after_write':raise TimeoutError()
    if when != 'finish':monkeypatch.setattr(service.db, 'update_expense_fields', fault)
    else:
        finish = port.finish
        def lost(*args):
            finish(*args);raise TimeoutError()
        monkeypatch.setattr(port, 'finish', lost)
    with pytest.raises(TimeoutError):runtime.register(entry['request_id'])
    calls = deepcopy(service.db.calls); saved = transport.read()
    with pytest.raises(StateError, match='unknown_no_retry'):runtime.owner.read()
    assert service.apply_pending() == dict(corrections_applied=0, corrections_failed=0)
    with pytest.raises(ProjectionError, match='unified_owner_required'):
        service.apply('REQ-'+entry['request_id'].replace('-', ''))
    assert service.db.calls == calls and transport.read() == saved and ai.analyze_receipt.call_count == 0


def test_parent_revocation_after_native_prepare_stops_at_existing_writer_boundary(monkeypatch):
    runtime, _, _, _, _, parent, service, entry = setup(monkeypatch)
    prepare = service.prepare
    def revoked(*args, **kwargs):
        value = prepare(*args, **kwargs);parent.fail('receipts');return value
    monkeypatch.setattr(service, 'prepare', revoked)
    with pytest.raises(StateError):runtime.register(entry['request_id'])
    assert not service.db.calls
    assert service.apply_pending() == dict(corrections_applied=0, corrections_failed=0)


@pytest.mark.parametrize('field', ['target_after', 'before_request', 'native_readback', 'finished_row'])
def test_completed_correction_intent_cannot_hide_changed_evidence(monkeypatch, field):
    runtime, _, _, _, _, _, _, entry = setup(monkeypatch)
    runtime.register(entry['request_id'])
    request = deepcopy(runtime.owner.read()['requests'][entry['request_id']])
    intent = request['posting']
    if field == 'target_after':intent['plan']['target_after'][4] += 1
    elif field == 'before_request':intent[field]['result']['financial_write_count'] = 1
    elif field == 'native_readback':intent[field]['receipt_request_id'] = '0'*36
    else:intent[field][1] = 'different-case'
    with pytest.raises(StateError):check_request(request, entry['request_id'])
