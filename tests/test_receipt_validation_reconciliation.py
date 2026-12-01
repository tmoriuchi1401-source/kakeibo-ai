"""Real Script + existing store, after a lost claim response. Synthetic only."""
from copy import deepcopy
from hashlib import sha256
import json
from types import SimpleNamespace

import pytest

from app import receipt_validation_reconciliation as d
from app.drive_run_state import StateError
from app.page_receipt_model import digest
from app.receipt_reimport_production import digest as manifest_digest
from app.receipt_hosted import KEY,ReceiptOwner
from app.production_ledger import initial_ledger,ProductionLedger
from test_receipt_reimport_production import MemoryTransport
from test_receipt_hosted_connection import script
from test_receipt_hosted import RAW
from test_receipt_purpose_owner import manual_rig,manual_register,review_only_plan


def rig(monkeypatch):
    runtime,transport,ai,port,db,args,old_parent,entry,_,_=manual_rig(monkeypatch)
    native=runtime.owner.store;manifest=deepcopy(native.value['manifest'])
    manifest.update(folder_id='synthetic-folder-b',owner_email='owner@synthetic.invalid')
    native.expected_digest=manifest_digest(manifest);value=deepcopy(native.value);value['manifest']=manifest;native.save(value)
    native.transport.binding=SimpleNamespace(file_id='synthetic-native-state')
    review_only_plan(runtime,entry);runtime.stage_native(entry);rid=manual_register(port,entry)
    original=port.read(rid)['row'];real_claim=port.claim
    def lost_claim(*args):
        real_claim(*args);raise TimeoutError('synthetic lost response')
    port.claim=lost_claim
    with pytest.raises(TimeoutError):runtime.register(rid)
    claimed=port.read(rid)['row'];request=deepcopy(native.value[KEY]['requests'][rid])
    parent=ProductionLedger(MemoryTransport(initial_ledger(old_parent.binding)),old_parent.binding)
    source=entry['source'];sources=[dict(id=source['source_id'],version=source['version'],sha256Checksum=source['sha256'],
        mimeType=source['mime_type'],size=str(len(RAW)),parents=[manifest['folder_id']],owners=[dict(emailAddress=manifest['owner_email'])],trashed=False)]
    result=dict(request_id=rid,snapshot_digest=original[6],purpose=entry['purpose'],state='検証済み・未記帳',
        issues=[],posting_authority=False,financial_write_count=0)
    record=dict(schema=d.SCHEMA,failed_run=dict(id=23401,sha='b'*40,attempt=1),native_file_id='synthetic-native-state',
        native_sha256=sha256(native.payload).hexdigest(),parent_sha256=sha256(parent.payload).hexdigest(),
        financial_sha256='a'*64,financial_metadata_sha256='b'*64,ui_sha256='c'*64,sources=sources,entry=entry,
        before_request=request,original_row=original,claimed_row=claimed,result=result,evidence_reference='synthetic exact no-write reconciliation evidence')
    port.state.update(config=dict(enabled=False));port.state['properties']['RECEIPT_REVIEW_REGISTER_ENABLED']='false'
    calls=[];fault={}
    class Adapter:
        def reconcile_validation(self,action,record,file_id,payload_sha256):
            calls.append(action)
            if fault.get('before')==action:raise TimeoutError('synthetic before response')
            response=script([dict(action='validation_reconcile',command=dict(action=action,record=record,file_id=file_id,payload_sha256=payload_sha256))],
                **port.state,bootstrap_file_id=file_id,bootstrap_state_text=native.transport.read().decode(),http_ports=True,
                drive_bytes=list(RAW),drive_versions_by_id={source['source_id']:source['version']},**fault.get('script',{}))
            port.state.update({k:response[k] for k in ('cases','requests','ui','ui_width','properties')})
            if response['errors']:raise StateError(response['errors'][0])
            if fault.get('after')==action:raise TimeoutError('synthetic lost delivered response')
            return response['outputs'][0]
    def observe(stopped):
        d.require(port.state['config']['enabled'] is False and port.state['properties'].get('RECEIPT_REVIEW_REGISTER_ENABLED')!='true'
            and bool(port.state['properties'].get('RECEIPT_REVIEW_STOPPED'))==stopped)
        return deepcopy({k:record[k] for k in ('financial_sha256','financial_metadata_sha256','ui_sha256','sources')})
    def validate():
        actual=runtime.purpose_services.validate(json.loads(record['original_row'][5]),entry)
        assert actual['state']==result['state'] and actual['issues']==[] and actual['financial_write_count']==0
        return deepcopy(result)
    operator=dict(guard=lambda:None,observe=observe,validate=validate,port=Adapter(),apply=True)
    return native,record,operator,port,db,parent,ai,calls,fault


