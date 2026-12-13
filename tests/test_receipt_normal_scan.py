"""Actual ordinary scanner with an installed owner, synthetic IO only."""
from copy import deepcopy
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app import receipt_confirmation_production as runtime
from app.drive_run_state import StateError
from app.receipt_confirmation import ReceiptConfirmation
from app.receipt_hosted import KEY
from test_receipt_confirmation import medical,confirm


def scanner(monkeypatch,tmp_path,files=()):
    review,store,db,verify,source=medical()
    confirm(db)
    # Old UI has a live posting choice, but has never been captured/registered
    # through the unified tab. An ordinary hosted scan must not consume it.
    store.value[KEY]=dict(schema=KEY,enabled=True,financial_write_enabled=False,
        records={},requests={},stopped=False)
    before=deepcopy((store.value,db.rows))
    settings=SimpleNamespace(receipt_drive_folder_id='synthetic-inbox',processed_drive_folder_id='processed')
    api=Mock();api.files().list().execute.return_value=dict(files=list(files))
    monkeypatch.setattr(runtime,'open_context',lambda *a:(settings,store,db,verify))
    monkeypatch.setattr('app.google_clients.read_only_drive_service',lambda:api)
    downloads=Mock(side_effect=lambda sid,*a:sid.encode())
    monkeypatch.setattr('app.google_clients.download_drive_file',downloads)
    for name in ('capture_inputs','prepare_general','resolve_general_without_writes','apply_confirmations','render','refresh_needed','route_owner_intake','resolve_intake_kind','finish_intake_scan','ui_rows'):
        monkeypatch.setattr(ReceiptConfirmation,name,Mock(side_effect=AssertionError('old UI/writer: '+name)))
    monkeypatch.setattr(runtime,'configure_ui',Mock(side_effect=AssertionError('old UI configuration')))
    monkeypatch.setattr(runtime,'sync_review_visibility',Mock(side_effect=AssertionError('old UI visibility')))
    monkeypatch.setattr('app.receipt_confirmation_archive.archive_confirmations',Mock(side_effect=AssertionError('legacy source move')))
    path=tmp_path/'existing-parent-plan.json'
    env=dict(RECEIPT_SCAN_PLAN=str(path),RECEIPT_HOSTED_REVIEW_BINDING='existing-owner-binding')
    api.reset_mock()
    return store,db,api,downloads,path,env,before


def test_old_confirmed_medical_choice_is_not_a_second_writer_or_ui(monkeypatch,tmp_path):
    store,db,api,downloads,path,env,before=scanner(monkeypatch,tmp_path)
    result=runtime.execute(env,True)
    assert result['written']==result['archived']==result['review_rows']==0
    assert (store.value,db.rows)==before
    assert not downloads.called
    assert json.loads(path.read_text())==dict(sources=[],multipage_sources=[],hosted_receipts=True)


def test_ordinary_normal_scan_still_prepares_real_parent_child_plan(monkeypatch,tmp_path):
    file=dict(id='synthetic-new-normal',version='1',mimeType='image/png')
    store,db,api,downloads,path,env,before=scanner(monkeypatch,tmp_path,[file])
    monkeypatch.setattr(runtime,'evaluate_receipt_privacy',lambda *a,**kw:SimpleNamespace(classification='normal',gemini_allowed=True))
    result=runtime.execute(env,True)
    plan=json.loads(path.read_text())
    assert result['found']==1 and result['written']==0 and downloads.call_count==1
    assert plan['hosted_receipts'] and len(plan['sources'])==1 and plan['multipage_sources']==[]
    assert plan['sources'][0]['source_id']==file['id']
    assert db.rows==before[1] and store.value==before[0]


