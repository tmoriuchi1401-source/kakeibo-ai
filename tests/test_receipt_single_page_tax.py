"""Single-receipt geometry must not prevent exact local printed-tax checks."""
from copy import deepcopy
import pytest
from app.page_receipt_readonly import standalone_page_readings
from app.receipt_settlement import normalize_readings
from app.page_receipt_model import segmentation_issues
from app.receipt_item_confirmation import annotated
from app.receipt_item_review import evaluate,fields
from test_standalone_receipt_page import readings,candidate,CATEGORIES


def pair():
    values=readings()
    for r in values:
        r.receipts[0].receipt.total=1080
        r.receipts[0].receipt.items[0].amount=1000
    return values


def test_printed_external_tax_reaches_existing_normalizer_and_correlated_category_validator():
    values=pair();before=deepcopy(values)
    normalized=standalone_page_readings(values,CATEGORIES)
    assert normalized is not values and segmentation_issues(*normalized)==[] and values==before
    normalized=normalize_readings(normalized,{1:'小計 1000\n消費税 80\n総合計 1080\n合計 1080'},CATEGORIES)
    assert [i.amount for i in normalized[0].receipts[0].receipt.items]==[1000,80]
    _,record=candidate(normalized)
    record=annotated(record,[r.receipts[0].receipt for r in normalized],CATEGORIES)
    result=evaluate(record,fields(record),CATEGORIES)
    assert result['status']=='ready_to_confirm' and result['item_sum']==1080
    assert len(result['parsed']['items'])==2 and result['parsed']['items'][1]['major_category']=='食費'


def test_new_single_receipt_tax_candidate_uses_existing_dry_run_writer_and_idempotence():
    from test_pdf_intake_runner import rig
    from app.general_receipt_completion import draft
    from app.page_receipt_model import PageUnit
    from app.receipt_item_review import prepare,card
    runner,key,uid,db=rig(item_count=1)
    state=runner.store.load();page=state['pages'][key];unit=page['units'][uid]
    normalized=normalize_readings(standalone_page_readings(pair(),CATEGORIES),
        {1:'小計 1000\n消費税 80\n総合計 1080\n合計 1080'},CATEGORIES)
    samples=[r.receipts[0].receipt for r in normalized]
    legacy=draft(PageUnit.model_validate(page['page']),unit['candidate']['manifest'],uid,samples,categories=CATEGORIES)
    record=annotated(prepare(legacy,CATEGORIES),samples,CATEGORIES)
    unit['candidate'].update(record=record,view=card(record,categories=CATEGORIES))
    state['generation']+=1;runner.store.save(state)
    preview=runner.post_normal(key,uid)
    assert preview['status']=='ready_to_write' and preview['plan']['total']==1080
    assert preview['plan']['item_count']==2 and not db.writes
    assert runner.post_normal(key,uid,apply=True)['status']=='imported'
    saved=deepcopy(db.data)
    assert runner.post_normal(key,uid,apply=True)['replay'] and db.data==saved and len(db.writes)==3


def test_balanced_tax_does_not_allow_writer_when_product_readings_disagree():
    from test_pdf_intake_runner import rig
    from app.general_receipt_completion import draft
    from app.page_receipt_model import PageUnit
    from app.receipt_item_review import prepare,card
    runner,key,uid,db=rig(item_count=1)
    state=runner.store.load();page=state['pages'][key];unit=page['units'][uid]
    values=pair();values[1].receipts[0].receipt.items[0].name='Different product'
    normalized=normalize_readings(standalone_page_readings(values,CATEGORIES),
        {1:'小計 1000\n消費税 80\n総合計 1080\n合計 1080'},CATEGORIES)
    samples=[r.receipts[0].receipt for r in normalized]
    assert all(sum(i.amount for i in r.items)==1080 for r in samples)
    legacy=draft(PageUnit.model_validate(page['page']),unit['candidate']['manifest'],uid,samples,categories=CATEGORIES)
    record=annotated(prepare(legacy,CATEGORIES),samples,CATEGORIES)
    assert 'reread_item_structure_changed' in record['legacy']['hard_issues']
    unit['candidate'].update(record=record,view=card(record,categories=CATEGORIES))
    state['generation']+=1;runner.store.save(state)
    result=runner.post_normal(key,uid,apply=True)
    assert result['status']!='imported' and not db.writes


@pytest.mark.parametrize('text',['','差額80円','小計 1000\n消費税 81\n合計 1080','小計 1000\n内税 80\n合計 1080'])
def test_matching_geometry_never_supplies_missing_or_conflicting_tax_evidence(text):
    normalized=normalize_readings(standalone_page_readings(pair(),CATEGORIES),{1:text},CATEGORIES)
    _,record=candidate(normalized)
    record=annotated(record,[r.receipts[0].receipt for r in normalized],CATEGORIES)
    result=evaluate(record,fields(record),CATEGORIES)
    assert result['status']!='ready_to_confirm'
    assert len(record['items'])==1 and result['missing_required']


def test_correlated_tax_category_does_not_approve_mixed_category_allocation():
    values=pair()
    for r in values:
        receipt=r.receipts[0].receipt
        receipt.items[0].amount=500
        receipt.items.append(receipt.items[0].model_copy(update=dict(name='Detergent',amount=500,
            major_category='日用品',minor_category='洗剤')))
        receipt.items.append(receipt.items[0].model_copy(update=dict(name='外税',amount=80)))
    normalized=standalone_page_readings(values,CATEGORIES)
    _,record=candidate(normalized)
    record=annotated(record,[r.receipts[0].receipt for r in normalized],CATEGORIES)
    result=evaluate(record,fields(record),CATEGORIES)
    assert result['item_sum']==1080 and result['status']!='ready_to_confirm'
    assert 'tax_discount_allocation_review' in result['issues']