def test_claimed_validation_completed_without_new_claim_nonce_or_financial_parent(monkeypatch):
    native,record,args,port,db,parent,ai,calls,_=rig(monkeypatch)
    before=deepcopy(native.value);ledger=deepcopy(db.rows);parent_raw=parent.payload;ui=deepcopy(port.state['ui'])
    assert d.reconcile(native,record,**args)['written']==0 and calls==['apply','finish']
    actual=ReceiptOwner(native).read();rid=record['entry']['request_id'];archive=native.value[d.HISTORY][digest(record)]
    assert actual['requests'][rid]['state']=='complete' and actual['requests'][rid]['result']==record['result']
    assert archive['phase']=='complete' and archive['record']==record and archive['finished_row'][:7]==record['original_row'][:7]
    assert {k:v for k,v in native.value.items() if k not in {KEY,d.HISTORY}}=={k:v for k,v in before.items() if k!=KEY}
    assert set(actual['requests'])==set(before[KEY]['requests']) and port.state['ui']==ui
    assert port.state['requests'][1][:7]==record['original_row'][:7] and port.state['requests'][1][7]=='検証済み・未記帳'
    assert parent.transport.read()==parent_raw and db.rows==ledger and db.calls==ai.analyze_receipt.call_count==0
    assert not port.state['properties'].get('RECEIPT_REVIEW_STOPPED')
    with pytest.raises(StateError):d.reconcile(native,record,**args)
    assert calls==['apply','finish']


def test_operator_preview_preserves_started_and_every_state(monkeypatch):
    native,record,args,port,db,parent,ai,calls,_=rig(monkeypatch);args['apply']=False
    before=deepcopy((native.value,port.state,db.rows,parent.payload))
    assert d.reconcile(native,record,**args)['written']==0
    assert (native.value,port.state,db.rows,parent.payload)==before and calls==[]
    with pytest.raises(StateError,match='unknown_no_retry'):ReceiptOwner(native)


def test_archive_capacity_is_checked_before_reserving_any_effect(monkeypatch):
    native,record,args,port,db,parent,ai,calls,_=rig(monkeypatch)
    value=deepcopy(native.value);value['synthetic_old_history']='x'*1000000;native.save(value)
    record['native_sha256']=sha256(native.payload).hexdigest();before=deepcopy(native.value)
    with pytest.raises(StateError):d.reconcile(native,record,**args)
    assert native.value==before and calls==[]


@pytest.mark.parametrize('field',['native_sha256','native_file_id','before_request','claimed_row','original_row','result','entry','failed_run'])
def test_fixed_record_tampering_denies_before_any_effect(monkeypatch,field):
    native,record,args,port,db,parent,ai,calls,_=rig(monkeypatch);before=deepcopy((native.value,port.state,db.rows,parent.payload))
    if field=='native_sha256':record[field]='f'*64
    elif field=='native_file_id':record[field]='another-native-file'
    elif field=='before_request':record[field]['phase']='intake'
    elif field=='claimed_row':record[field][6]='e'*64
    elif field=='original_row':record[field][7]='検証中'
    elif field=='result':record[field]['financial_write_count']=1
    elif field=='entry':record[field]['request_id']='11111111-1111-4111-8111-111111111111'
    else:record[field]['attempt']=2
    with pytest.raises(StateError):d.reconcile(native,record,**args)
    assert (native.value,port.state,db.rows,parent.payload)==before and calls==[]


