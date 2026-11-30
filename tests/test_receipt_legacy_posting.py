"""Existing confirmation writer + hosted registration against synthetic ledgers."""
from copy import deepcopy
import json
import re

import pytest

from app import receipt_legacy_posting as legacy
from app.drive_run_state import StateError
from app.page_receipt_model import digest
from app.receipt_hosted import KEY
from app.receipt_review_cases import snapshot_from_row
from app.receipt_review_migration import prepare
from app.receipt_reimport_production import target_snapshot
from app.receipt_plan.planning import check_duplicates
from app.review_pipeline import REVIEW_WIDTH
from test_receipt_review_migration import fixture
from test_receipt_hosted_connection import Ledger, native
from test_receipt_hosted import restored


class LegacyLedger(Ledger):
    def __init__(self):
        super().__init__()
        self.rows['要確認'] = [['header'] * REVIEW_WIDTH]
        self.rows['収入明細'] = [['protected-income', 99]]
        self.mutations = []
        self.after_change = None

    def sheet_rows(self, region, *, render='UNFORMATTED_VALUE'):
        title = region.split("'")[1]
        start = int(re.search(r'!A(\d+)', region)[1]) - 1
        return deepcopy(self.rows[title][start:])

    def update_row_raw(self, title, number, row):
        self.calls += 1
        self.mutations.append(('update', title, row[0]))
        if self.fault == ('before', self.calls): raise TimeoutError()
        self.rows[title][number-1][:len(row)] = deepcopy(row)
        if self.after_change: self.after_change(self.calls)
        if self.fault == ('after', self.calls): raise TimeoutError()

    def append_raw(self, title, rows):
        self.mutations.append(('append', title, rows[0][0]))
        super().append_raw(title, rows)
        if self.after_change: self.after_change(self.calls)


def setup_legacy(monkeypatch, *, apply=True, installed=True):
    runtime, transport, ai, port, _, args, parent = native(monkeypatch, apply=apply)
    value = fixture()
    case = prepare(value)['cases'][0]
    entry, row = case['entry'], case['row']
    source = entry['source']
    sid = source['source_id']
    db = LegacyLedger()
    imported = value['import_rows'][0]
    db.rows['レシート'].append(['R-'+sid, imported[4], imported[5], imported[6], imported[7],
        row[2], '要確認', 'old-time', imported[11]])
    db.rows['取込データ'].append(deepcopy(imported))
    db.rows['要確認'].append(deepcopy(case['evidence']['review_row'])+['']*5)
    db.rows['支出明細'].append(['protected-expense', '2025-01-02', 'Other shop', 'Existing item',
        17, '食費', '食品', '現金', 'receipt', 'R-other', 'receipt:other', 'Owner memo', 'active'])
    tables = legacy.planner(legacy.ConfirmationView(db, db)).tables()
    before = target_snapshot(tables, sid)
    proof = legacy.context(case, before)
    runtime.pipeline.db = db
    runtime.writer.db = db
    runtime.writer.readers = db
    runtime.sources = {sid: source}
    runtime.duplicate_check = lambda s, p: check_duplicates(db, s['source_id'], p)
    args.update(sources=runtime.sources, duplicate_check=runtime.duplicate_check)
    whole = deepcopy(runtime.owner.store.value)
    if installed:
        whole[KEY]['records'][sid] = dict(state='review', source=source, entry=entry,
            parsed=deepcopy(case['evidence']['analysis']['parsed']), legacy=proof)
        runtime.owner.store.save(whole)
        port.intake(entry, row)
    runtime.owner.read()  # Validate the actual persisted legacy envelope.
    return runtime, transport, ai, port, db, args, parent, case


def register(port, case):
    entry = case['entry']
    row = deepcopy(port.row)
    row[8] = 'register:' + entry['request_id']
    row[20] = 868
    row[4:6] = [1368, 0]
    snapshot = snapshot_from_row(row, entry)
    frozen = [entry['request_id'], entry['case_id'], entry['source']['source_id'],
        entry['source']['version'], entry['source']['sha256'], json.dumps(snapshot), digest(snapshot),
        '受付済み', '', '2026-01-01T00:00:00.000Z']
    port.rows[entry['request_id']] = dict(entry=deepcopy(entry), row=frozen)
    port.registrations += 1
    return entry['request_id']


