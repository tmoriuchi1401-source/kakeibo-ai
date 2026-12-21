"""Real ordinary composition and existing confirmation writer; synthetic IO."""
from copy import deepcopy

import pytest

from app import receipt_purchase_link as link
from app.drive_run_state import StateError
from test_receipt_normal_runtime import opened
from app.receipt_hosted_review import OwnerReviewPort,open_review as actual_open_review


def ready(monkeypatch, *, financial=True, mismatch=False):
    actual, transport, ai, port, db, parent, entry, request, history, source, raw = opened(
        monkeypatch, financial=financial, mismatch=mismatch)
    parsed = ai.analyze_receipt.return_value
    parsed.payment_method = 'auPAY'
    expense = ['synthetic-purchase', parsed.date, parsed.merchant, 'Existing payment', parsed.total,
               '食費', '食品', 'au PAY', 'au PAY', '', 'aupay:synthetic-purchase', 'Preserved memo', 'active']
    payment = [expense[10], 'old timestamp', 'au PAY', 'synthetic-payment-source', parsed.date,
               parsed.merchant, parsed.total, 'au PAY', 'auto_expense', expense[0], 'old hash', 'Purchase']
    db.rows['支出明細'].append(deepcopy(expense))
    db.rows['取込データ'].append(deepcopy(payment))
    db.get = lambda region: [] if region == "'店舗'!A2:C" else db.sheet_rows(region)
    return actual, ai, port, db, source, raw, expense, payment


def test_normal_factory_links_without_new_expense_and_replay_has_no_effect(monkeypatch):
    actual, ai, port, db, source, raw, expense, payment = ready(monkeypatch)
    before = deepcopy(db.rows)
    result = actual.process_bytes(raw, source['mime_type'], source['source_id'])
    assert result['status'] == 'imported' and result['exact_readback']
    assert result['linked_expense_id'] == expense[0]
    assert result['additional_expense_rows'] == result['spending_delta'] == 0
    assert result['financial_write_count'] == db.calls == 2
    assert db.rows['支出明細'] == before['支出明細']
    assert db.rows['レシート'][:-1] == before['レシート']
    assert db.rows['取込データ'][:-1] == before['取込データ']
    assert db.rows['取込データ'][-1][8:10] == ['matched_receipt', expense[0]]
    for title in set(before) - {'レシート', '取込データ'}:
        assert db.rows[title] == before[title]
    saved = deepcopy(db.rows)
    actual.process_bytes(raw, source['mime_type'], source['source_id'])
    assert db.rows == saved and db.calls == 2 and ai.analyze_receipt.call_count == 1


def unrelated_card(db,parsed):
    from datetime import date,timedelta
    from test_receipt_distinct_purchase import payment_fixture
    _,_,expense,imported,_=payment_fixture()
    expense[1]=imported[4]=(date.fromisoformat(parsed.date)+timedelta(days=2)).isoformat()
    expense[4]=imported[6]=parsed.total
    db.rows['支出明細'].append(deepcopy(expense));db.rows['取込データ'].append(deepcopy(imported))


def test_existing_purchase_link_ignores_only_proven_distinct_card_purchase_and_adds_no_spending(monkeypatch):
    actual,ai,_,db,source,raw,expense,_=ready(monkeypatch)
    unrelated_card(db,ai.analyze_receipt.return_value);before=deepcopy(db.rows)
    result=actual.process_bytes(raw,source['mime_type'],source['source_id'])
    assert result['status']=='imported'and result['exact_readback']and result['linked_expense_id']==expense[0]
    assert result['additional_expense_rows']==result['spending_delta']==0 and db.rows['支出明細']==before['支出明細']
    for title in set(before)-{'レシート','取込データ'}:assert db.rows[title]==before[title]
    saved=deepcopy(db.rows);calls=db.calls
    actual.process_bytes(raw,source['mime_type'],source['source_id'])
    assert db.rows==saved and db.calls==calls and ai.analyze_receipt.call_count==1


