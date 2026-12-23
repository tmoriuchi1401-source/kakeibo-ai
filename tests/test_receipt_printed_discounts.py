from copy import deepcopy
from dataclasses import replace
import pytest
from app.drive_run_state import StateError
from app.receipt_printed_discounts import positioned_facts
from app.receipt_settlement import add_external_tax,normalize_readings
from app.page_receipt_model import PageReceiptExtraction
from test_receipt_settlement import receipt,CAT

PRINT='商品A 500\n商品B 600\n★割引(10%) -100\n小計 1000\n税込金額合計 1080\n買物袋持参割 -10\n合計 1070\n8%税抜対象額 991\n8%税額 79'


def raw():
    result=receipt((500,600,-100,-10),1070)
    result.items[2].name='★割引(10%)';result.items[3].name='買物袋持参割'
    return result


def test_printed_pre_and_post_tax_discounts_preserve_all_rows_and_rounding():
    facts,proof=positioned_facts(PRINT)
    assert facts.tax==80 and facts.tax!=79 and facts.method=='printed_subtotal_tax_bridge'
    assert proof.before_net==(-100,) and proof.after_gross==(-10,)
    result=raw();before=deepcopy(result)
    with pytest.raises(StateError):add_external_tax(result,facts,CAT)
    normalized=add_external_tax(result,facts,CAT,printed_discounts=proof)
    assert normalized.items[:-1]==before.items and result==before
    assert normalized.items[-1].name=='外税' and normalized.items[-1].amount==80
    assert sum(i.amount for i in normalized.items)==normalized.total==1070
    assert proof.evidence_digest in normalized.items[-1].note
    assert add_external_tax(normalized,facts,CAT,printed_discounts=proof)==normalized


def test_printed_discount_before_net_can_have_no_post_tax_discount():
    text='値引 -100\n小計 1000\n8%税額 80\n税込金額合計 1080'
    facts,proof=positioned_facts(text)
    result=receipt((500,600,-100),1080);result.items[-1].name='値引'
    normalized=add_external_tax(result,facts,CAT,printed_discounts=proof)
    assert facts.method=='printed_external_tax' and proof.after_gross==()
    assert [i.amount for i in normalized.items]==[500,600,-100,80]


@pytest.mark.parametrize('text',[
    PRINT.replace('★割引(10%) -100\n',''),
    PRINT.replace('★割引(10%) -100','返品 -100'),
    PRINT.replace('★割引(10%) -100','割引券 -100'),
    PRINT.replace('★割引(10%) -100\n','').replace('小計 1000','小計 1000\n★割引(10%) -100'),
    PRINT.replace('買物袋持参割 -10\n','')+'\n買物袋持参割 -10',
    PRINT.replace('小計 1000','小計 999'),
    PRINT.replace('小計 1000','小計 1000\n小計 1000'),
    PRINT.replace('8%税額 79','8%税額 80'),
    PRINT.replace('8%税抜対象額 991','8%税抜対象額 990'),
    PRINT+'\n10%税額 0',PRINT+'\n商品券利用 -500',PRINT+'\n内税80',
])
def test_ambiguous_discount_positions_or_tax_evidence_stay_held(text):
    try:facts,proof=positioned_facts(text)
    except StateError:return
    with pytest.raises(StateError):add_external_tax(raw(),facts,CAT,printed_discounts=proof)


def test_position_evidence_does_not_cover_changed_or_reordered_negative_items():
    facts,proof=positioned_facts(PRINT)
    for changed in (replace(proof,before_net=(-90,)),replace(proof,after_gross=(-9,)),
                    replace(proof,facts_digest='a'*64),replace(proof,source_digest='b'*64)):
        with pytest.raises(StateError):add_external_tax(raw(),facts,CAT,printed_discounts=changed)
    result=raw();result.items[2],result.items[3]=result.items[3],result.items[2]
    with pytest.raises(StateError):add_external_tax(result,facts,CAT,printed_discounts=proof)
    for field,value in [('amount',-99),('name','商品券')]:
        result=raw();setattr(result.items[2],field,value)
        with pytest.raises(StateError):add_external_tax(result,facts,CAT,printed_discounts=proof)


def test_printed_discount_proof_keeps_category_allocation_and_total_guards():
    facts,proof=positioned_facts(PRINT)
    result=raw();result.items[1].major_category='日用品';result.items[1].minor_category='洗剤'
    with pytest.raises(StateError,match='category_allocation_required'):
        add_external_tax(result,facts,CAT,printed_discounts=proof)
    result=raw();result.total+=1
    with pytest.raises(StateError,match='goods_discount_total_conflict'):
        add_external_tax(result,facts,CAT,printed_discounts=proof)