def test_one_registration_updates_only_legacy_headers_and_appends_real_item_rows(monkeypatch):
    runtime, transport, ai, port, db, args, _, case = setup_legacy(monkeypatch)
    old = deepcopy(db.rows)
    rid = register(port, case)
    result = runtime.register(rid)
    assert result['state'] == '記帳済み' and result['exact_readback'] is True
    assert result['financial_write_count'] == db.calls == 4
    assert port.registrations == port.claims == port.finishes == 1
    assert json.loads(port.read(rid)['row'][8]) == result
    assert ai.analyze_receipt.call_count == 0
    assert db.rows['要確認'] == old['要確認'] and db.rows['収入明細'] == old['収入明細']
    assert db.rows['支出明細'][1] == old['支出明細'][1]
    assert [r[4] for r in db.rows['支出明細'][2:]] == [500, 868]
    assert not any(r[3] == '手動計上' for r in db.rows['支出明細'][1:])
    assert len(db.rows['取込データ']) == len(old['取込データ'])
    assert len(db.rows['レシート']) == len(old['レシート'])
    assert db.rows['取込データ'][1][1] == old['取込データ'][1][1]
    assert db.rows['レシート'][1][7] == 'old-time'
    assert db.rows['取込データ'][1][8] == '解析済'
    saved = deepcopy(db.rows)
    with pytest.raises(StateError, match='replay'):
        restored(runtime, transport, args).register(rid)
    assert db.rows == saved and db.calls == 4


def test_financial_off_validates_and_prepares_without_any_ledger_changes(monkeypatch):
    runtime, _, ai, port, db, _, _, case = setup_legacy(monkeypatch, apply=False)
    old = deepcopy(db.rows)
    result = runtime.register(register(port, case))
    assert result['state'] == '検証済み・未記帳' and result['financial_write_count'] == 0
    assert db.rows == old and db.calls == 0 and ai.analyze_receipt.call_count == 0


@pytest.mark.parametrize('fault', [('before',1), ('after',1), ('before',2), ('after',2), ('before',4)])
def test_unknown_legacy_update_or_append_never_retries_or_fills_missing_rows(monkeypatch, fault):
    runtime, transport, ai, port, db, args, _, case = setup_legacy(monkeypatch)
    db.fault = fault
    rid = register(port, case)
    with pytest.raises(StateError, match='write_unknown'):
        runtime.register(rid)
    saved, calls = deepcopy(db.rows), db.calls
    with pytest.raises(StateError, match='unknown_no_retry'):
        restored(runtime, transport, args)
    assert db.rows == saved and db.calls == calls and ai.analyze_receipt.call_count == 0


def test_lost_last_response_is_complete_only_after_full_global_readback(monkeypatch):
    runtime, _, _, port, db, _, _, case = setup_legacy(monkeypatch)
    db.fault = ('after',4)
    result = runtime.register(register(port, case))
    assert result['state'] == '記帳済み' and db.calls == 4 and result['exact_readback'] is True


def test_lost_last_legacy_response_does_not_skip_revoked_authority(monkeypatch):
    runtime, transport, _, port, db, args, parent, case = setup_legacy(monkeypatch)
    db.after_change = lambda call: parent.fail('receipts') if call == 4 else None
    db.fault = ('after',4)
    rid = register(port, case)
    with pytest.raises(StateError,match='legacy_guard_failed'): runtime.register(rid)
    assert db.calls == 4 and port.finishes == 0 and port.read(rid)['row'][7] == '記帳照合中'
    with pytest.raises(StateError,match='unknown_no_retry'): restored(runtime, transport, args)


def test_other_same_amount_expense_is_held_by_existing_native_duplicate_check(monkeypatch):
    runtime, _, _, port, db, _, _, case = setup_legacy(monkeypatch)
    old = deepcopy(db.rows['支出明細'][1])
    old[0], old[1], old[4] = 'possible-duplicate', '2026-01-02', 1368
    db.rows['支出明細'].append(old)
    result = runtime.register(register(port, case))
    assert result['state'] == '保留' and result['issues'] == ['existing_receipt_duplicate']
    assert db.calls == 0


@pytest.mark.parametrize('change', ['old_judgment', 'old_note', 'old_import', 'proof_hash', 'source_version'])
def test_changed_legacy_evidence_or_input_stops_before_claim_or_financial_write(monkeypatch, change):
    runtime, _, _, port, db, _, _, case = setup_legacy(monkeypatch)
    rid = register(port, case)
    if change == 'old_judgment': db.rows['要確認'][1][11] = '保留'
    elif change == 'old_note': db.rows['要確認'][1][15] = 'New owner note'
    elif change == 'old_import': db.rows['取込データ'][1][11] += '; changed'
    else:
        record = runtime.owner.store.value[KEY]['records'][case['entry']['source']['source_id']]
        if change == 'proof_hash': record['legacy']['evidence']['analysis']['parsed']['items'][0]['amount'] += 1
        else: record['legacy']['source']['version'] = '8'
    with pytest.raises(StateError): runtime.register(rid)
    assert db.calls == port.claims == 0


