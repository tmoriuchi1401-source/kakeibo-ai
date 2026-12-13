"""Actual column Script/owner transport and native Root, no live IO or credentials."""
from copy import deepcopy
from hashlib import sha256
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app import receipt_intake_application as a,receipt_scan_questions as questions
from app.drive_run_state import StateError
from app.receipt_confirmation import ReceiptConfirmation,review_id
from app.receipt_hosted import ReceiptOwner
from app.receipt_hosted_review import OwnerReviewPort,RPC_TIMEOUT
from app.receipt_intake_review import IntakeReviews
from app.receipt_purpose_owner import NativePurposeServices
from app.receipt_reimport_production import ReimportStore,encoded,digest
from test_receipt_hosted import RAW,SID,restored
from test_receipt_hosted_connection import native
from test_receipt_column_layout import ColumnScriptReview
from test_receipt_confirmation import DB


def rig(monkeypatch,*,enabled=True,compressed=False,mime='image/png',classification='unknown'):
    monkeypatch.setattr('app.sheets.SheetsReadPacer',lambda **_:Mock())
    runtime,transport,ai,_,ledger,args,parent=native(monkeypatch,apply=False)
    ui=ColumnScriptReview();binding=dict(ui.status()['binding'],deployment_id='synthetic-deployment-b')
    root=deepcopy(runtime.owner.store.value)
    root['manifest'].update(owner_email=binding['owner_email'],folder_id=binding['folder_id'])
    if compressed:
        from app import receipt_storage as storage
        root[storage.MARKER]=dict(schema=storage.SCHEMA)
        transport.payload=encoded(storage.encode_root(root))
    else:transport.payload=encoded(root)
    store=ReimportStore(transport,digest(root['manifest']),root['manifest']['spreadsheet_id']);runtime.owner=ReceiptOwner(store)
    calls=[]
    class Session:
        def post(self,url,*,json,timeout,allow_redirects):
            assert url=='https://script.googleapis.com/v1/scripts/'+binding['deployment_id']+':run'
            assert timeout==RPC_TIMEOUT and allow_redirects is False and json['function']=='receiptHostedBackend'
            command=json['parameters'][0];calls.append(command['action'])
            result=ui.call(dict(action='hosted',command=command))
            return SimpleNamespace(status_code=200,json=lambda:dict(done=True,response={
                '@type':'type.googleapis.com/google.apps.script.v1.ExecutionResponse','result':result}))
    port=OwnerReviewPort(Session(),binding['script_id'],binding['deployment_id']);port.binding=binding
    db=DB();service=ReceiptConfirmation(store,db,Mock(side_effect=lambda source,folder:dict(version=source['version'])))
    source=dict(source_id=SID,version='1',sha256=sha256(RAW).hexdigest(),mime_type=mime)
    gate=SimpleNamespace(classification=classification,reason_code='insufficient_evidence',extraction_status='unknown')
    service.observe_intake_hold(source,binding['folder_id'],gate)
    key=review_id('intake',source)
    runtime.review=port;runtime.legacy_migration=False
    runtime.purpose_services=NativePurposeServices(intake=IntakeReviews(service),medical=service)
    runtime.source_owner_check=Mock(return_value=False);runtime.pdf_owner_check=Mock(return_value=True)
    config=dict(schema=a.SCHEMA,approval_reference='Synthetic metadata approval; never production') if enabled else None
    runtime.intake_application=config
    args.update(review=port,legacy_migration=False,purpose_services=runtime.purpose_services,source_owner_check=runtime.source_owner_check,
        pdf_owner_check=runtime.pdf_owner_check,intake_application=config)
    refs=questions.references({},service.items,binding['folder_id']);assert questions.stage(runtime,refs,binding['folder_id'])==1
    entry=json.loads(ui.state['cases'][-1][4])
    return runtime,transport,ai,ui,port,ledger,args,parent,service,key,entry,calls