@pytest.mark.parametrize('kind',['medical','intake'])
def test_changed_native_hold_and_closed_purchase_are_not_downloaded_or_reclassified(monkeypatch,tmp_path,kind):
    new=dict(id='synthetic-new-normal',version='1',mimeType='image/png')
    closed=dict(id='synthetic-closed-purchase',version='5',mimeType='application/pdf')
    store,db,api,downloads,path,env,_=scanner(monkeypatch,tmp_path)
    held=next(v['source'] for v in store.value['confirmation_items'].values() if v['kind']=='medical')
    if kind=='intake':
        from app.receipt_confirmation import review_id
        item=store.value['confirmation_items'].pop(review_id('medical',held))
        item.update(kind='intake',inputs=['']*7+['一般の買物'])
        store.value['confirmation_items'][review_id('intake',held)]=item
    changed=dict(id=held['source_id'],version=str(int(held['version'])+1),mimeType=held['mime_type'])
    api.files().list().execute.return_value=dict(files=[changed,closed,new])
    env['RECEIPT_INTAKE_EXCLUDED_SOURCE_IDS']=json.dumps([closed['id']])
    gate=Mock(return_value=SimpleNamespace(classification='normal',gemini_allowed=True))
    monkeypatch.setattr(runtime,'evaluate_receipt_privacy',gate)
    before=deepcopy((store.value,db.rows))
    result=runtime.execute(env,True)
    assert result['found']==1 and downloads.call_count==gate.call_count==1
    assert downloads.call_args.args[0]==new['id']
    assert [s['source_id'] for s in json.loads(path.read_text())['sources']]==[new['id']]
    assert (store.value,db.rows)==before


@pytest.mark.parametrize('failure',['stop','unknown'])
def test_source_suppression_cannot_hide_a_global_stop_or_unknown(monkeypatch,tmp_path,failure):
    file=dict(id='synthetic-closed-purchase',version='5',mimeType='application/pdf')
    store,db,api,downloads,path,env,_=scanner(monkeypatch,tmp_path,[file])
    env['RECEIPT_INTAKE_EXCLUDED_SOURCE_IDS']=json.dumps([file['id']])
    if failure=='stop':store.value[KEY]['stopped']=True
    else:store.value[KEY]['requests']['ecf72e94-ecb8-46a6-b4b6-aaeec7af69c9']=dict(state='started',source_id=file['id'],snapshot_digest='0'*64)
    before=deepcopy(store.value)
    with pytest.raises(StateError):runtime.execute(env,True)
    api.files.assert_not_called()
    downloads.assert_not_called()
    assert store.value==before and not path.exists()


def test_invalid_suppression_stops_before_google_context(monkeypatch,tmp_path):
    store,db,api,downloads,path,env,_=scanner(monkeypatch,tmp_path)
    env['RECEIPT_INTAKE_EXCLUDED_SOURCE_IDS']='invalid private text'
    opened=Mock(side_effect=AssertionError('Invalid configuration must stop before context'))
    monkeypatch.setattr(runtime,'open_context',opened)
    with pytest.raises(ValueError,match='^receipt_intake_exclusions_invalid$'):runtime.execute(env,True)
    opened.assert_not_called();downloads.assert_not_called()


def test_plain_preview_does_not_download_an_explicitly_closed_purchase(monkeypatch):
    from app import production_source as source
    closed=dict(id='synthetic-closed-purchase',mimeType='application/pdf')
    new=dict(id='synthetic-new-normal',mimeType='image/png')
    api=Mock();api.files().list().execute.return_value=dict(files=[closed,new])
    db=Mock();db.import_ids.return_value=set()
    monkeypatch.setattr(source,'SheetsDB',lambda *a,**kw:db)
    monkeypatch.setattr(source,'read_only_sheets_service',lambda:None)
    monkeypatch.setattr(source,'read_only_drive_service',lambda:api)
    downloads=Mock(return_value=b'synthetic new normal')
    monkeypatch.setattr(source,'download_drive_file',downloads)
    monkeypatch.setattr(source,'evaluate_receipt_privacy',lambda *a:SimpleNamespace(classification='normal',gemini_allowed=True))
    monkeypatch.setenv('RECEIPT_INTAKE_EXCLUDED_SOURCE_IDS',json.dumps([closed['id']]))
    settings=SimpleNamespace(spreadsheet_id='synthetic-ledger',receipt_drive_folder_id='synthetic-inbox',validate=lambda **kw:None)
    answer=source.receipts(settings,apply=False)
    assert answer['found']==answer['new_eligible']==1 and answer['written']==0
    downloads.assert_called_once_with(new['id'],service=api)


