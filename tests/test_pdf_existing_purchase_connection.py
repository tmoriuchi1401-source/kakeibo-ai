"""Actual native Unit and existing purchase writer; synthetic original/ledger."""
from copy import deepcopy
from unittest.mock import Mock
import pytest
from app.drive_run_state import StateError
from app.pdf_intake_runner import ledger_source_id
from app.receipt_normal_pdf_posting import link_existing_unit,AUTOMATIC_LINK
from test_receipt_purchase_link import ready
from test_pdf_intake_runner import rig,CATEGORIES
from test_pdf_intake_authority import RAW
from hashlib import sha256
from types import SimpleNamespace
from app.receipt_hosted_review import OwnerReviewPort
from app.receipt_normal_scope import completed

def fixture(monkeypatch,*,payment='au PAY'):
    runtime,ai,port,db,_,_,expense,imported_payment=ready(monkeypatch)
    binding=completed(runtime.owner.store.value)['config']['after_binding']
    def post(url,*,json,timeout,allow_redirects):
        assert url=='https://script.googleapis.com/v1/scripts/'+binding['deployment_id']+':run'
        assert json['function']=='receiptHostedBackend'and allow_redirects is False
        answer=port.call(dict(action='hosted',command=json['parameters'][0]))
        return SimpleNamespace(status_code=200,json=lambda:dict(done=True,response={
            '@type':'type.googleapis.com/google.apps.script.v1.ExecutionResponse','result':answer}))
    runtime.review=OwnerReviewPort(SimpleNamespace(post=post,get=port.session.get),binding['script_id'],binding['deployment_id'])
    db.sid=runtime.owner.store.spreadsheet_id
    runner,key,uid,_=rig(payment=payment);runner.db=db
    db.cats=list(dict.fromkeys([*db.categories(),*CATEGORIES]))
    db.categories=lambda:deepcopy(db.cats)
    for title,rid in [('支出明細',expense[0]),('取込データ',imported_payment[0])]:
        row=next(r for r in db.rows[title]if r and r[0]==rid)
        if title=='支出明細':row[1:3]=['2026-10-07','synthetic店'];row[4]=730
        else:row[4:7]=['2026-10-07','synthetic店',730]
    runtime.verify_source=Mock(return_value=True)
    original=dict(source_id='newPDFSourceFile01',version='1',sha256=sha256(RAW).hexdigest(),mime_type='application/pdf',classification='unknown')
    return runtime,runner,key,uid,db,ai,original

@pytest.mark.parametrize('payment',['au PAY','Smart Code'])
@pytest.mark.parametrize('limit',[1,None])
def test_native_unit_links_existing_purchase_with_two_rows_and_physical_page_uri(monkeypatch,payment,limit):
    runtime,runner,key,uid,db,ai,original=fixture(monkeypatch,payment=payment);root=deepcopy(runtime.owner.store.value);before=deepcopy(db.rows)
    runner.unit_limit=limit
    candidate=deepcopy(runner.store.load()['pages'][key]['units'][uid]['candidate'])
    result=link_existing_unit(runtime,runner,key,uid,original)
    assert result['linked_existing']is True and result['spending_delta']==0 and result['items']==2 and result['total']==730
    assert db.calls==2 and db.rows['支出明細']==before['支出明細']and ai.analyze_receipt.call_count==0
    assert len(db.rows['レシート'])==len(before['レシート'])+1 and len(db.rows['取込データ'])==len(before['取込データ'])+1
    assert db.rows['レシート'][-1][0]=='R-'+ledger_source_id(uid) and db.rows['レシート'][-1][5]=='https://drive.google.com/file/d/newPDFSourceFile01/view#page=2'
    saved=runner.store.load()['pages'][key]['units'][uid]
    assert saved['status']=='reconciled_existing'and saved['candidate']==candidate and saved['posting_authority']is None
    assert saved['intent']['schema']==AUTOMATIC_LINK and saved['intent']['status']=='complete'and saved['readback']['exact_readback']is True
    assert runtime.owner.store.value==root
    with pytest.raises(StateError):link_existing_unit(runtime,runner,key,uid,original)
    with pytest.raises(StateError,match='reconciliation_required'):runner.post_normal(key,uid,apply=True)
    assert db.calls==2

@pytest.mark.parametrize('change',['Root_OFF','projected','intent','source','page','candidate','payment','partial'])
def test_changed_authority_or_native_identity_never_gains_a_second_write(monkeypatch,change):
    runtime,runner,key,uid,db,ai,original=fixture(monkeypatch);state=runner.store.load();unit=state['pages'][key]['units'][uid]
    if change=='Root_OFF':
        value=deepcopy(runtime.owner.store.value);value['receipt_hosted_v1']['financial_write_enabled']=False;runtime.owner.store.save(value)
    if change=='projected':unit['candidate']['ui_projected']=True
    if change=='intent':unit['intent']=dict(status='claimed')
    if change=='source':original['sha256']='f'*64
    if change=='page':unit['candidate']['manifest']['page_key']='f'*64
    if change=='candidate':unit['candidate']['record']['legacy']['identity']['receipt_unit_id']='page-receipt-v1:'+'f'*64
    if change=='payment':next(r for r in db.rows['取込データ']if r and r[0]=='aupay:synthetic-purchase')[8]='needs_review'
    if change=='partial':db.fault=('after',1)
    if change in {'projected','intent','page','candidate'}:state['generation']+=1;runner.store.save(state)
    before=deepcopy(db.rows)
    with pytest.raises(StateError):link_existing_unit(runtime,runner,key,uid,original)
    assert ai.analyze_receipt.call_count==0 and db.rows['支出明細']==before['支出明細']
    if change!='partial':assert db.calls==0 and db.rows==before
    else:
        assert db.calls==1 and runner.store.load()['pages'][key]['units'][uid]['intent']['status']=='claimed'
        with pytest.raises(StateError):link_existing_unit(runtime,runner,key,uid,original)
        assert db.calls==1


def test_unprinted_quantity_uses_existing_native_validation_without_new_expense(monkeypatch):
    from app.receipt_item_review import prepare,card
    from app.page_receipt_model import digest
    runtime,runner,key,uid,db,ai,original=fixture(monkeypatch)
    registry=runner.store.load();unit=registry['pages'][key]['units'][uid]
    legacy=deepcopy(unit['candidate']['record']['legacy'])
    for item in legacy['parsed']['items']:item['quantity']=None
    legacy.pop('candidate_digest');legacy['candidate_digest']=digest(legacy)
    record=prepare(legacy,db.categories());unit['candidate']['record']=record
    unit['candidate']['view']=card(record,categories=db.categories());registry['generation']+=1;runner.store.save(registry)
    before=deepcopy(db.rows['支出明細'])
    result=link_existing_unit(runtime,runner,key,uid,original)
    saved=runner.store.load()['pages'][key]['units'][uid]
    assert result['spending_delta']==0 and result['linked_existing'] and db.calls==2
    assert db.rows['支出明細']==before and all(i['quantity']is None for i in saved['intent']['plan']['parsed']['items'])
    assert saved['intent']['plan']['native_pdf_purchase']is True and ai.analyze_receipt.call_count==0