@pytest.mark.parametrize('after_call', [1, 4])
def test_authority_revocation_during_legacy_write_remains_unknown_even_if_all_rows_present(monkeypatch, after_call):
    runtime, transport, _, port, db, args, parent, case = setup_legacy(monkeypatch)
    db.after_change = lambda call: parent.fail('receipts') if call == after_call else None
    with pytest.raises(StateError, match='legacy_guard_failed'):
        runtime.register(register(port, case))
    assert db.calls == after_call
    with pytest.raises(StateError, match='unknown_no_retry'): restored(runtime, transport, args)


def test_unrelated_financial_edit_during_posting_is_detected_before_next_write(monkeypatch):
    runtime, _, _, port, db, _, _, case = setup_legacy(monkeypatch)
    db.after_change = lambda call: db.rows['支出明細'][1].__setitem__(4, 18) if call == 1 else None
    with pytest.raises(StateError, match='unrelated_ledger_changed'):
        runtime.register(register(port, case))
    assert db.calls == 1


def test_default_confirmation_planner_still_protects_old_unsent_judgment(monkeypatch):
    runtime, _, _, _, db, _, _, case = setup_legacy(monkeypatch)
    proof = runtime.owner.read()['records'][case['entry']['source']['source_id']]['legacy']
    service = legacy.planner(legacy.ConfirmationView(db, db))
    from app.models import ReceiptResult
    parsed = ReceiptResult.model_validate(case['evidence']['analysis']['parsed'])
    with pytest.raises(ValueError, match='本人判断'):
        service._plan(dict(kind='normal', source=proof['source'], before=proof['before']), parsed, '')
    assert db.calls == 0


def test_sort_before_registration_uses_stable_ids_and_fresh_row_locations(monkeypatch):
    runtime, _, _, port, db, _, _, case = setup_legacy(monkeypatch)
    other = deepcopy(db.rows['レシート'][1])
    other[0], other[3] = 'R-protected-other', 17
    db.rows['レシート'].insert(1, other)
    result = runtime.register(register(port, case))
    assert result['state'] == '記帳済み'
    assert db.rows['レシート'][1] == other and db.rows['レシート'][2][6] == '解析済'


def test_legacy_note_changed_during_write_stops_before_next_financial_call(monkeypatch):
    runtime, transport, _, port, db, args, _, case = setup_legacy(monkeypatch)
    db.after_change = lambda call: db.rows['要確認'][1].__setitem__(15, 'Fresh owner note') if call == 1 else None
    with pytest.raises(StateError, match='legacy_guard_failed'):
        runtime.register(register(port, case))
    assert db.calls == 1 and db.rows['要確認'][1][15] == 'Fresh owner note'
    with pytest.raises(StateError, match='unknown_no_retry'): restored(runtime, transport, args)


@pytest.mark.parametrize('state', ['analyzed', 'ai_started', 'synthetic_complete'])
def test_legacy_record_never_enters_automatic_analysis_or_synthetic_posting(monkeypatch, state):
    runtime, _, ai, _, db, _, _, case = setup_legacy(monkeypatch)
    sid = case['entry']['source']['source_id']
    runtime.owner.store.value[KEY]['records'][sid]['state'] = state
    with pytest.raises(StateError, match='legacy_binding_invalid'):
        runtime.owner.read()
    assert db.calls == 0 and ai.analyze_receipt.call_count == 0


def test_financial_flag_change_does_not_post_an_old_unposted_legacy_request(monkeypatch):
    runtime, _, _, port, db, _, _, case = setup_legacy(monkeypatch, apply=False)
    rid = register(port, case)
    assert runtime.register(rid)['state'] == '検証済み・未記帳'
    runtime.native_apply = runtime.owner.financial_apply = True
    whole = deepcopy(runtime.owner.store.value)
    whole[KEY]['financial_write_enabled'] = True
    runtime.owner.store.save(whole)
    with pytest.raises(StateError, match='replay'):
        runtime.register(rid)
    assert db.calls == 0


def migration(monkeypatch):
    runtime, transport, ai, port, db, args, parent, case = setup_legacy(monkeypatch,apply=False,installed=False)
    runtime.legacy_migration = True
    runtime.pdf_owner_check = lambda source: True
    args.update(legacy_migration=True,pdf_owner_check=runtime.pdf_owner_check)
    return runtime, transport, ai, port, db, args, parent, case