@pytest.mark.parametrize('classification,kind',[('medical','medical'),('unknown','intake')])
def test_new_sensitive_or_unknown_source_keeps_native_manual_question_only(monkeypatch,tmp_path,classification,kind):
    file=dict(id='synthetic-new-question',version='1',mimeType='image/png')
    store,db,api,downloads,path,env,before=scanner(monkeypatch,tmp_path,[file])
    gate=SimpleNamespace(classification=classification,gemini_allowed=False)
    monkeypatch.setattr(runtime,'evaluate_receipt_privacy',lambda *a,**kw:gate)
    result=runtime.execute(env,True)
    plan=json.loads(path.read_text())
    new=[v for k,v in store.value['confirmation_items'].items() if k not in before[0]['confirmation_items']]
    assert len(new)==1 and new[0]['kind']==kind and new[0]['status']=='waiting' and new[0]['inputs']==['']*8
    assert plan['sources']==[] and plan['multipage_sources']==[] and plan['hosted_receipts']
    assert len(plan['native_questions'])==1
    question=plan['native_questions'][0]
    from app.page_receipt_model import digest
    from app.receipt_confirmation import review_id
    assert question==dict(kind=kind,source=new[0]['source'],folder_id='synthetic-inbox',
        native_ref=dict(namespace='receipt_confirmation',key=review_id(kind,new[0]['source']),snapshot_digest=digest(new[0])))
    assert db.rows==before[1] and result['written']==0
    assert all(store.value['confirmation_items'][k]==v for k,v in before[0]['confirmation_items'].items())


@pytest.mark.parametrize('failure',['binding','plan','stop','unknown','financial'])
def test_missing_boundary_or_unknown_never_reaches_legacy_or_drive(monkeypatch,tmp_path,failure):
    store,db,api,downloads,path,env,before=scanner(monkeypatch,tmp_path)
    if failure=='binding':env.pop('RECEIPT_HOSTED_REVIEW_BINDING')
    elif failure=='plan':env.pop('RECEIPT_SCAN_PLAN')
    elif failure=='stop':store.value[KEY]['stopped']=True
    elif failure=='financial':store.value[KEY]['financial_write_enabled']=True
    else:
        store.value[KEY]['requests']['ecf72e94-ecb8-46a6-b4b6-aaeec7af69c9']=dict(state='started',source_id='missing',snapshot_digest='0'*64)
    with pytest.raises(StateError):runtime.execute(env,True)
    api.files.assert_not_called()
    downloads.assert_not_called()
    assert not path.exists() and db.rows==before[1]


@pytest.mark.parametrize('fault',['none','version','hash','input','waiting'])
def test_normal_scanner_reuses_only_exact_closed_kind_metadata(monkeypatch,tmp_path,fault):
    from hashlib import sha256
    from app.receipt_confirmation import review_id,INTAKE_CLOSED_NO_EFFECT_REASON
    sid='synthetic-closed-kind-source';raw=sid.encode();source=dict(source_id=sid,version='1',mime_type='image/png',sha256=sha256(raw).hexdigest())
    file=dict(id=sid,version=source['version'],mimeType=source['mime_type'],sha256Checksum=source['sha256'])
    store,db,api,downloads,path,env,_=scanner(monkeypatch,tmp_path,[file])
    key=review_id('intake',source)
    item=dict(kind='intake',source=deepcopy(source),folder_id='synthetic-inbox',status='closed_machine',reason=INTAKE_CLOSED_NO_EFFECT_REASON,gate=dict(classification='sensitive_unknown',reason='insufficient_evidence',extraction='unknown'),inputs=['']*8)
    store.value['confirmation_items'][key]=item
    if fault=='version':file['version']='2'
    elif fault=='hash':file['sha256Checksum']='f'*64
    elif fault=='input':item['inputs'][0]='Retained actual input'
    elif fault=='waiting':item['status']='waiting'
    before=deepcopy((store.value,db.rows))
    monkeypatch.setattr(runtime,'evaluate_receipt_privacy',lambda *_a,**_k:SimpleNamespace(classification='normal',gemini_allowed=True))
    api.files().list().execute.return_value=dict(files=[file])
    result=runtime.execute(env,True);plan=json.loads(path.read_text())
    assert (store.value,db.rows)==before and result['written']==0
    assert downloads.call_count==int(fault=='none')
    assert [s['source_id']for s in plan['sources']]==([sid]if fault=='none'else[])
