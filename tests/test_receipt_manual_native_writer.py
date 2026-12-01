"""Manual native adapter only. No factory activation, live grant or Google IO."""
from copy import deepcopy
from hashlib import sha256
import json

import pytest

from app.drive_run_state import StateError
from app.receipt_hosted_writer import ReviewOnlyReceiptAuthority
from app.production_ledger import ProductionLedger, initial_ledger
from test_receipt_purpose_owner import manual_rig, manual_register, register, review_only_plan
from test_receipt_reimport_production import MemoryTransport


def prepared(monkeypatch, *, classification='unknown', kind='一般（非医療）', category=('食費', '食品')):
    runtime, transport, ai, port, db, args, parent, entry, service, case = manual_rig(monkeypatch, classification)
    runtime.stage_native(entry)
    rid = manual_register(port, entry, kind=kind, category=category)
    frozen = deepcopy(port.read(rid))
    snapshot = json.loads(frozen['row'][5])
    before = deepcopy(db.rows)
    plan = runtime.writer.prepare_manual(entry, snapshot)
    assert db.rows == before and db.calls == 0
    return runtime, transport, ai, port, db, parent, entry, snapshot, plan, before, frozen


def test_manual_frozen_input_reuses_exact_native_writer_without_historical_analysis(monkeypatch):
    runtime, transport, ai, port, db, parent, entry, snapshot, plan, before, frozen = prepared(monkeypatch)
    assert [s['mode'] for s in plan['steps']] == ['update', 'append', 'append', 'update']
    assert [r[3:5] for title, r in plan['rows'] if title == '支出明細'] == [['Product A', 500], ['Product B', 868]]
    assert plan['parsed']['date'] == '2026-01-03' and plan['parsed']['merchant'] == 'Owner corrected shop'
    assert plan['manual_entry'] == entry and plan['manual_snapshot'] == snapshot
    assert plan['legacy'] == json.loads(entry['native_snapshot_json'])
    assert plan['parsed']['total'] == 1368
    checks = []
    def intent(expected):
        assert expected == plan
        checks.append(db.calls)
    result = runtime.writer.apply(plan, verify_intent=intent)
    assert result['exact_readback'] and result['write_count'] == db.calls == 4
    assert runtime.writer.reconcile(plan)[0] == 'written'
    assert db.rows['要確認'] == before['要確認'] and db.rows['収入明細'] == before['収入明細']
    assert db.rows['支出明細'][1] == before['支出明細'][1]
    assert sum(r[4] for r in db.rows['支出明細'][2:]) == 1368
    assert port.read(frozen['entry']['request_id']) == frozen
    assert runtime.owner.read()['financial_write_enabled'] is False
    assert ai.analyze_receipt.call_count == 0 and checks
    with pytest.raises(StateError, match='reconciliation_required'):
        runtime.writer.apply(plan, verify_intent=intent)
    assert db.calls == 4


def test_review_only_authority_can_prepare_but_cannot_apply_manual_plan(monkeypatch):
    runtime, _, ai, _, db, parent, entry, snapshot, _, before, _ = prepared(monkeypatch)
    plan = review_only_plan(runtime, entry)
    ready = ProductionLedger(MemoryTransport(initial_ledger(parent.binding)), parent.binding)
    env = dict(runtime.writer.authority.env)
    env.pop('RECEIPT_PARENT_ATTEMPT')
    env.update(RECEIPT_REVIEW_ONLY_PARENT_SHA256=sha256(ready.payload).hexdigest(),
               GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(dict(review_only_plan=plan)))
    runtime.writer.authority = ReviewOnlyReceiptAuthority(env, ready)
    plan = runtime.writer.prepare_manual(entry, snapshot)
    with pytest.raises(StateError, match='financial_write_forbidden'):
        runtime.writer.apply(plan, verify_intent=lambda _: None)
    assert db.rows == before and db.calls == ai.analyze_receipt.call_count == 0


@pytest.mark.parametrize('change', ['parent', 'intent', 'input', 'judgment', 'category', 'unrelated'])
def test_manual_plan_revalidates_authority_input_and_every_old_row_before_writing(monkeypatch, change):
    runtime, _, ai, _, db, parent, entry, snapshot, plan, _, _ = prepared(monkeypatch)
    def intent(_):
        if change == 'intent':raise StateError('synthetic_intent_changed')
    if change == 'parent':parent.fail('receipts')
    elif change == 'input':plan['manual_snapshot']['inputs']['amount'] = 1369
    elif change == 'judgment':db.rows['要確認'][1][11] = '保留'
    elif change == 'category':db.categories = lambda: [('食費', 'changed')]
    elif change == 'unrelated':db.rows['支出明細'][1][4] = 100
    before = deepcopy(db.rows)
    with pytest.raises(StateError):runtime.writer.apply(plan, verify_intent=intent)
    assert db.rows == before and db.calls == ai.analyze_receipt.call_count == 0


@pytest.mark.parametrize('fault', [('before', 2), ('after', 2)])
def test_manual_partial_write_retains_exact_plan_and_never_gap_fills(monkeypatch, fault):
    runtime, _, ai, _, db, _, _, _, plan, _, _ = prepared(monkeypatch)
    frozen_plan = deepcopy(plan)
    db.fault = fault
    with pytest.raises(StateError, match='write_unknown'):
        runtime.writer.apply(plan, verify_intent=lambda _: None)
    assert runtime.writer.reconcile(plan)[0] == 'partial'
    calls = db.calls
    with pytest.raises(StateError, match='reconciliation_required'):
        runtime.writer.apply(plan, verify_intent=lambda _: None)
    assert db.calls == calls and plan == frozen_plan and ai.analyze_receipt.call_count == 0