def test_explicit_legacy_staging_uses_same_google_owner_and_preserves_all_evidence(monkeypatch):
    runtime, transport, ai, port, db, args, _, case = migration(monkeypatch)
    before = deepcopy(db.rows)
    result = runtime.stage_legacy(case)
    sid = case['entry']['source']['source_id']
    record = restored(runtime, transport, args).owner.read()['records'][sid]
    assert record['state'] == 'review' and record['legacy']['evidence'] == case['evidence']
    assert record['parsed'] == case['evidence']['analysis']['parsed'] and record['entry'] == case['entry']
    assert port.row == case['row'] and port.intakes == 1 and port.registrations == 0
    assert result['status'] == 'needs_review' and result['financial_write_count'] == 0
    assert db.rows == before and db.calls == ai.analyze_receipt.call_count == 0
    with pytest.raises(StateError,match='historical_owner_conflict'): runtime.stage_legacy(case)
    assert port.intakes == 1 and db.rows == before


@pytest.mark.parametrize('change', ['disabled','financial_on','old_note','draft_note','draft_register','held',
                                   'old_owner','pdf_owner','unknown_pdf_owner'])
def test_staging_denies_changed_or_unauthorized_cases_before_reservation(monkeypatch, change):
    runtime, _, ai, port, db, _, _, case = migration(monkeypatch)
    if change == 'disabled': runtime.legacy_migration = False
    elif change == 'financial_on': runtime.owner.store.value[KEY]['financial_write_enabled'] = True
    elif change == 'old_note': db.rows['要確認'][1][15] = 'Changed owner note'
    elif change == 'draft_note': case['row'][7] = 'Other note'
    elif change == 'draft_register': case['row'][8] = 'register:' + case['entry']['request_id']
    elif change == 'held': case.update(state='hold',reasons=['evidence_missing'])
    elif change == 'old_owner': runtime.owner.store.value.setdefault('confirmation_items',{})['old'] = dict(source=case['entry']['source'])
    elif change == 'pdf_owner': runtime.pdf_owner_check = lambda s: False
    else: runtime.pdf_owner_check = None
    before = deepcopy(runtime.owner.store.value)
    with pytest.raises((StateError,ValueError)): runtime.stage_legacy(case)
    assert runtime.owner.store.value == before
    assert port.intakes == db.calls == ai.analyze_receipt.call_count == 0


@pytest.mark.parametrize('delivered', [False, True])
def test_legacy_staging_response_unknown_keeps_intent_and_never_reinstalls(monkeypatch, delivered):
    runtime, transport, ai, port, db, args, _, case = migration(monkeypatch)
    original = port.intake
    def lost(*args):
        if delivered: original(*args)
        raise TimeoutError('synthetic intake response loss')
    port.intake = lost
    with pytest.raises(TimeoutError): runtime.stage_legacy(case)
    with pytest.raises(StateError,match='unknown_no_retry'): restored(runtime, transport, args)
    with pytest.raises(StateError,match='unknown_no_retry'): runtime.stage_legacy(case)
    assert port.intakes == int(delivered) and db.calls == ai.analyze_receipt.call_count == 0


def test_old_input_change_after_reservation_stops_before_new_intake(monkeypatch):
    runtime, transport, _, port, db, args, _, case = migration(monkeypatch)
    save = runtime.owner.store.save
    def changed(value):
        save(value)
        db.rows['要確認'][1][15] = 'Concurrent owner note'
    runtime.owner.store.save = changed
    with pytest.raises(StateError,match='target_changed'): runtime.stage_legacy(case)
    assert port.intakes == db.calls == 0 and db.rows['要確認'][1][15] == 'Concurrent owner note'
    with pytest.raises(StateError,match='unknown_no_retry'): restored(runtime, transport, args)


def test_legacy_staging_reuses_actual_script_intake_without_new_tabs_or_dispatch(monkeypatch):
    from test_receipt_hosted_connection import ScriptReview
    runtime, _, _, _, db, _, _, case = migration(monkeypatch)
    port = ScriptReview(http_ports=True)
    runtime.review = port
    result = runtime.stage_legacy(case)
    assert result['financial_write_count'] == db.calls == 0
    assert port.state['ui'][0][7] == case['evidence']['review_row'][15]
    assert port.state['ui'][0][8] == 'ready:' + case['entry']['request_id']
    assert len(port.state['cases']) == 2 and len(port.state['requests']) == 1
    assert port.calls == ['intake','lookup']