def test_new_receipt_with_distinct_card_amount_collision_uses_existing_writer_and_exact_replay(monkeypatch):
    actual,_,ai,_,db,_,_,_,_,source,raw=opened(monkeypatch)
    db.get=lambda region:[]if region=="'店舗'!A2:C"else db.sheet_rows(region)
    parsed=ai.analyze_receipt.return_value;unrelated_card(db,parsed);before=deepcopy(db.rows)
    result=actual.process_bytes(raw,source['mime_type'],source['source_id'])
    assert result['status']=='imported'and result['accounting_readback_complete']
    old=before['支出明細'];assert db.rows['支出明細'][:len(old)]==old
    assert sum(row[4]for row in db.rows['支出明細'][len(old):])==parsed.total
    for title in set(before)-{'レシート','支出明細','取込データ'}:assert db.rows[title]==before[title]
    saved=deepcopy(db.rows);calls=db.calls
    actual.process_bytes(raw,source['mime_type'],source['source_id'])
    assert db.rows==saved and db.calls==calls and ai.analyze_receipt.call_count==1


def test_explicit_printed_aupay_payment_label_links_same_purchase(monkeypatch):
    actual,ai,_,db,source,raw,expense,_=ready(monkeypatch)
    before=deepcopy(db.rows['支出明細'])
    ai.analyze_receipt.return_value.payment_method='au PAY支払'
    result=actual.process_bytes(raw,source['mime_type'],source['source_id'])
    assert result['linked_expense_id']==expense[0]and result['spending_delta']==0
    assert db.rows['支出明細']==before and db.calls==2


@pytest.mark.parametrize('label',['カード支払','QR支払','au PAYチャージ','au PAY支払/PayPay支払','au PAYカード支払'])
def test_label_does_not_replace_actual_import_expense_ownership(monkeypatch,label):
    _,ai,_,db,_,_,expense,payment=ready(monkeypatch)
    parsed=ai.analyze_receipt.return_value.model_copy(update={'payment_method':label})
    assert link.existing_purchase(db,parsed)==dict(expense_row=expense,import_row=payment)


def test_financial_off_prepares_link_but_writes_nothing(monkeypatch):
    actual, _, _, db, source, raw, *_ = ready(monkeypatch, financial=False)
    before = deepcopy(db.rows)
    result = actual.process_bytes(raw, source['mime_type'], source['source_id'])
    assert result['reason'] == 'financial_write_off' and db.calls == 0 and db.rows == before
    plan = actual.owner.read()['records'][source['source_id']]['native_plan']
    assert plan['mode'] == link.MODE and [t for t, _ in plan['rows']] == ['レシート', '取込データ']


def test_cold_normal_factory_links_with_registration_OFF_and_actual_Script_reads(monkeypatch):
    from types import SimpleNamespace
    from app import receipt_hosted as hosted,receipt_hosted_review as review
    from app.receipt_normal_scope import completed
    actual,ai,port,db,source,raw,expense,payment=ready(monkeypatch)
    port.call(dict(action='registration_disable'))
    binding=completed(actual.owner.store.value)['config']['after_binding']
    def post(url,*,json,timeout,allow_redirects):
        assert url=='https://script.googleapis.com/v1/scripts/'+binding['deployment_id']+':run'
        assert json['function']=='receiptHostedBackend'
        answer=port.call(dict(action='hosted',command=json['parameters'][0]))
        return SimpleNamespace(status_code=200,json=lambda:dict(done=True,response={
            '@type':'type.googleapis.com/google.apps.script.v1.ExecutionResponse','result':answer}))
    owner=OwnerReviewPort(SimpleNamespace(post=post,get=port.session.get),binding['script_id'],binding['deployment_id'])
    monkeypatch.setattr(review,'_open_port',lambda *_:(owner,binding))
    monkeypatch.setattr(review,'open_review',actual_open_review)
    settings=SimpleNamespace(spreadsheet_id=actual.owner.store.spreadsheet_id,receipt_drive_folder_id=binding['folder_id'])
    env=dict(RUNNER_ENVIRONMENT='github-hosted',RUNNER_OS='Linux')
    cold=hosted.open_pipeline(settings,actual.pipeline,[source],env,native_apply=True)
    cold.writer.readers=db  # Existing memory IO adapter, actual writer unchanged.
    assert cold.review is owner and cold.process_pending()==0
    before=deepcopy(db.rows)
    result=cold.process_bytes(raw,source['mime_type'],source['source_id'])
    assert result['exact_readback'] and result['spending_delta']==result['additional_expense_rows']==0
    assert result['linked_expense_id']==expense[0] and db.calls==2
    assert db.rows['支出明細']==before['支出明細']
    assert db.rows['レシート'][:-1]==before['レシート'] and db.rows['取込データ'][:-1]==before['取込データ']
    assert 'RECEIPT_REVIEW_REGISTER_ENABLED' not in port.state['properties']
    assert cold.process_bytes(raw,source['mime_type'],source['source_id'])['reason']=='durable_receipt_exists'
    assert db.calls==2 and ai.analyze_receipt.call_count==1


