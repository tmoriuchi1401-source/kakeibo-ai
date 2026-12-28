from copy import deepcopy
import pytest

from app.drive_run_state import StateError
from app.receipt_printed_discounts import positioned_facts
from app.receipt_settlement import printed_facts,add_external_tax,normalize_readings
from app.page_receipt_model import PageReceiptExtraction
from test_receipt_settlement import receipt,CAT


PLAIN='小計 1000\n8%税額 80\n合計 1080'


def test_one_explicit_total_is_sufficient_with_printed_net_and_tax():
    facts,proof=positioned_facts(PLAIN)
    assert printed_facts(PLAIN)==facts
    assert (facts.net,facts.tax,facts.gross,facts.payable)==(1000,80,1080,1080)
    assert proof.before_net==proof.after_gross==()
    raw=receipt((500,500),1080);before=deepcopy(raw)
    result=add_external_tax(raw,facts,CAT,printed_discounts=proof)
    assert [i.amount for i in result.items]==[500,500,80]and raw==before
    assert add_external_tax(result,facts,CAT,printed_discounts=proof)==result


def test_discount_before_printed_net_remains_explicit_and_not_counted_twice():
    text='値引 -100\n小計 1000\n8%税額 80\n合計 1080'
    facts,proof=positioned_facts(text)
    raw=receipt((500,600,-100),1080);raw.items[-1].name='値引'
    result=add_external_tax(raw,facts,CAT,printed_discounts=proof)
    assert proof.before_net==(-100,)and proof.after_gross==()
    assert [i.amount for i in result.items]==[500,600,-100,80]


@pytest.mark.parametrize('text',[
    '小計 1000\n合計 1080',
    PLAIN.replace('80','81',1),
    PLAIN+'\n合計 1080',
    PLAIN+'\n合計 不明',
    PLAIN+'\n総合計 不明',
    PLAIN+'\n総合計 1080\n総合計 1090',
    PLAIN.replace('合計 1080','合計点数1080'),
    PLAIN.replace('合計 1080','合計対象1080'),
    PLAIN.replace('小計 1000','小計 1000\n小計 1000'),
    PLAIN+'\n内税80',
    '小計 1000\n値引 -10\n8%税額 80\n合計 1070',
])
def test_absent_ambiguous_or_inconsistent_fiscal_evidence_still_fails(text):
    with pytest.raises(StateError):positioned_facts(text)


def test_a_printed_total_is_not_a_category_or_voucher_approval():
    facts,proof=positioned_facts(PLAIN)
    raw=receipt((500,500),1080,pairs=[('食費','外食'),('日用品','洗剤')])
    with pytest.raises(StateError,match='category_allocation_required'):
        add_external_tax(raw,facts,CAT,printed_discounts=proof)
    with pytest.raises(StateError):printed_facts(PLAIN+'\n商品券利用500')
    with pytest.raises(StateError):printed_facts(PLAIN,voucher_decision='discount')


def pair():
    raw=receipt((500,500,80),1080)
    raw.items[-1].name='外税';raw.items[-1].major_category='日用品';raw.items[-1].minor_category='洗剤'
    reading=PageReceiptExtraction.model_validate(dict(receipts=[dict(bbox=dict(left=0,top=0,right=1,bottom=1),
        receipt=raw.model_dump(),item_boxes=[])],separation_complete=True,mixed_page_kind_suspected=False,cross_page_continuation_suspected=False))
    return [reading,deepcopy(reading)]


def test_printed_existing_tax_follows_only_the_complete_corroborated_product_category():
    readings=pair();before=deepcopy(readings)
    normalized=normalize_readings(readings,{1:PLAIN},CAT)
    assert readings==before
    for actual,old in zip(normalized,before):
        raw=actual.receipts[0].receipt;prior=old.receipts[0].receipt
        assert raw.items[:-1]==prior.items[:-1]
        assert (raw.items[-1].major_category,raw.items[-1].minor_category)==('食費','外食')
        assert '原本税カテゴリ根拠:'in raw.items[-1].note
        assert [(i.name,i.quantity,i.amount)for i in raw.items]==[(i.name,i.quantity,i.amount)for i in prior.items]
        assert raw.total==prior.total==1080
    assert normalize_readings(normalized,{1:PLAIN},CAT)==normalized
    facts,proof=positioned_facts(PLAIN)
    # Existing manual-input/tax-append callers keep their explicit category.
    assert add_external_tax(before[0].receipts[0].receipt,facts,CAT,printed_discounts=proof)==before[0].receipts[0].receipt


@pytest.mark.parametrize('fault',['missing_print','amount','quantity','name','category','confidence','tax_name','long_note'])
def test_existing_tax_category_is_not_normalized_without_all_required_evidence(fault):
    readings=pair();text=PLAIN
    if fault=='missing_print':text='合計 1080'
    elif fault=='amount':readings[1].receipts[0].receipt.items[0].amount=499
    elif fault=='quantity':readings[1].receipts[0].receipt.items[0].quantity=2
    elif fault=='name':readings[1].receipts[0].receipt.items[0].name='違う商品'
    elif fault=='category':readings[1].receipts[0].receipt.items[0].major_category='日用品';readings[1].receipts[0].receipt.items[0].minor_category='洗剤'
    elif fault=='confidence':readings[1].receipts[0].receipt.items[0].confidence=.6
    elif fault=='tax_name':
        for reading in readings:reading.receipts[0].receipt.items[-1].name='内消費税'
    else:
        for reading in readings:reading.receipts[0].receipt.items[-1].note='x'*300
    before=deepcopy(readings);normalized=normalize_readings(readings,{1:text},CAT)
    assert readings==before
    assert all(r.receipts[0].receipt.items[-1].minor_category=='洗剤'for r in normalized)