@pytest.mark.parametrize('kind',['医療','対象外'])
def test_one_registration_applies_only_kind_and_medical_handoff_without_ai_finance_or_legacy_ui(monkeypatch,kind):
    runtime,transport,ai,ui,port,ledger,args,parent,service,key,entry,calls=rig(monkeypatch)
    before=deepcopy((service.items,service.db.rows,parent.value));rid=entry['request_id']
    ui.register_case(entry,dict(action='種類を確認',kind=kind))
    result=runtime.register(rid)
    assert result['state']=='検証済み・未記帳' and result['financial_write_count']==0
    assert json.loads(port.read(rid)['row'][8])==result
    state=runtime.owner.read();intent=state['requests'][rid]['application']
    assert intent['phase']=='complete' and state['requests'][rid]['result']==result
    assert service.items[key]['status']=='closed_user' and service.items[key]['inputs']==['']*7+[kind]
    if kind=='医療':
        medical=[(k,v) for k,v in service.items.items() if v['kind']=='medical']
        assert len(medical)==1 and medical[0][1]['inputs']==['']*8
        following=[r for r in state['requests'].values() if r['kind']=='medical']
        assert len(following)==1 and following[0]['native_ref']==intent['followup_ref'] and following[0]['state']=='draft'
        assert ui.state['column_grid'][0].count(following[0]['case_id'])==1
    else:assert len(service.items)==1 and intent['followup_ref'] is None
    saved=transport.read();old_calls=deepcopy(calls)
    assert a.stage_followups(runtime)==0 and transport.read()==saved
    with pytest.raises(StateError):restored(runtime,transport,args).register(rid)
    assert calls[len(old_calls):]==['read'] and transport.read()==saved
    assert (service.db.rows,parent.value)==before[1:] and ledger.calls==ai.analyze_receipt.call_count==0 and not service.db.writes


def test_configuration_absent_preserves_existing_validation_only_behavior(monkeypatch):
    runtime,_,ai,ui,_,ledger,_,_,service,_,entry,_=rig(monkeypatch,enabled=False)
    before=deepcopy(service.items);ui.register_case(entry,dict(action='種類を確認',kind='医療'))
    assert runtime.register(entry['request_id'])['financial_write_count']==0
    assert service.items==before and 'application' not in runtime.owner.read()['requests'][entry['request_id']]
    assert ledger.calls==ai.analyze_receipt.call_count==0


@pytest.mark.parametrize('kind,action',[('判断不可','種類を確認'),('医療','保留する')])
def test_unknown_or_hold_never_becomes_ai_or_kind_application(monkeypatch,kind,action):
    runtime,_,ai,ui,_,ledger,_,_,service,_,entry,_=rig(monkeypatch)
    before=deepcopy(service.items);ui.register_case(entry,dict(action=action,kind=kind))
    runtime.register(entry['request_id'])
    assert service.items==before and 'application' not in runtime.owner.read()['requests'][entry['request_id']]
    assert ledger.calls==ai.analyze_receipt.call_count==0


@pytest.mark.parametrize('fault',['before_native','delivered_exact','lost_native_readback','lost_finish','lost_handoff'])
def test_uncertain_native_result_or_handoff_is_not_replayed(monkeypatch,fault):
    runtime,transport,ai,ui,port,ledger,args,_,service,key,entry,calls=rig(monkeypatch)
    rid=entry['request_id'];ui.register_case(entry,dict(action='種類を確認',kind='医療'))
    before=deepcopy(service.items);original_write,original_read=transport.write,transport.read
    native_writes=[];pending=[]
    def write(payload):
        value=json.loads(payload);request=value['receipt_hosted_v1']['requests'].get(rid,{})
        phase=request.get('application',{}).get('phase')
        if phase=='applying':
            native_writes.append(payload)
            if fault=='before_native':raise TimeoutError('Synthetic before native delivery')
            original_write(payload)
            if fault=='lost_native_readback':pending.append(True)
            if fault=='delivered_exact':raise TimeoutError('Synthetic delivered with exact readback')
            return
        return original_write(payload)
    def read():
        if pending:pending.pop();raise TimeoutError('Synthetic lost native readback')
        return original_read()
    transport.write,transport.read=write,read
    if fault=='lost_finish':
        original=port.finish
        def lost(*parameters):original(*parameters);raise TimeoutError('Synthetic lost finish reply')
        port.finish=lost
    if fault=='lost_handoff':
        original=port.intake
        def lost(*parameters):original(*parameters);raise TimeoutError('Synthetic lost new medical intake reply')
        port.intake=lost
    if fault=='delivered_exact':assert runtime.register(rid)['financial_write_count']==0
    else:
        with pytest.raises((StateError,TimeoutError)):runtime.register(rid)
        with pytest.raises(StateError):restored(runtime,transport,args)
        with pytest.raises(StateError):a.stage_followups(runtime)
    assert len(native_writes)==1
    if fault=='before_native':assert runtime.owner.store.value['confirmation_items']==before
    else:
        actual=json.loads(original_read())['confirmation_items']
        assert actual[key]['status']=='closed_user' and len(actual)==2
    previous=deepcopy(calls);saved=original_read()
    with pytest.raises(StateError):runtime.register(rid)
    assert calls[len(previous):]==(['read'] if fault=='delivered_exact' else[])
    assert original_read()==saved and len(native_writes)==1
    assert ledger.calls==ai.analyze_receipt.call_count==0 and not service.db.writes


