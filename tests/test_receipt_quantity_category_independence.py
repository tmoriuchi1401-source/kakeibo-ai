"""A quantity question must not erase a separately corroborated category."""
from copy import deepcopy
import pytest
from app.page_receipt_model import digest
from app.receipt_plan.models import ReceiptResult
from app.receipt_item_review import prepare,fields,evaluate
from app.receipt_plan.items import evaluate as plan_evaluate
from app.receipt_item_confirmation import annotated
from test_pdf_intake_runner import rig


def candidate(change):
    runner,key,uid,db=rig(item_count=2)
    legacy=deepcopy(runner.store.load()['pages'][key]['units'][uid]['candidate']['record']['legacy'])
    legacy['hard_issues']=['reread_item_structure_changed']
    legacy.pop('candidate_digest');legacy['candidate_digest']=digest(legacy)
    first=ReceiptResult.model_validate(legacy['parsed']);second=deepcopy(first)
    change(second.items[0])
    record=prepare(legacy,db.categories());before=deepcopy(record)
    out=annotated(record,[first,second],db.categories())
    assert record==before and not db.writes
    return record,out,db


@pytest.mark.parametrize('quantity',[None,2,0.5])
def test_quantity_disagreement_keeps_only_corroborated_category_and_no_authority(quantity):
    before,out,db=candidate(lambda item:setattr(item,'quantity',quantity))
    assert not before['items'][0]['category']
    assert out['items'][0]['category']
    proof=out['review_evidence']['items'][0]
    assert proof['category_agrees'] and not proof['shape_agrees']
    assert proof['readings'][1]['quantity']==quantity
    assert out['legacy']['hard_issues']==['reread_item_structure_changed']
    assert out['review_evidence']['full_structure_confirmation_required']
    assert [i['item_id']for i in out['items']]==[i['item_id']for i in before['items']]
    validation=evaluate(out,fields(out),db.categories())
    assert validation==plan_evaluate(out,fields(out),db.categories())
    assert 'human_structure_confirmation_required' in validation['issues']
    assert not validation['posting_authority'] and not validation['accounting_allowed']
    assert not db.writes


@pytest.mark.parametrize('change',[
 lambda i:setattr(i,'amount',i.amount+1),
 lambda i:setattr(i,'name','異なる商品'),
 lambda i:setattr(i,'confidence',0.1),
 lambda i:setattr(i,'minor_category','存在しないカテゴリ'),
])
def test_unstable_or_untrusted_category_stays_blank_without_erasing_other_product(change):
    before,out,db=candidate(change)
    assert out['items'][0]['category']==''
    assert out['items'][1]['category']
    assert [i['item_id']for i in out['items']]==[i['item_id']for i in before['items']]
    assert not db.writes