def test_same_confirmation_column_corrects_and_registers_link_once(monkeypatch):
    actual, ai, port, db, source, raw, *_ = ready(monkeypatch, mismatch=True)
    expenses = deepcopy(db.rows['支出明細'])
    assert actual.process_bytes(raw, source['mime_type'], source['source_id'])['status'] == 'needs_review'
    entry = port.lookup_source(source['source_id'], source['sha256'])
    port.register_case(entry, items={0: ['Synthetic item', 1, 100, '食費', '食品', '商品', '指定なし', '採用', False]})
    result = actual.register(entry['request_id'])
    assert result['state'] == '記帳済み' and result['exact_readback']
    assert port.read(entry['request_id'])['row'][7] == '記帳済み'
    readback = actual.owner.read()['records'][source['source_id']]['native_readback']
    assert readback['linked_expense_id'] == 'synthetic-purchase'
    assert db.calls == 2 and db.rows['支出明細'] == expenses
    column = port.state['column_grid'][0].index(entry['case_id'])
    formula = port.state['column_cells'][f'9:{column + 1}']['userEnteredValue']['formulaValue']
    assert "'_receipt_requests'!" in formula and 'COLUMN()' in formula
    assert ai.analyze_receipt.call_count == 1


@pytest.mark.parametrize('fault', ['no_target', 'missing_expense', 'void', 'wrong_import', 'wrong_source',
    'amount', 'date', 'payment', 'merchant', 'already_receipt', 'duplicate_import', 'ambiguous', 'refund', 'charge',
    'fractional_import', 'already_linked_import'])
def test_unproven_or_nonpurchase_match_never_appends_spending(monkeypatch, fault):
    actual, _, _, db, source, raw, _, _ = ready(monkeypatch)
    e, p = db.rows['支出明細'][-1], db.rows['取込データ'][-1]
    if fault == 'no_target': p[9] = ''
    elif fault == 'missing_expense': db.rows['支出明細'].pop()
    elif fault == 'void': e[12] = 'excluded'
    elif fault == 'wrong_import': e[10] = 'another-import'
    elif fault == 'wrong_source': e[8] = 'receipt'
    elif fault == 'amount': e[4] += 1
    elif fault == 'date': e[1] = '2025-12-31'
    elif fault == 'payment': e[7] = 'PayPay'
    elif fault == 'merchant': e[2] = 'Unrelated merchant'
    elif fault == 'already_receipt': e[9] = 'R-another'
    elif fault == 'duplicate_import': db.rows['取込データ'].append(deepcopy(p))
    elif fault == 'ambiguous':
        second = deepcopy(p); second[0] = 'aupay:second'; db.rows['取込データ'].append(second)
    elif fault == 'refund': p[11] = '返金'
    elif fault == 'charge': p[11] = 'AU PAY 残高オートチャージ'
    elif fault == 'fractional_import': p[6] += 0.5
    elif fault == 'already_linked_import':
        other = deepcopy(p); other[0] = 'receipt:another-source'; other[2] = 'receipt'
        db.rows['取込データ'].append(other)
    before = deepcopy(db.rows)
    result = actual.process_bytes(raw, source['mime_type'], source['source_id'])
    assert result['status'] == 'needs_review' and db.calls == 0 and db.rows == before


@pytest.mark.parametrize('payment', ['', '不明', '現金', 'クレジットカード', 'Smart Code', '電子マネー', 'PayPay'])
def test_optional_payment_links_without_overwriting_existing_payment(monkeypatch, payment):
    actual, ai, _, db, source, raw, expense, _ = ready(monkeypatch)
    ai.analyze_receipt.return_value.payment_method = payment
    before=deepcopy(db.rows['支出明細'])
    result = actual.process_bytes(raw, source['mime_type'], source['source_id'])
    assert result['status']=='imported' and result['linked_expense_id']==expense[0]
    assert result['spending_delta']==result['additional_expense_rows']==0 and db.calls==2
    assert db.rows['支出明細']==before and db.rows['レシート'][-1][4]==payment