def test_restart_can_stage_proven_new_medical_without_replaying_kind_application(monkeypatch):
    runtime,transport,ai,ui,port,ledger,args,_,service,key,entry,calls=rig(monkeypatch)
    rid=entry['request_id'];ui.register_case(entry,dict(action='種類を確認',kind='医療'))
    original=a.stage_followups
    def stopped(_):raise TimeoutError('Synthetic process loss before medical handoff')
    monkeypatch.setattr(a,'stage_followups',stopped)
    with pytest.raises(TimeoutError):runtime.register(rid)
    saved=deepcopy(runtime.owner.store.value['confirmation_items']);claimed=calls.count('claim');finished=calls.count('finish')
    monkeypatch.setattr(a,'stage_followups',original)
    fresh=restored(runtime,transport,args)
    assert fresh.process_pending()==0 and fresh.last_staged_count==1
    assert fresh.owner.store.value['confirmation_items']==saved and calls.count('claim')==claimed and calls.count('finish')==finished
    assert fresh.process_pending()==0 and fresh.last_staged_count==0
    assert len(fresh.owner.read()['requests'])==2 and ledger.calls==ai.analyze_receipt.call_count==0


@pytest.mark.parametrize('change',['financial','legacy','parent','binding','version','source_owner','pdf_owner','existing_native','shared'])
def test_changed_scope_never_changes_native_kind(monkeypatch,change):
    runtime,_,ai,ui,port,ledger,_,_,service,_,entry,_=rig(monkeypatch)
    ui.register_case(entry,dict(action='種類を確認',kind='医療'))
    if change=='financial':runtime.native_apply=True
    elif change=='legacy':runtime.legacy_migration=True
    elif change=='parent':runtime.writer.authority.env['RECEIPT_PARENT_ATTEMPT']='revoked'
    elif change=='binding':port.binding=dict(port.binding,owner_email='wrong@synthetic.invalid')
    elif change=='version':service.verify_source=lambda *_:dict(version='999')
    elif change=='source_owner':runtime.source_owner_check.return_value=True
    elif change=='pdf_owner':runtime.pdf_owner_check.return_value=False
    elif change=='shared':monkeypatch.setattr(runtime.purpose_services,'_source_bindings',lambda _:object())
    else:
        value=deepcopy(runtime.owner.store.value);source=json.loads(entry['native_snapshot_json'])['source']
        value['confirmation_items']['synthetic-other-native']=dict(kind='medical',source=source,status='waiting',inputs=['']*8)
        runtime.owner.store.save(value)
    before=deepcopy(runtime.owner.store.value['confirmation_items'])
    try:runtime.register(entry['request_id'])
    except StateError:pass
    assert runtime.owner.store.value['confirmation_items']==before
    assert not any('application' in r for r in runtime.owner.store.value['receipt_hosted_v1']['requests'].values())
    assert ledger.calls==ai.analyze_receipt.call_count==0 and not service.db.writes