def test_pair_normalization_keeps_names_quantities_and_disagreement():
    from test_pdf_intake_runner import rig
    from app.page_receipt_model import PageUnit
    from app.general_receipt_completion import draft
    runner,key,uid,db=rig();state=runner.store.load();page=state['pages'][key]
    manifest=page['units'][uid]['candidate']['manifest']
    first=PageReceiptExtraction.model_validate(dict(receipts=[dict(bbox=dict(left=0,top=0,right=1,bottom=1),
        receipt=raw().model_dump(),item_boxes=[])],separation_complete=True,
        mixed_page_kind_suspected=False,cross_page_continuation_suspected=False))
    second=deepcopy(first);second.receipts[0].receipt.items[0].name='別商品'
    original=deepcopy([first,second]);normalized=normalize_readings([first,second],{1:PRINT},CAT)
    samples=[r.receipts[0].receipt for r in normalized]
    assert all([i.amount for i in r.items]==[500,600,-100,-10,80] for r in samples)
    assert [r.items[0].name for r in samples]==[first.receipts[0].receipt.items[0].name,'別商品']
    assert [first,second]==original
    value=draft(PageUnit.model_validate(page['page']),manifest,uid,samples,categories=CAT,text=PRINT)
    assert 'reread_item_structure_changed' in value['hard_issues']
    assert value['accounting_allowed'] is False and not db.writes


def test_numeric_tax_facts_never_authorize_unresolved_voucher_use():
    from app.pdf_receipt_policy import apply_receipt_policy
    text=PRINT+'\n商品券利用500'
    facts,proof=positioned_facts(text)
    normalized=add_external_tax(raw(),facts,CAT,printed_discounts=proof)
    assert sum(i.amount for i in normalized.items)==normalized.total
    issues,_=apply_receipt_policy(normalized,CAT,text=text)
    assert 'ポイント券の値引き・支払手段の確認が必要' in issues


def test_repeated_equal_discounts_are_preserved_not_deduplicated():
    text=PRINT.replace('★割引(10%) -100','値引 -50\n値引 -50')
    facts,proof=positioned_facts(text)
    result=raw();result.items[2].name='値引';result.items[2].amount=-50
    result.items.insert(3,deepcopy(result.items[2]))
    normalized=add_external_tax(result,facts,CAT,printed_discounts=proof)
    assert [i.amount for i in normalized.items]==[500,600,-50,-50,-10,80]
    result.items.pop(2)
    with pytest.raises(StateError):add_external_tax(result,facts,CAT,printed_discounts=proof)


def test_one_changed_reading_never_leaves_a_half_normalized_pair():
    first=PageReceiptExtraction.model_validate(dict(receipts=[dict(bbox=dict(left=0,top=0,right=1,bottom=1),
        receipt=raw().model_dump(),item_boxes=[])],separation_complete=True,
        mixed_page_kind_suspected=False,cross_page_continuation_suspected=False))
    second=deepcopy(first);second.receipts[0].receipt.items[2].amount=-99
    values=[first,second];before=deepcopy(values)
    assert normalize_readings(values,{1:PRINT},CAT)==before and values==before


def test_single_printed_tax_with_no_discounts_keeps_full_document_voucher_hold():
    from app.pdf_receipt_policy import apply_receipt_policy
    text='小計1000\n税込金額合計1080\n8%税額80\n商品券広告'
    facts,proof=positioned_facts(text)
    result=receipt((500,500),1080)
    normalized=add_external_tax(result,facts,CAT,printed_discounts=proof)
    assert proof.before_net==proof.after_gross==()
    assert [i.amount for i in normalized.items]==[500,500,80]
    assert 'ポイント券の値引き・支払手段の確認が必要' in apply_receipt_policy(normalized,CAT,text=text)[0]


@pytest.mark.parametrize('text',[
    '返品 -100\n小計1000\n消費税80\n総合計1080',
    '値引 -100\n小計1000\n消費税80\n総合計1080',
    '小計1000\n消費税80\n総合計1080\n値引 -100\n合計1080',
])
def test_failed_position_evidence_cannot_fall_back_to_tax_only_normalization(text):
    result=receipt((500,500),1080)
    reading=PageReceiptExtraction.model_validate(dict(receipts=[dict(bbox=dict(left=0,top=0,right=1,bottom=1),
        receipt=result.model_dump(),item_boxes=[])],separation_complete=True,
        mixed_page_kind_suspected=False,cross_page_continuation_suspected=False))
    values=[reading,deepcopy(reading)];before=deepcopy(values)
    assert normalize_readings(values,{1:text},CAT)==before and values==before