@pytest.mark.parametrize('payment', ['', 'SmartCode', 'クレジットカード', '現金'])
def test_unposted_cashless_import_with_generic_payment_cannot_become_new_spending(monkeypatch, payment):
    actual, ai, _, db, source, raw, *_ = ready(monkeypatch)
    ai.analyze_receipt.return_value.payment_method = payment
    db.rows['支出明細'].pop()
    before = deepcopy(db.rows)
    assert actual.process_bytes(raw, source['mime_type'], source['source_id'])['status'] == 'needs_review'
    assert db.calls == 0 and db.rows == before


def test_aliases_use_existing_table_and_extra_duplicate_still_holds(monkeypatch):
    actual, ai, _, db, source, raw, *_ = ready(monkeypatch)
    ai.analyze_receipt.return_value.merchant = 'Different receipt label'
    original_get = db.get
    db.get = lambda region: [['alias-id', 'Different receipt label', 'Synthetic shop']] if region == "'店舗'!A2:C" else original_get(region)
    # Only the proved purchase is exempt: an additional possible expense is held.
    other = deepcopy(db.rows['支出明細'][-1]); other[0] = 'another-expense'
    db.rows['支出明細'].append(other)
    assert actual.process_bytes(raw, source['mime_type'], source['source_id'])['status'] == 'needs_review'
    assert db.calls == 0


@pytest.mark.parametrize('fault,expected_calls', [(('before', 1), 1), (('after', 1), 1), (('before', 2), 2)])
def test_partial_or_unknown_stays_fenced_without_gap_fill(monkeypatch, fault, expected_calls):
    actual, _, _, db, source, raw, *_ = ready(monkeypatch)
    expenses = deepcopy(db.rows['支出明細'])
    db.fault = fault
    with pytest.raises(StateError): actual.process_bytes(raw, source['mime_type'], source['source_id'])
    before = deepcopy(db.rows)
    with pytest.raises(StateError): actual.process_bytes(raw, source['mime_type'], source['source_id'])
    assert db.calls == expected_calls and db.rows == before and db.rows['支出明細'] == expenses


def test_lost_final_reply_reconciles_full_exact_link_once(monkeypatch):
    actual, _, _, db, source, raw, *_ = ready(monkeypatch)
    expenses = deepcopy(db.rows['支出明細']); db.fault = ('after', 2)
    result = actual.process_bytes(raw, source['mime_type'], source['source_id'])
    assert result['status'] == 'imported' and result['exact_readback']
    assert db.calls == 2 and db.rows['支出明細'] == expenses


def test_payment_changes_between_appends_stop_without_second_write(monkeypatch):
    actual, _, _, db, source, raw, *_ = ready(monkeypatch)
    original_append = db.append_raw
    def append(title, rows):
        original_append(title, rows)
        if db.calls == 1: db.rows['支出明細'][-1][11] = 'Concurrent owner edit'
    db.append_raw = append
    with pytest.raises(StateError): actual.process_bytes(raw, source['mime_type'], source['source_id'])
    assert db.calls == 1


@pytest.mark.parametrize('failure', ['source', 'parent'])
def test_permission_loss_after_final_write_is_not_reported_as_success(monkeypatch, failure):
    actual, _, port, db, source, raw, *_ = ready(monkeypatch)
    original_append = db.append_raw
    def append(title, rows):
        original_append(title, rows)
        if db.calls == 2:
            if failure == 'source': actual.verify_source = lambda source: False
            else: actual.writer.authority.ledger.fail('receipts')
    db.append_raw = append
    with pytest.raises(StateError): actual.process_bytes(raw, source['mime_type'], source['source_id'])
    assert db.calls == 2
    with pytest.raises(StateError): actual.owner.read()


def card_ready(monkeypatch):
    from app.auto_expense import expense_id
    actual,ai,port,db,source,raw,expense,payment=ready(monkeypatch)
    eid=expense_id('aupaycard-mail:'+'a'*24+':001')
    for row in (expense,db.rows['支出明細'][-1]):
        row[0]=eid;row[7]='通常払い';row[8]='au PAYカード';row[10]='aupaycard-mail:'+'a'*24+':001'
    for row in (payment,db.rows['取込データ'][-1]):
        row[0]=expense[10];row[2]='au PAYカード';row[7]='通常払い';row[9]=eid
    ai.analyze_receipt.return_value.payment_method='au PAYカード'
    return actual,ai,port,db,source,raw,expense,payment


