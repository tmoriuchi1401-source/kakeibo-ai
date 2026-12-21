"""New ordinary receipts and retained evidence through the real validator."""
from copy import deepcopy
import pytest
from app.page_receipt_model import digest
from app.receipt_item_confirmation import annotated
from app.receipt_item_review import fields,evaluate,prepare
from app.receipt_plan.items import evaluate as plan_evaluate
from app.receipt_plan.models import ReceiptResult
from app.receipt_item_corroboration import corroborated_saved_shape
from test_pdf_intake_runner import rig


@pytest.mark.parametrize('left,right',[('①','1'),('㍑','リットル'),('A B','AB'),('*商品','商品')])
def test_product_symbols_and_meaningful_characters_are_not_folded(left,right):
    from app.receipt_item_corroboration import shape
    assert shape(left,1,100)!=shape(right,1,100)


def retained():
    runner,key,uid,db=rig(item_count=2)
    legacy=deepcopy(runner.store.load()['pages'][key]['units'][uid]['candidate']['record']['legacy'])
    legacy['parsed']['items'][0]['name']='ＡＢＣ １２'
    legacy['hard_issues']=['reread_item_structure_changed']
    legacy.pop('candidate_digest');legacy['candidate_digest']=digest(legacy)
    first=ReceiptResult.model_validate(legacy['parsed'])
    second=first.model_copy(deep=True);second.items[0].name='ABC 12'
    record=annotated(prepare(legacy,db.categories()),[first,second],db.categories())
    # Preserve the cached exact-string mismatch from historical records.
    record['review_evidence']['full_structure_confirmation_required']=True
    record['review_evidence']['items'][0]['shape_agrees']=False
    record.pop('digest');record['digest']=digest(record)
    return runner,key,uid,db,record


def test_retained_formatting_disagreement_revalidates_without_rewriting_identity_or_evidence():
    runner,key,uid,db,record=retained();before=deepcopy(record)
    result=evaluate(record,fields(record),db.categories())
    assert result['status']=='ready_to_confirm' and result['issues']==[]
    assert plan_evaluate(record,fields(record),db.categories())==result
    assert record==before and record['legacy']['hard_issues']==['reread_item_structure_changed']
    assert not db.writes


@pytest.mark.parametrize('change',['amount','quantity','unknown_quantity','sample_quantity_missing','invalid_quantity','invalid_amount','name','order','count','evidence','single_read','replay','settlement'])
def test_zero_difference_does_not_clear_actual_or_unproven_structure_changes(change):
    runner,key,uid,db,record=retained()
    samples=record['review_evidence']['items'][0]['readings']
    if change=='amount':samples[0]['amount']+=1
    elif change=='quantity':samples[0]['quantity']=2
    elif change=='unknown_quantity':samples[0]['quantity']=None
    elif change=='sample_quantity_missing':samples[0].pop('quantity')
    elif change=='invalid_quantity':samples[0]['quantity']=True
    elif change=='invalid_amount':samples[0]['amount']=str(samples[0]['amount'])
    elif change=='name':samples[0]['name']='Different product'
    elif change=='order':
        record['review_evidence']['items'][0]['readings'],record['review_evidence']['items'][1]['readings']=\
            record['review_evidence']['items'][1]['readings'],samples
    elif change=='count':record.pop('review_evidence')
    elif change=='evidence':
        record['review_evidence']['items'][0]['mapped']=True
        samples[0]['name']='Uncorroborated product'
    elif change=='single_read':
        # Historical records without evidence must not acquire an approval.
        record.pop('review_evidence')
    else:
        legacy=record['legacy'];legacy['hard_issues'].append(
            'replay_item_structure_changed' if change=='replay' else 'settlement_classification_required')
        legacy.pop('candidate_digest');legacy['candidate_digest']=digest(legacy)
        # Reminting records here is synthetic fixture setup only.
        first=ReceiptResult.model_validate(legacy['parsed'])
        record=annotated(prepare(legacy,db.categories()),[first,first],db.categories())
    record.pop('digest');record['digest']=digest(record)
    before=deepcopy(record);result=evaluate(record,fields(record),db.categories())
    assert result['status']!='ready_to_confirm'
    assert plan_evaluate(record,fields(record),db.categories())==result
    assert record==before and not db.writes


def test_edited_current_item_still_requires_bound_confirmation():
    runner,key,uid,db,record=retained();current=fields(record)
    current['items'][0]['amount']+=1;current['items'][1]['amount']-=1
    result=evaluate(record,current,db.categories())
    assert result['item_sum']==current['amount']
    assert 'human_structure_confirmation_required' in result['issues']
    assert not db.writes


def test_identical_samples_do_not_explain_or_clear_a_retained_structural_issue():
    runner,key,uid,db,record=retained()
    for item,proof in zip(record['legacy']['parsed']['items'],record['review_evidence']['items']):
        for sample in proof['readings']:sample['name']=item['name']
    record.pop('digest');record['digest']=digest(record)
    result=evaluate(record,fields(record),db.categories())
    assert result['status']=='needs_review' and 'reread_item_structure_changed' in result['issues']
    assert plan_evaluate(record,fields(record),db.categories())==result and not db.writes


def test_new_corroborated_width_variants_preserve_all_items_and_can_post_once():
    from app.general_receipt_completion import draft
    from app.page_receipt_model import PageUnit
    runner,key,uid,db,old=retained()
    page=runner.store.load()['pages'][key]
    unit=page['units'][uid];first=ReceiptResult.model_validate(old['legacy']['parsed'])
    second=first.model_copy(deep=True);second.items[0].name='ABC 12'
    new=draft(PageUnit.model_validate(page['page']),unit['candidate']['manifest'],uid,
        [first,second],categories=db.categories())
    assert new['hard_issues']==[]
    record=annotated(prepare(new,db.categories()),[first,second],db.categories())
    assert corroborated_saved_shape(record)
    state=runner.store.load();state['pages'][key]['units'][uid]['candidate']['record']=record
    state['generation']+=1;runner.store.save(state)
    preview=runner.post_normal(key,uid,apply=False)
    assert preview['status']=='ready_to_write' and preview['plan']['item_count']==2 and not db.writes
    assert runner.post_normal(key,uid,apply=True)['status']=='imported'
    saved=deepcopy(db.data)
    assert runner.post_normal(key,uid,apply=True)['replay'] and db.data==saved and len(db.writes)==3
