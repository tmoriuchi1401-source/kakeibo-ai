"""Retained positive category evidence is reusable, but cannot overwrite input."""
from copy import deepcopy
import pytest
from app.page_receipt_model import digest
from app.receipt_plan.models import ReceiptResult
from app.receipt_item_confirmation import annotated
from app.receipt_household_risk import retained_category_proposals
from test_pdf_intake_runner import rig


def retained():
    runner,key,uid,db=rig(item_count=2)
    record=deepcopy(runner.store.load()['pages'][key]['units'][uid]['candidate']['record'])
    reading=ReceiptResult.model_validate(record['legacy']['parsed'])
    record=annotated(record,[reading,deepcopy(reading)],db.categories())
    assert record['review_evidence']['items'][0]['category_agrees']
    record['items'][0]['category']='';record['review_evidence']['items'][0]['category']=''
    record.pop('digest');record['digest']=digest(record)
    return record,db


def resign(record):
    record.pop('digest');record['digest']=digest(record)


def test_positive_retained_samples_propose_only_blank_without_new_ids_or_effects():
    record,db=retained();before=deepcopy(record)
    out=retained_category_proposals(record,db.categories())
    assert len(out)==1 and out[0]['item_id']==record['items'][0]['item_id']
    assert out[0]['candidate_digest']==record['digest']
    assert tuple(out[0]['category'].split('｜')) in db.categories()
    assert record==before and not db.writes


@pytest.mark.parametrize('change',[
 lambda r:r['review_evidence']['items'][0].update(category_agrees=False),
 lambda r:r['review_evidence']['items'][0]['readings'][0].pop('category'),
 lambda r:r['review_evidence']['items'][0]['readings'][0].update(amount=99999),
 lambda r:r['review_evidence']['items'][0]['readings'][0].update(name='別の商品'),
 lambda r:r['review_evidence']['items'][0]['readings'][0].update(category='不正｜カテゴリ'),
])
def test_unverified_conflicting_or_missing_evidence_is_not_reconstructed(change):
    record,db=retained();change(record);resign(record)
    assert retained_category_proposals(record,db.categories())==[]
    assert not db.writes


def test_nonblank_choices_are_never_a_repair_target():
    record,db=retained();chosen='｜'.join(db.categories()[0])
    record['items'][0]['category']=chosen;record['review_evidence']['items'][0]['category']=chosen
    resign(record)
    assert retained_category_proposals(record,db.categories())==[]
    assert not db.writes