@pytest.mark.parametrize('boundary',['financial_on','permanent_stop','another_started','registered_complete','backend_on','register_on'])
def test_existing_boundaries_are_not_released_or_avoided(monkeypatch,boundary):
    native,record,args,port,db,parent,ai,calls,_=rig(monkeypatch)
    if boundary=='financial_on':native.value[KEY]['financial_write_enabled']=True
    elif boundary=='permanent_stop':port.state['properties']['RECEIPT_REVIEW_STOPPED']='permanent-fence'
    elif boundary=='another_started':native.value[KEY]['requests']['another']=deepcopy(record['before_request'])
    elif boundary=='registered_complete':native.value[KEY]['requests'][record['entry']['request_id']]['state']='complete'
    elif boundary=='backend_on':port.state['config']['enabled']=True
    else:port.state['properties']['RECEIPT_REVIEW_REGISTER_ENABLED']='true'
    before=deepcopy((native.value,port.state,db.rows,parent.payload))
    with pytest.raises(StateError):d.reconcile(native,record,**args)
    assert (native.value,port.state,db.rows,parent.payload)==before and calls==[]


@pytest.mark.parametrize('where,when',[('apply','before'),('apply','after'),('finish','before'),('finish','after')])
def test_lost_operator_response_never_retries_or_erases_original_claim(monkeypatch,where,when):
    native,record,args,port,db,parent,ai,calls,fault=rig(monkeypatch);fault[when]=where
    before=deepcopy(db.rows);parent_raw=parent.payload
    with pytest.raises(TimeoutError):d.reconcile(native,record,**args)
    archive=native.value[d.HISTORY][digest(record)];assert archive['record']==record
    assert calls==(['apply'] if where=='apply' else ['apply','finish'])
    assert db.rows==before and parent.transport.read()==parent_raw and db.calls==ai.analyze_receipt.call_count==0
    with pytest.raises(StateError):d.reconcile(native,record,**args)


@pytest.mark.parametrize('fault',['before','after','readback'])
def test_actual_script_partial_delivery_stays_fenced(monkeypatch,fault):
    native,record,args,port,db,parent,ai,calls,control=rig(monkeypatch);control['script']=dict(fault=fault)
    before=deepcopy(db.rows);parent_raw=parent.payload
    with pytest.raises(StateError):d.reconcile(native,record,**args)
    assert native.value[d.HISTORY][digest(record)]['phase']=='started'
    assert native.value[KEY]['requests'][record['entry']['request_id']]==record['before_request']
    assert db.rows==before and parent.transport.read()==parent_raw and calls==['apply']
    with pytest.raises(StateError,match='unknown_no_retry'):ReceiptOwner(native)


@pytest.mark.parametrize('fault',['hash','parent','owner','version','network'])
def test_fresh_original_mismatch_never_finishes_a_claim(monkeypatch,fault):
    native,record,args,port,db,parent,ai,calls,control=rig(monkeypatch);control['script']=dict(drive_fault=fault)
    before=deepcopy(db.rows);parent_raw=parent.payload
    with pytest.raises(StateError):d.reconcile(native,record,**args)
    assert native.value[KEY]['requests'][record['entry']['request_id']]==record['before_request']
    assert port.state['requests'][1][7:9]==['検証中',''] and db.rows==before and parent.transport.read()==parent_raw
    assert calls==['apply'] and db.calls==ai.analyze_receipt.call_count==0


