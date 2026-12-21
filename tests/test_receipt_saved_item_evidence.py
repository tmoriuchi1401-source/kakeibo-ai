from copy import deepcopy
import pytest
from app.page_receipt_model import digest
from app.receipt_item_review import prepare,fields,evaluate
from app.receipt_item_confirmation import annotated
from app.receipt_plan.models import ReceiptResult
from app.receipt_saved_item_evidence import evaluation_record,evaluate as saved_evaluate
from test_pdf_intake_runner import rig

def old_record():
    runner,key,uid,db=rig(item_count=4)
    legacy=deepcopy(runner.store.load()['pages'][key]['units'][uid]['candidate']['record']['legacy'])
    legacy['parsed']['items'][-1].update(name='外税',quantity=None)
    legacy.pop('candidate_digest');legacy['candidate_digest']=digest(legacy)
    reading=ReceiptResult.model_validate(legacy['parsed'])
    record=annotated(prepare(legacy,db.categories()),[reading,reading.model_copy(deep=True)],db.categories())
    # Reconstruct only the historical producer's tax/discount blanking bug.
    record['items'][-1]['category']=record['review_evidence']['items'][-1]['category']=''
    record.pop('digest');record['digest']=digest(record)
    return record,db.categories()

def test_saved_positive_evidence_revalidates_without_mutating_the_original_record():
    record,categories=old_record();before=deepcopy(record)
    assert evaluate(record,fields(record),categories)['status']=='needs_human_completion'
    effective=evaluation_record(record,categories);result=saved_evaluate(record,categories)
    assert result['status']=='ready_to_confirm' and result['parsed']['total']==400
    assert all('category_source=gemini'in i['note']for i in result['parsed']['items'])
    assert effective['legacy']==record['legacy'] and [i['item_id']for i in effective['items']]==[i['item_id']for i in record['items']]
    assert record==before and all(effective[k]is False for k in ('accounting_allowed','archive_allowed','medical_handoff_allowed'))

@pytest.mark.parametrize('fault',['mapped','stable','one_read','category','name','amount','quantity','quantity_missing','bool_quantity','zero_quantity','infinite_quantity','bad_amount','extra_field','invalid_master','product'])
def test_zero_difference_cannot_replace_missing_or_conflicting_read_evidence(fault):
    record,categories=old_record();proof=record['review_evidence']['items'][-1];sample=proof['readings'][0]
    if fault=='mapped':proof['mapped']=False
    elif fault=='stable':proof['category_agrees']=False
    elif fault=='one_read':record.pop('review_evidence')
    elif fault=='category':sample['category']='日用品｜洗剤'
    elif fault=='name':sample['name']='別商品'
    elif fault=='amount':sample['amount']+=1
    elif fault=='quantity':sample['quantity']=2
    elif fault=='quantity_missing':sample.pop('quantity')
    elif fault=='bool_quantity':sample['quantity']=True
    elif fault=='zero_quantity':sample['quantity']=0
    elif fault=='infinite_quantity':sample['quantity']=float('inf')
    elif fault=='bad_amount':sample['amount']=str(sample['amount'])
    elif fault=='extra_field':sample['unverified']=True
    elif fault=='invalid_master':categories=[('日用品','洗剤')]
    else:record['items'][-1]['kind']='product'
    if fault=='infinite_quantity':
        # Persisted JSON forbids infinity before evidence reuse is considered.
        with pytest.raises(ValueError):digest(record)
        return
    record.pop('digest');record['digest']=digest(record);before=deepcopy(record)
    assert saved_evaluate(record,categories)['status']!='ready_to_confirm'
    assert record==before

def test_normal_unprojected_unit_posts_once_with_original_evidence_retained():
    runner,key,uid,db=rig(item_count=4);record,categories=old_record()
    value=runner.store.load();value['pages'][key]['units'][uid]['candidate']['record']=deepcopy(record)
    value['generation']+=1;runner.store.save(value)
    assert runner.post_normal(key,uid)['status']=='ready_to_write' and db.writes==[]
    answer=runner.post_normal(key,uid,apply=True)
    assert answer['status']=='imported' and answer['total']==400 and len(db.writes)==3
    assert runner.store.load()['pages'][key]['units'][uid]['candidate']['record']==record
    before=deepcopy(db.data);runner.post_normal(key,uid,apply=True)
    assert db.data==before and len(db.writes)==3

def test_mixed_category_tax_allocation_and_owner_override_stay_held():
    record,categories=old_record();raw=record['legacy'];raw['parsed']['items'][0].update(major_category='日用品',minor_category='洗剤')
    raw.pop('candidate_digest');raw['candidate_digest']=digest(raw)
    reading=ReceiptResult.model_validate(raw['parsed']);record=annotated(prepare(raw,categories),[reading,reading],categories)
    record['items'][-1]['category']=record['review_evidence']['items'][-1]['category']=''
    record.pop('digest');record['digest']=digest(record)
    assert 'tax_discount_allocation_review'in saved_evaluate(record,categories)['issues']
    effective=evaluation_record(record,categories);current=fields(effective);current['items'][-1]['amount']+=1
    result=evaluate(effective,current,categories)
    assert 'human_structure_confirmation_required'in result['issues']

def test_actual_automatic_owner_and_writer_complete_same_uuid_from_saved_evidence(monkeypatch):
    import test_shared_original_script_boundary as shared_fixture
    from test_receipt_normal_candidate import execution_rig
    from app.receipt_normal_candidate import complete
    original_setup=shared_fixture.setup_pdf
    def stage(*args,**kwargs):
        values=list(original_setup(*args,**kwargs));service=values[7];uid=values[8]['native_ref']['key']
        value=service.store.load();unit=next(r['units'][uid]for r in value['pages'].values()if uid in r['units'])
        record,categories=old_record();assert record['legacy']['identity']['receipt_unit_id']==uid
        from app.receipt_item_review import card
        unit['candidate'].update(record=record,view=card(record,categories=categories))
        unit['status']='needs_human_completion';value['generation']+=1;service.store.save(value)
        from app.receipt_purpose_owner import make_pdf_case
        values[8]=make_pdf_case(service,'pdf_accounting',uid)
        return tuple(values)
    monkeypatch.setattr(shared_fixture,'setup_pdf',stage)
    runtime,bridge,entry,service,db,accounting,ai,parent,runner=execution_rig(monkeypatch)
    old=deepcopy(next(u['candidate']['record']for r in service.store.load()['pages'].values()for u in r['units'].values()))
    before=deepcopy((runtime.owner.store.value,bridge.state,service.store.load(),db.data,parent.value))
    preview=complete(runtime,runner,entry['request_id'],apply=False)
    assert preview['status']=='ready_to_write' and preview['plan']['total']==400
    assert (runtime.owner.store.value,bridge.state,service.store.load(),db.data,parent.value)==before
    answer=complete(runtime,runner,entry['request_id'],apply=True)
    assert answer['state']=='記帳済み' and answer['financial_write_count']==6
    assert sum(r[4]for r in db.data['支出明細'])==400 and len(db.writes)==3
    stored=next(u['candidate']['record']for r in service.store.load()['pages'].values()for u in r['units'].values())
    assert stored==old and stored['items'][-1]['category']==''
    assert runtime.owner.store.value['receipt_hosted_v1']['requests'][entry['request_id']]['automatic']['phase']=='complete'
    assert ai.analyze_receipt.call_count==accounting.calls==0