@pytest.mark.parametrize('change',['phase','after_native','source_version','registration','request_id','actor'])
def test_corrupt_application_archive_cannot_be_loaded_as_complete(monkeypatch,change):
    runtime,transport,_,ui,_,_,_,_,_,_,entry,_=rig(monkeypatch)
    ui.register_case(entry,dict(action='種類を確認',kind='対象外'));runtime.register(entry['request_id'])
    value=deepcopy(runtime.owner.store.value);record=value['receipt_hosted_v1']['requests'][entry['request_id']]['application']
    if change=='phase':record['phase']='verified'
    elif change=='after_native':record['after_items_json']='{}'
    elif change=='source_version':
        archived=json.loads(record['entry_json']);archived['source']['version']='999';record['entry_json']=a.text(archived)
    elif change=='registration':
        archived=json.loads(record['registration_json']);archived[6]='0'*64;record['registration_json']=a.text(archived)
    elif change=='request_id':record['request_id']='11111111-1111-4111-8111-111111111111'
    else:record['binding']['owner_email']='different@synthetic.invalid'
    transport.payload=encoded(value)
    with pytest.raises(StateError):ReceiptOwner(ReimportStore(transport,runtime.owner.store.expected_digest,runtime.owner.store.spreadsheet_id))


@pytest.mark.parametrize('value',[None,False,{},dict(schema='unknown',approval_reference='x'),dict(schema=a.SCHEMA,approval_reference='')])
def test_invalid_or_mixed_owner_configuration_does_not_activate(value):
    with pytest.raises(StateError):a.configuration(dict(GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps({a.KEY:value})))
    assert a.configuration({}) is None
    valid=dict(schema=a.SCHEMA,approval_reference='Synthetic only')
    with pytest.raises(StateError):a.configuration(dict(GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps({a.KEY:valid,'review_only_plan':{}})))


def test_compressed_store_retains_complete_kind_application_and_new_medical_case(monkeypatch):
    from app import receipt_storage as storage
    from test_receipt_hosted_connection import script
    runtime,transport,ai,ui,_,ledger,_,_,service,_,entry,_=rig(monkeypatch,compressed=True)
    ui.register_case(entry,dict(action='種類を確認',kind='医療'))
    assert runtime.register(entry['request_id'])['financial_write_count']==0
    wire=json.loads(transport.read());assert wire['schema']==storage.PHYSICAL_SCHEMA
    assert encoded(storage.decode_root(wire))==encoded(runtime.owner.store.value)
    decoded=script([dict(action='storage_decode',root=wire)])
    assert decoded['errors']==[] and decoded['outputs']==[runtime.owner.store.value]
    assert len(runtime.owner.read()['requests'])==2 and ledger.calls==ai.analyze_receipt.call_count==0


def test_whole_pdf_kind_answer_keeps_existing_page_and_unit_application_boundary(monkeypatch):
    runtime,_,ai,ui,_,ledger,_,_,service,_,entry,_=rig(monkeypatch,mime='application/pdf')
    before=deepcopy(service.items);ui.register_case(entry,dict(action='種類を確認',kind='医療'))
    assert runtime.register(entry['request_id'])['financial_write_count']==0
    assert service.items==before and 'application' not in runtime.owner.read()['requests'][entry['request_id']]
    assert ledger.calls==ai.analyze_receipt.call_count==0


def test_source_change_after_intent_keeps_fence_and_never_changes_native_items(monkeypatch):
    runtime,transport,ai,ui,_,ledger,args,_,service,_,entry,_=rig(monkeypatch)
    before=deepcopy(service.items);ui.register_case(entry,dict(action='種類を確認',kind='医療'))
    original=transport.write
    def write(payload):
        original(payload)
        request=json.loads(payload)['receipt_hosted_v1']['requests'].get(entry['request_id'],{})
        if request.get('application',{}).get('phase')=='started':service.verify_source=lambda *_:dict(version='999')
    transport.write=write
    with pytest.raises(StateError):runtime.register(entry['request_id'])
    assert runtime.owner.store.value['confirmation_items']==before
    assert runtime.owner.store.value['receipt_hosted_v1']['requests'][entry['request_id']]['application']['phase']=='started'
    with pytest.raises(StateError):restored(runtime,transport,args)
    assert ledger.calls==ai.analyze_receipt.call_count==0