@pytest.mark.parametrize('boundary',['distinct_inbox','wrong_actor','wrong_parent','financial_authority'])
def test_real_factory_keeps_operator_authority_and_historical_folder(monkeypatch,boundary):
    from app import receipt_hosted as h,receipt_confirmation_production as context,receipt_hosted_review as review
    from app import google_clients as clients,receipt_parent_recovery as recovery,receipt_purpose_owner as purposes
    from app.receipt_hosted_writer import ReviewOnlyReceiptAuthority,ProductionReceiptAuthority
    native,record,args,port,db,parent,ai,calls,_=rig(monkeypatch)
    env=dict(GITHUB_ACTIONS='true',GITHUB_REF='refs/heads/main',GITHUB_REPOSITORY='tmoriuchi1401-source/kakeibo-ai',
        KAKEIBO_PRODUCTION_ENABLED='true',KAKEIBO_VALIDATED_MAIN_SHA='b'*40,GITHUB_SHA='b'*40,
        RUNNER_ENVIRONMENT='github-hosted',RUNNER_OS='Linux',KAKEIBO_LEGACY_DISABLED='true',
        WORKFLOW_REF='tmoriuchi1401-source/kakeibo-ai/.github/workflows/kakeibo-production.yml@refs/heads/main',
        WORKFLOW_SHA='b'*40,GITHUB_EVENT_NAME='workflow_dispatch',GITHUB_RUN_ATTEMPT='1',
        GITHUB_ACTOR='tmoriuchi1401-source',GITHUB_TRIGGERING_ACTOR='tmoriuchi1401-source',
        RECEIPT_REVIEW_ONLY_PARENT_SHA256=sha256(parent.payload).hexdigest())
    if boundary=='wrong_actor':env['GITHUB_ACTOR']='wrong-owner'
    if boundary=='wrong_parent':record['parent_sha256']='f'*64
    env['GOOGLE_RECEIPT_OWNER_TOKEN_JSON']=json.dumps(dict(review_only_plan=native.value[KEY]['review_only_plan'],review_validation_reconciliation=record))
    authority=(ProductionReceiptAuthority if boundary=='financial_authority' else ReviewOnlyReceiptAuthority)(env,parent)
    settings=SimpleNamespace(spreadsheet_id=native.spreadsheet_id,receipt_drive_folder_id='ordinary-inbox')
    monkeypatch.setattr(h,'production_authority',lambda *_:authority)
    verified=[]
    def verify(source,folder):
        assert folder==native.value['manifest']['folder_id'] and folder!='ordinary-inbox'
        verified.append(source['source_id']);return dict(version=source['version'])
    monkeypatch.setattr(context,'open_context',lambda *_:(settings,native,None,verify))
    monkeypatch.setattr(review,'open_registration_observer',lambda *a:a[-1])
    monkeypatch.setattr(review,'_open_port',lambda *a:(args['port'],{}))
    service=purposes.NativePurposeServices(legacy=dict(db=db,readers=db,owner_check=lambda _:True,
        verify=lambda source:verify(source,purposes.review_source_folder(settings,native,env,source))))
    monkeypatch.setattr(purposes,'open_services',lambda *_:service)
    monkeypatch.setattr(h,'pdf_source_unowned',lambda *_:True)
    monkeypatch.setattr(clients,'read_only_drive_service',lambda:object())
    monkeypatch.setattr(clients,'read_only_sheets_service',lambda:object())
    monkeypatch.setattr(recovery,'observation',lambda *_,expected_stop=False:args['observe'](expected_stop))
    before=deepcopy((native.value,port.state,db.rows,parent.payload))
    if boundary=='distinct_inbox':assert d.run_from_environment(settings,env)['written']==0 and calls==['apply','finish'] and verified
    else:
        with pytest.raises(StateError):d.run_from_environment(settings,env)
        assert (native.value,port.state,db.rows,parent.payload)==before and calls==[]
    assert db.calls==ai.analyze_receipt.call_count==0


def test_only_exact_operator_preimage_can_prepare_parent_scan_without_weakening_confirmation(monkeypatch,tmp_path):
    from app import receipt_confirmation_production as context
    native,record,args,port,db,parent,ai,calls,_=rig(monkeypatch)
    settings=SimpleNamespace(spreadsheet_id=native.spreadsheet_id)
    monkeypatch.setattr(context,'open_context',lambda *_:(settings,native,db,None))
    target=tmp_path/'scan.json';env=dict(RECEIPT_SCAN_PLAN=str(target),RECEIPT_HOSTED_REVIEW_BINDING='synthetic binding',
        RECEIPT_REVIEW_ONLY_PARENT_SHA256=record['parent_sha256'],
        GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(dict(review_validation_reconciliation=record)))
    before=deepcopy((native.value,port.state,db.rows,parent.payload))
    assert d.prepare_scan(env)['written']==0
    assert json.loads(target.read_bytes())==dict(sources=[],multipage_sources=[],hosted_receipts=True,review_only=True)
    assert (native.value,port.state,db.rows,parent.payload)==before and calls==[]
    env.pop('GOOGLE_RECEIPT_OWNER_TOKEN_JSON')
    assert d.prepare_scan(env) is None
    with pytest.raises(StateError,match='unknown_no_retry'):context.execute(env,True)