def test_manual_lost_final_response_requires_exact_readback_without_resend(monkeypatch):
    runtime, _, ai, _, db, _, _, _, plan, _, _ = prepared(monkeypatch)
    db.fault = ('after', 4)
    assert runtime.writer.apply(plan, verify_intent=lambda _: None)['exact_readback'] is True
    assert db.calls == 4 and ai.analyze_receipt.call_count == 0


def test_medical_manual_adapter_preserves_privacy_and_original_evidence(monkeypatch):
    runtime, _, ai, _, db, _, entry, _, plan, before, _ = prepared(
        monkeypatch, classification='medical', kind='医療', category=('医療・保険', '病院'))
    evidence = deepcopy(plan['legacy'])
    assert plan['manual_snapshot']['inputs']['kind'] == '医療'
    assert runtime.writer.apply(plan, verify_intent=lambda _: None)['exact_readback'] is True
    assert all(r[5:7] == ['医療・保険', '病院'] for r in db.rows['支出明細'][2:])
    assert db.rows['要確認'] == before['要確認'] and plan['legacy'] == evidence
    assert entry['source']['classification'] == 'medical' and ai.analyze_receipt.call_count == 0


@pytest.mark.parametrize('overflow', [False, True])
def test_manual_tax_and_discount_items_reach_the_same_writer_without_total_collapse(monkeypatch, overflow):
    runtime, _, ai, port, db, _, _, entry, _, _ = manual_rig(monkeypatch)
    runtime.stage_native(entry);row = port.state['ui'][0]
    if overflow:
        for n in range(8):
            row[9+n*9:18+n*9] = [f'Synthetic item {n}', 1, 125, '食費', '食品', '商品', '指定なし', '採用', False]
        row[7] = '原本の外税：税抜1000円／税率8%／税額80円／税込1080円。'
        expected = [125]*8 + [80];total = 1080
    else:
        row[9:18] = ['Synthetic product', 1, 1200, '食費', '食品', '商品', '指定なし', '採用', False]
        row[18:27] = ['Synthetic external tax', 1, 200, '食費', '食品', '外税', '商品1', '採用', False]
        row[27:36] = ['Synthetic discount', 1, -32, '食費', '食品', '値引き', '商品1', '採用', False]
        expected = [1200, 200, -32];total = 1368
    row[96] = '税別'
    rid = register(port, entry, dict(kind='一般（非医療）', date='2026-01-03', merchant='Synthetic manual shop', amount=total, payment='現金'))
    plan = runtime.writer.prepare_manual(entry, json.loads(port.read(rid)['row'][5]))
    assert [r[4] for title, r in plan['rows'] if title == '支出明細'] == expected
    assert runtime.writer.apply(plan, verify_intent=lambda _: None)['exact_readback'] is True
    assert [r[4] for r in db.rows['支出明細'][2:]] == expected
    assert sum(expected) == total and ai.analyze_receipt.call_count == 0


def test_same_payment_manual_plan_links_only_and_never_appends_expense(monkeypatch):
    from app.receipt_draft_reconciliation import replacement
    runtime, _, ai, port, db, _, _, entry, _, _ = manual_rig(monkeypatch)
    proof = json.loads(entry['native_snapshot_json']);old = proof['before']['import_rows'][0]
    expense = deepcopy(db.rows['支出明細'][1])
    expense[:3] = ['synthetic-paypay-existing', old[4], old[5]]
    expense[4] = old[6];expense[7:11] = ['PayPay', 'PayPay', '', 'paypay:synthetic-existing']
    payment = deepcopy(old)
    payment[0:4] = [expense[10], old[1], 'PayPay', 'synthetic-existing']
    payment[7:10] = ['PayPay', 'auto_expense', expense[0]]
    db.rows['支出明細'].append(expense);db.rows['取込データ'].append(payment)
    witness = dict(owner_same_payment=True, expense_row=deepcopy(expense), import_row=deepcopy(payment),
                   decision_reference='Synthetic explicit same-payment owner decision')
    current_source = dict(entry['source'], version=str(int(entry['source']['version']) + 1))
    entry = replacement(entry, current_source, proof['before'], existing_payment=witness)
    runtime.stage_native(entry)
    row = port.state['ui'][0]
    row[9:18] = ['Product A', 1, 500, '食費', '食品', '商品', '指定なし', '採用', False]
    row[18:27] = ['Product B', 1, 868, '食費', '食品', '商品', '指定なし', '採用', False]
    rid = register(port, entry, dict(kind='一般（非医療）', date=old[4], merchant=old[5], amount=old[6], payment='PayPay'))
    snapshot = json.loads(port.read(rid)['row'][5]);before = deepcopy(db.rows)
    plan = runtime.writer.prepare_manual(entry, snapshot)
    assert [s['title'] for s in plan['steps']] == ['レシート', '取込データ']
    result = runtime.writer.apply(plan, verify_intent=lambda _: None)
    assert result['exact_readback'] and result['write_count'] == 2
    assert db.rows['支出明細'] == before['支出明細']
    assert db.rows['取込データ'][-1] == before['取込データ'][-1]
    assert db.rows['取込データ'][1][9] == expense[0]
    assert db.rows['要確認'] == before['要確認'] and ai.analyze_receipt.call_count == 0