def test_payroll_is_not_rerouted_to_medical(monkeypatch):
    runtime,_,ai,ui,_,ledger,_,_,service,_,entry,_=rig(monkeypatch,classification='payroll')
    before=deepcopy(service.items);ui.register_case(entry,dict(action='種類を確認',kind='医療'))
    result=runtime.register(entry['request_id'])
    assert result['state']=='保留' and result['financial_write_count']==0 and service.items==before
    assert not any('application' in r for r in runtime.owner.read()['requests'].values())
    assert ledger.calls==ai.analyze_receipt.call_count==0


def test_new_native_input_after_intent_is_retained_without_application_or_retry(monkeypatch):
    runtime,transport,ai,ui,_,ledger,args,_,_,key,entry,_=rig(monkeypatch)
    ui.register_case(entry,dict(action='種類を確認',kind='医療'));original=transport.write;applied=[]
    def write(payload):
        value=json.loads(payload);phase=value['receipt_hosted_v1']['requests'].get(entry['request_id'],{}).get('application',{}).get('phase')
        if phase=='applying':applied.append(payload)
        original(payload)
        if phase=='started':
            value['confirmation_items'][key]['inputs'][0]='Retained concurrent synthetic input'
            transport.payload=encoded(value)
    transport.write=write
    with pytest.raises(StateError):runtime.register(entry['request_id'])
    assert json.loads(transport.read())['confirmation_items'][key]['inputs'][0]=='Retained concurrent synthetic input'
    assert applied==[]
    with pytest.raises(StateError):restored(runtime,transport,args)
    assert ledger.calls==ai.analyze_receipt.call_count==0


def test_revoked_parent_after_native_readback_does_not_complete_or_stage_a_followup(monkeypatch):
    runtime,transport,ai,ui,_,ledger,args,parent,_,_,entry,_=rig(monkeypatch)
    ui.register_case(entry,dict(action='種類を確認',kind='医療'));original=transport.write
    def write(payload):
        original(payload)
        if json.loads(payload)['receipt_hosted_v1']['requests'].get(entry['request_id'],{}).get('application',{}).get('phase')=='verified':
            parent.fail('receipts')
    transport.write=write
    with pytest.raises(StateError):runtime.register(entry['request_id'])
    state=runtime.owner.store.value['receipt_hosted_v1']
    assert state['requests'][entry['request_id']]['state']=='started' and len(state['requests'])==1
    assert state['requests'][entry['request_id']]['application']['phase']=='verified'
    with pytest.raises(StateError):restored(runtime,transport,args)
    assert ledger.calls==ai.analyze_receipt.call_count==0


@pytest.mark.parametrize('mime',['image/png','application/pdf'])
def test_general_answer_closes_only_kind_history_and_preserves_unknown_gate(monkeypatch,mime):
    from app.receipt_confirmation import closed_intake_metadata,INTAKE_CLOSED_NO_EFFECT_REASON
    runtime,transport,ai,ui,port,ledger,args,parent,service,key,entry,calls=rig(monkeypatch,mime=mime)
    old=deepcopy(service.items[key]);before=deepcopy((ledger.rows,parent.value))
    ui.register_case(entry,dict(action='種類を確認',kind='一般（非医療）'))
    result=runtime.register(entry['request_id'])
    expected=dict(old,status='closed_machine',reason=INTAKE_CLOSED_NO_EFFECT_REASON)
    assert service.items=={key:expected} and expected['gate']==old['gate'] and expected['inputs']==old['inputs']==['']*8
    assert closed_intake_metadata(key,expected,entry['source'])
    request=runtime.owner.read()['requests'][entry['request_id']]
    assert request['application']['phase']=='complete' and request['application']['followup_ref'] is None
    assert request['application']['entry_json']==a.text(entry)
    assert json.loads(request['application']['registration_json'])[6]==request['snapshot_digest']
    assert result['state']=='検証済み・未記帳' and result['financial_write_count']==0
    assert len(runtime.owner.read()['requests'])==1 and (ledger.rows,parent.value)==before
    assert ledger.calls==ai.analyze_receipt.call_count==0 and not service.db.writes
    saved=transport.read();old_calls=len(calls)
    with pytest.raises(StateError):runtime.register(entry['request_id'])
    assert transport.read()==saved and calls[old_calls:]==['read']