def test_real_card_importer_payment_kind_links_through_actual_factory_without_spending(monkeypatch):
    actual,ai,_,db,source,raw,expense,payment=card_ready(monkeypatch)
    before=deepcopy(db.rows)
    result=actual.process_bytes(raw,source['mime_type'],source['source_id'])
    assert result['linked_expense_id']==expense[0]and result['spending_delta']==result['additional_expense_rows']==0
    assert db.calls==2 and db.rows['支出明細']==before['支出明細']
    assert db.rows['取込データ'][:-1]==before['取込データ']
    saved=deepcopy(db.rows);actual.process_bytes(raw,source['mime_type'],source['source_id'])
    assert db.rows==saved and db.calls==2 and ai.analyze_receipt.call_count==1


@pytest.mark.parametrize('change',['wrong_id','different_kind','revolving','transfer'])
def test_card_kind_support_never_infers_provider_or_other_payment_contract(monkeypatch,change):
    actual,ai,_,db,source,raw,_,_=card_ready(monkeypatch)
    if change=='wrong_id':db.rows['支出明細'][-1][0]='another-expense'
    elif change=='different_kind':db.rows['取込データ'][-1][7]='au PAYカード'
    elif change=='revolving':db.rows['取込データ'][-1][7]=db.rows['支出明細'][-1][7]='リボ払い'
    else:db.rows['取込データ'][-1][11]='au PAY 残高オートチャージ'
    before=deepcopy(db.rows)
    if change=='transfer':
        assert link.existing_purchase(db,ai.analyze_receipt.return_value)is None
        assert actual.process_bytes(raw,source['mime_type'],source['source_id'])['status']=='needs_review'
    else:
        with pytest.raises(StateError):link.existing_purchase(db,ai.analyze_receipt.return_value)
    assert db.rows==before and db.calls==0


@pytest.mark.parametrize('label',['不明','Smart Code','クレジットカード','電子マネー'])
def test_no_existing_candidate_can_post_unknown_or_generic_payment(monkeypatch,label):
    actual,ai,_,db,source,raw,expense,payment=ready(monkeypatch)
    db.rows['支出明細'].remove(expense);db.rows['取込データ'].remove(payment)
    ai.analyze_receipt.return_value.payment_method=label
    result=actual.process_bytes(raw,source['mime_type'],source['source_id'])
    assert result['status']=='imported' and db.calls==3
    assert db.rows['支出明細'][-1][7]==label and db.rows['レシート'][-1][4]==label


def test_matching_payment_label_cannot_select_among_different_provider_candidates(monkeypatch):
    actual,ai,_,db,source,raw,_,payment=ready(monkeypatch)
    other=deepcopy(payment);other[0]='paypay:other';other[2]=other[7]='PayPay'
    db.rows['取込データ'].append(other)
    before=deepcopy(db.rows)
    with pytest.raises(StateError,match='ambiguous'):link.existing_purchase(db,ai.analyze_receipt.return_value)
    assert actual.process_bytes(raw,source['mime_type'],source['source_id'])['status']=='needs_review'
    assert db.rows==before and db.calls==0


def test_amount_without_store_identity_cannot_link_or_fall_through(monkeypatch):
    actual,ai,_,db,source,raw,_,_=ready(monkeypatch)
    ai.analyze_receipt.return_value.merchant='Unrelated branch'
    ai.analyze_receipt.return_value.payment_method='不明'
    assert link.existing_purchase(db,ai.analyze_receipt.return_value)is None
    before=deepcopy(db.rows)
    assert actual.process_bytes(raw,source['mime_type'],source['source_id'])['status']=='needs_review'
    assert db.rows==before and db.calls==0


def test_generic_card_links_using_unchanged_native_card_ownership(monkeypatch):
    actual,ai,_,db,source,raw,expense,_=card_ready(monkeypatch)
    ai.analyze_receipt.return_value.payment_method='クレジットカード'
    before=deepcopy(db.rows['支出明細'])
    result=actual.process_bytes(raw,source['mime_type'],source['source_id'])
    assert result['linked_expense_id']==expense[0] and result['spending_delta']==0
    assert db.rows['支出明細']==before and db.calls==2
