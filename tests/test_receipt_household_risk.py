"""Transaction safety and allocation uncertainty must not be conflated."""
from copy import deepcopy
from dataclasses import replace
import pytest
from app.receipt_household_risk import Context,assess,name_key
from app.receipt_plan.models import ReceiptItem,ReceiptResult

CATEGORIES=[('生活','食品'),('生活','雑貨')]
SAFE=Context(**{key:True for key in ('privacy_normal','source_fresh','transaction_identified',
 'duplicate_clear','reservation_clear','segmentation_clear','total_independently_verified','settlement_clear')})

def receipt():
    return ReceiptResult(date='2026-01-02',total=1000,merchant='合成店',items=[
        ReceiptItem(name='ＡＢＣ 500ml',quantity=None,amount=600,major_category='生活',minor_category='食品'),
        ReceiptItem(name='雑貨',quantity=2,amount=400,major_category='生活',minor_category='雑貨')])

def evaluate(result=None,reading=None,context=SAFE):
    result=result or receipt()
    return assess(result,[reading or deepcopy(result)],CATEGORIES,context)

def test_display_difference_is_final_candidate_but_stop_and_off_remain():
    one=receipt();two=deepcopy(one);two.items[0].name='abc500ml'
    before=(one.model_dump(),two.model_dump())
    out=evaluate(one,two)
    assert out['route']=='final_candidate' and out['uncertainties']==[]
    assert out['execution_blockers']==['editing_STOP','financial_OFF']
    assert not out['posting_authority'] and not out['original_completion_authority']
    assert (one.model_dump(),two.model_dump())==before
    assert one.items[0].quantity is None

@pytest.mark.parametrize('field',[
 'privacy_normal','source_fresh','transaction_identified','duplicate_clear',
 'reservation_clear','segmentation_clear','total_independently_verified','settlement_clear'])
def test_total_equality_never_bypasses_transaction_fence(field):
    out=evaluate(context=replace(SAFE,**{field:False}))
    assert out['risk']=='high' and out['route']=='hold'

def test_printed_total_conflict_is_high_even_when_one_read_balances():
    other=receipt();other.total=1100
    out=evaluate(reading=other)
    assert out['risk']=='high' and 'transaction_fields_disagree' in out['transaction_blockers']

def test_balanced_item_disagreement_is_visible_provisional_candidate():
    other=receipt();other.items[0].amount=500;other.items[1].amount=500
    out=evaluate(reading=other)
    assert out['risk']=='medium' and out['unallocated_amount']==1000
    assert out['confirmed_allocations']==[] and not out['provisional_writer_available']
    assert {u['field'] for u in out['uncertainties']}=={'amount','allocation'}

def test_partial_known_allocation_and_positive_residual_are_not_fabricated_items():
    one=receipt();one.items.pop();two=deepcopy(one)
    out=evaluate(one,two)
    assert out['risk']=='medium' and out['unallocated_amount']==400
    assert out['confirmed_allocations']==[dict(item_index=1,amount=600,category=['生活','食品'])]
    assert len(one.items)==len(two.items)==1
    assert 'items' not in out and not out['posting_authority']

def test_missing_quantity_does_not_become_one_or_require_total_hold():
    other=receipt();other.items[0].quantity=3
    out=evaluate(reading=other)
    assert out['risk']=='medium' and out['unallocated_amount']==0
    assert [u['field'] for u in out['uncertainties']]==['quantity']

def test_category_disagreement_does_not_keep_confident_wrong_allocation():
    other=receipt();other.items[0].minor_category='雑貨'
    out=evaluate(reading=other)
    assert out['risk']=='medium' and out['unallocated_amount']==600
    assert [i['item_index'] for i in out['confirmed_allocations']]==[2]

def test_structure_mismatch_does_not_zip_shift_or_guess_correspondence():
    other=receipt();other.items.insert(0,deepcopy(other.items[0]))
    out=evaluate(reading=other)
    assert out['risk']=='medium' and out['confirmed_allocations']==[]
    assert out['unallocated_amount']==1000

def test_missing_discount_is_not_replaced_by_negative_balancing_product():
    one=receipt();one.total=900
    out=evaluate(one,deepcopy(one))
    assert out['risk']=='high' and out['unallocated_amount'] is None
    assert 'confirmed_allocation_exceeds_total' in out['transaction_blockers']

def test_name_difference_is_not_arbitrarily_declared_semantically_equivalent():
    other=receipt();other.items[0].name='別の商品500ml'
    out=evaluate(reading=other)
    assert out['risk']=='medium' and out['unallocated_amount']==600
    assert name_key('ABC 500ml')!=name_key('ABC 500mg')
    assert name_key('①')!=name_key('1')


@pytest.mark.parametrize('separator',[' ','   ','\t','\n  '])
def test_numeric_components_are_not_joined_by_presentation_normalization(separator):
    assert name_key('商品１２'+separator+'３g')!=name_key('商品123g')
    assert name_key('商品１２'+separator+'３g')==name_key('商品12 3g')

def test_independent_total_without_line_evidence_is_not_final():
    out=assess(receipt(),[],CATEGORIES,SAFE)
    assert out['risk']=='medium' and out['unallocated_amount']==1000

def test_context_never_treats_integer_one_as_verified_true():
    with pytest.raises(ValueError,match='context_invalid'):
        evaluate(context=replace(SAFE,duplicate_clear=1))