def test_general_answer_then_fresh_normal_processing_posts_once_through_existing_writer(monkeypatch):
    runtime,_,ai,ui,_,ledger,_,_,service,key,entry,_=rig(monkeypatch)
    runtime.owner.financial_apply=True;runtime.native_apply=True
    value=deepcopy(runtime.owner.store.value);value['receipt_hosted_v1']['financial_write_enabled']=True;runtime.owner.store.save(value)
    ui.register_case(entry,dict(action='種類を確認',kind='一般（非医療）'))
    assert runtime.register(entry['request_id'])['financial_write_count']==0
    assert ledger.calls==ai.analyze_receipt.call_count==0
    old_kind=deepcopy(service.items[key])
    result=runtime.process_bytes(RAW,'image/png',SID)
    assert result['status']=='imported' and result['accounting_readback_complete'] is True
    assert ledger.calls==3 and ai.analyze_receipt.call_count==1
    assert service.items[key]==old_kind
    saved=deepcopy(ledger.rows)
    assert runtime.process_bytes(RAW,'image/png',SID)['status']=='skipped'
    assert ledger.rows==saved and ledger.calls==3 and ai.analyze_receipt.call_count==1


@pytest.mark.parametrize('classification',['medical','payroll','sensitive_unknown'])
def test_general_answer_cannot_authorize_ai_when_fresh_gate_is_sensitive_or_unknown(monkeypatch,classification):
    runtime,_,ai,ui,_,ledger,_,_,service,key,entry,_=rig(monkeypatch)
    ui.register_case(entry,dict(action='種類を確認',kind='一般（非医療）'));runtime.register(entry['request_id'])
    saved=deepcopy(service.items)
    monkeypatch.setattr('app.receipt_hosted.evaluate_receipt_privacy',lambda *_a,**_k:SimpleNamespace(classification=classification,gemini_allowed=False,buyback_evidence=False))
    assert runtime.process_bytes(RAW,'image/png',SID)['status']=='privacy_blocked'
    assert service.items==saved and ledger.calls==ai.analyze_receipt.call_count==0


@pytest.mark.parametrize('classification',['medical','payroll'])
def test_known_sensitive_kind_question_never_accepts_general_release(monkeypatch,classification):
    runtime,_,ai,ui,_,ledger,_,_,service,_,entry,_=rig(monkeypatch,classification=classification)
    before=deepcopy(service.items);ui.register_case(entry,dict(action='種類を確認',kind='一般（非医療）'))
    assert runtime.register(entry['request_id'])['state']=='保留'
    assert service.items==before and ledger.calls==ai.analyze_receipt.call_count==0


def test_general_release_loss_after_native_save_keeps_unknown_owner_fence(monkeypatch):
    runtime,transport,ai,ui,_,ledger,args,_,service,key,entry,_=rig(monkeypatch)
    ui.register_case(entry,dict(action='種類を確認',kind='一般（非医療）'));original=transport.write;original_read=transport.read;writes=[];pending=[]
    def write(payload):
        value=json.loads(payload);original(payload)
        if value['confirmation_items'][key]['status']=='closed_machine' and value['receipt_hosted_v1']['requests'][entry['request_id']]['application']['phase']=='applying':
            writes.append(payload);pending.append(True)
    def read():
        if pending:pending.pop();raise TimeoutError('Synthetic lost native readback')
        return original_read()
    transport.write=write;transport.read=read
    with pytest.raises((StateError,TimeoutError)):runtime.register(entry['request_id'])
    assert len(writes)==1 and json.loads(original_read())['confirmation_items'][key]['status']=='closed_machine'
    with pytest.raises(StateError):restored(runtime,transport,args)
    assert ledger.calls==ai.analyze_receipt.call_count==0


def test_general_release_does_not_permit_same_hash_with_new_source_version(monkeypatch):
    runtime,_,ai,ui,_,ledger,_,_,service,key,entry,_=rig(monkeypatch)
    ui.register_case(entry,dict(action='種類を確認',kind='一般（非医療）'));runtime.register(entry['request_id'])
    old=deepcopy(service.items[key]);runtime.sources[SID]=dict(runtime.sources[SID],version='2')
    with pytest.raises(StateError,match='historical_owner_conflict'):
        runtime.process_bytes(RAW,'image/png',SID)
    assert service.items[key]==old and ledger.calls==ai.analyze_receipt.call_count==0
