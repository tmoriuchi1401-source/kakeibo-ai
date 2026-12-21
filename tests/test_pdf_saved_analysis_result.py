from copy import deepcopy
import pytest
from app import pdf_saved_analysis_result as result
from app.drive_run_state import StateError
from app.page_receipt_model import PageUnit,PageReceiptExtraction,build_receipt_units,ordered,digest
from app.general_receipt_completion import drafts_for_page
from app.receipt_item_review import prepare,card
from app.receipt_item_confirmation import annotated
from app.receipt_saved_item_evidence import evaluate as evaluate_saved
from test_pdf_intake_authority import page
from test_pdf_intake_runner import CATEGORIES


def reading(quantity,*,multiple=False,total_delta=0,extra_item=False):
    receipts=[]
    for n in range(2 if multiple else 1):
        left=n*.55;right=left+.45 if multiple else 1
        items=[dict(name='Milk',quantity=quantity,amount=250+total_delta,major_category='食費',minor_category='食料品',note='',confidence=.99),
            dict(name='Detergent',quantity=quantity,amount=480,major_category='日用品',minor_category='洗剤',note='',confidence=.99)]
        if extra_item:items.append(dict(items[0],name='Another printed product',amount=5))
        receipts.append(dict(bbox=dict(left=left,top=0,right=right,bottom=1),
            receipt=dict(date='2026-10-07',merchant='Synthetic shop '+str(n),total=730+total_delta+(5 if extra_item else 0),
                payment_method='',transaction_kind='purchase',note='',items=items),
            item_boxes=[dict(left=left+.01,top=.1+i*.15,right=right-.01,bottom=.2+i*.15)for i in range(len(items))]))
    return PageReceiptExtraction.model_validate(dict(receipts=receipts,separation_complete=True,mixed_page_kind_suspected=False,cross_page_continuation_suspected=False))


def report(p,one,two):
    built=build_receipt_units(p,one,two,CATEGORIES);assert built['status']=='receipts_observed'
    manifest={k:built[k]for k in ('page_key','segmentation_digest')}
    manifest.update(source=p.source.model_dump(),page_number=p.page_number,stable_page_identity=p.stable_page_identity,
        units=[{k:u[k]for k in ('receipt_unit_id','receipt_index','parent_page_identity','bbox','accounting_status')}for u in built['units']])
    drafts=drafts_for_page(p,manifest,one,two,categories=CATEGORIES)
    records=[annotated(prepare(d,CATEGORIES),[a.receipt,b.receipt],CATEGORIES)for d,a,b in zip(drafts,ordered(one),ordered(two))]
    return dict(status='would_need_review',source_content_hash=p.source.source_content_hash,stable_page_identity=p.stable_page_identity,
        page_number=p.page_number,payload_sha256='c'*64,privacy=dict(basis='automatic_normal',exact_classification='normal',payload_sha256='c'*64),
        manifest=manifest,item_records=records)


def fixture(*,multiple=False,total_delta=0,extra_item=False):
    p=PageUnit.model_validate(page(classification='normal'))
    old=report(p,reading(1,multiple=multiple),reading(None,multiple=multiple))
    records={r['legacy']['identity']['receipt_unit_id']:dict(status='needs_review',candidate=dict(record=r,manifest=old['manifest'],view=card(r,categories=CATEGORIES)),
        intent=None,posting_authority=None,readback=None)for r in old['item_records']}
    previous=dict(page=p.model_dump(),status='units_observed',authority={},units=records,analysis=dict(manifest=old['manifest'],payload_hash='b'*64))
    fresh=report(p,reading(None,multiple=multiple,total_delta=total_delta,extra_item=extra_item),reading(None,multiple=multiple,total_delta=total_delta,extra_item=extra_item))
    return previous,fresh


