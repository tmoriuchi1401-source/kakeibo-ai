"""Old gross-total blanking gets new evidence, never an arithmetic approval."""
from copy import deepcopy
import pytest
from app import pdf_saved_analysis_revision as revision
from app.page_receipt_model import PageUnit,PageReceiptExtraction
from app.pdf_intake_registry import RegistryStore
from app.page_receipt_ai import response_wire_schema
from test_pdf_intake_authority import page
from test_pdf_intake_registry import Memory
from test_pdf_intake_runner import CATEGORIES
from test_pdf_saved_analysis_result import reading,report


def tax_reading(*,with_tax=False):
    value=reading(None).model_dump();located=value['receipts'][0]
    located['receipt']['items']=located['receipt']['items'][:1]
    located['receipt']['total']=275
    located['item_boxes']=located['item_boxes'][:1]
    if with_tax:
        tax=dict(located['receipt']['items'][0],name='外税10%',amount=25)
        located['receipt']['items'].append(tax)
        located['item_boxes'].append(dict(left=.01,top=.6,right=.99,bottom=.7))
    return PageReceiptExtraction.model_validate(value)


def fixture():
    p=PageUnit.model_validate(page(classification='normal'))
    old=report(p,tax_reading(),tax_reading())
    records={r['legacy']['identity']['receipt_unit_id']:dict(status='needs_human_completion',
        candidate=dict(record=r,manifest=old['manifest']),intent=None,posting_authority=None,readback=None)
        for r in old['item_records']}
    return dict(page=p.model_dump(),status='units_observed',authority={},units=records,
        analysis=dict(manifest=old['manifest'],payload_hash='b'*64)),p


def test_actual_old_producer_reproduces_blank_gross_total_without_structure_error():
    record,_=fixture();before=deepcopy(record)
    unit=next(iter(record['units'].values()));legacy=unit['candidate']['record']['legacy']
    assert legacy['hard_issues']==[]and legacy['prefill']['amount']==''
    assert legacy['blank_reasons']['amount']==['field_validation_failed']
    assert sum(i['amount']for i in legacy['parsed']['items'])==250 and legacy['parsed']['total']==275
    assert revision.needs_revalidation(record)and revision.due(record,0)
    assert record==before


def test_fresh_pair_compacts_into_existing_registry_and_keeps_old_units_and_missing_amount_unchanged():
    record,p=fixture();store=RegistryStore(Memory(),'anchor');key=store.register(record['page'])
    state=store.load();state['pages'][key]=deepcopy(record);state['generation']+=1;store.save(state)
    before=deepcopy(record);checkpoint=revision.Checkpoint(store,key,record)
    binding=dict(page=p.model_dump(),payload_sha256='c'*64,model='synthetic-model',prompt_digest='a'*64,
        schema=response_wire_schema(),parser='wire-quantity-null-v1')
    assert checkpoint.bind(binding)==[]
    for index in (0,1):checkpoint.reserve(index);checkpoint.received(index,tax_reading(with_tax=True))
    checkpoint.complete(report(p,tax_reading(with_tax=True),tax_reading(with_tax=True)))
    current=store.load()['pages'][key]
    assert current['units']==before['units']and current['analysis']==before['analysis']
    assert current[revision.KEY]['calls']==2 and not revision.due(current,9999999999)
    answer=revision.evaluate_unit(current,next(iter(current['units'])),CATEGORIES)
    assert answer['status']=='ready_to_confirm'and answer['parsed']['total']==275
    assert sum(i['amount']for i in answer['parsed']['items'])==275
    assert answer['posting_authority']is False


@pytest.mark.parametrize('fault',['current_policy','initial_unknown','sensitive','privacy_incomplete',
    'legacy_projected','financial_intent','explicit_amount_disagreement','already_balanced','other_hard_error'])
def test_new_total_selection_keeps_existing_source_input_and_uncertainty_fences(fault):
    record,_=fixture();unit=next(iter(record['units'].values()));legacy=unit['candidate']['record']['legacy']
    if fault=='current_policy':record['analysis']['parser_policy']=revision.INITIAL_POLICY
    elif fault=='initial_unknown':record['status']='analysis_started'
    elif fault=='sensitive':record['page']['clearly_sensitive']=True
    elif fault=='privacy_incomplete':record['page']['observation_complete']=False
    elif fault=='legacy_projected':unit['candidate']['ui_projected']=True
    elif fault=='financial_intent':unit['intent']=dict(status='started')
    elif fault=='explicit_amount_disagreement':legacy['blank_reasons']['amount']=['reread_disagreement']
    elif fault=='already_balanced':legacy['parsed']['items'][0]['amount']=275
    else:legacy['hard_issues']=['reread_transaction_kind_changed']
    before=deepcopy(record)
    assert not revision.needs_revalidation(record)and record==before