@pytest.mark.parametrize('multiple',[False,True])
def test_fresh_two_reading_result_is_reused_without_mutating_old_unit_ids_or_faking_confirmation(multiple):
    old,fresh=fixture(multiple=multiple);before=deepcopy(old)
    saved=result.build(old,fresh,binding_digest='a'*64,reading_pair_digest='b'*64)
    assert result.validate(saved)==saved
    for uid,unit in old['units'].items():
        assert evaluate_saved(unit['candidate']['record'],CATEGORIES)['status']=='needs_review'
        current=result.evaluate(saved,old,uid,CATEGORIES)
        assert current['status']=='ready_to_confirm'and all(i['quantity']is None for i in current['parsed']['items'])
        assert current['posting_authority']is False and current['accounting_allowed']is False
        assert current['analysis_origin']=='saved_page_revalidation_v1'
    assert old==before and saved['financial_write_count']==0 and saved['posting_authority']is False


@pytest.mark.parametrize('extra_item,total_delta',[(False,1),(True,0)])
def test_whole_page_singleton_uses_new_printed_amount_and_complete_items_without_erasing_old_candidates(extra_item,total_delta):
    old,fresh=fixture(total_delta=total_delta,extra_item=extra_item);before=deepcopy(old)
    saved=result.build(old,fresh,binding_digest='a'*64,reading_pair_digest='b'*64)
    current=result.evaluate(saved,old,next(iter(old['units'])),CATEGORIES)
    assert current['status']=='ready_to_confirm'and current['parsed']['total']==730+total_delta+(5 if extra_item else 0)
    assert len(current['parsed']['items'])==(3 if extra_item else 2)and old==before


@pytest.mark.parametrize('change',['source','page','privacy','payload','duplicate_record','missing_record','native_count','singleton_coverage','sensitive'])
def test_unbound_incomplete_or_sensitive_results_never_become_reusable_evidence(change):
    old,fresh=fixture();before=deepcopy(old)
    if change=='source':fresh['source_content_hash']='d'*64
    elif change=='page':fresh['page_number']+=1
    elif change=='privacy':fresh['privacy']['basis']='human_general_receipt'
    elif change=='payload':fresh['privacy']['payload_sha256']='d'*64
    elif change=='duplicate_record':fresh['item_records'].append(deepcopy(fresh['item_records'][0]))
    elif change=='missing_record':fresh['item_records'].clear()
    elif change=='native_count':old['units'].clear();before=deepcopy(old)
    elif change=='sensitive':old['page']['clearly_sensitive']=True;before=deepcopy(old)
    else:
        fresh['manifest']['units'][0]['bbox']['right']=.9
    with pytest.raises((StateError,ValueError)):result.build(old,fresh,binding_digest='a'*64,reading_pair_digest='b'*64)
    assert old==before


def test_modified_predecessor_or_swapped_multireceipt_mapping_is_denied_on_every_reuse():
    old,fresh=fixture(multiple=True);saved=result.build(old,fresh,binding_digest='a'*64,reading_pair_digest='b'*64)
    uid=next(iter(old['units']));changed=deepcopy(old);changed['units'][uid]['candidate']['record']['items'][0]['amount']+=1
    with pytest.raises(StateError):result.evaluate(saved,changed,uid,CATEGORIES)
    swapped=deepcopy(saved);a,b=swapped['mapping'];swapped['mapping'][a],swapped['mapping'][b]=swapped['mapping'][b],swapped['mapping'][a]
    swapped['digest']=digest({k:v for k,v in swapped.items()if k!='digest'})
    with pytest.raises(StateError):result.evaluate(swapped,old,uid,CATEGORIES)


@pytest.mark.parametrize('change',['quantity_disagrees','low_category_confidence','amount_gap'])
def test_new_readings_still_use_all_existing_item_confidence_quantity_and_amount_gates(change):
    old,_=fixture();p=PageUnit.model_validate(old['page']);one=reading(None);two=reading(None)
    if change=='quantity_disagrees':two.receipts[0].receipt.items[0].quantity=1
    elif change=='low_category_confidence':
        for reading_ in (one,two):reading_.receipts[0].receipt.items[0].confidence=.5
    else:
        for reading_ in (one,two):reading_.receipts[0].receipt.items[0].amount+=1
    fresh=report(p,one,two);saved=result.build(old,fresh,binding_digest='a'*64,reading_pair_digest='b'*64)
    evaluated=result.evaluate(saved,old,next(iter(old['units'])),CATEGORIES)
    assert evaluated['status']!='ready_to_confirm'and evaluated['posting_authority']is False
