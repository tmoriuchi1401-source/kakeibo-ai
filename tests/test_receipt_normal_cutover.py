"""Actual Script/store cutover with only synthetic Google services."""
from copy import deepcopy
from hashlib import sha256
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app import receipt_normal_cutover as c,receipt_normal_scope as s
from app.drive_run_state import StateError
from app.page_receipt_model import digest
from app.receipt_hosted import ReceiptOwner
from app.receipt_purpose_owner import review_source_folder
from test_receipt_normal_scope import rig as scoped_rig


class Observer:
    def __init__(self,port):self.port=port
    def _get(self,_suffix,params):
        return self.port.call(dict(action='column_cutover_raw',range=params['ranges'],fields=params['fields']))
    def book_metadata(self):return self._get('',dict(ranges="'確認'!A1:A1",fields='spreadsheetId,sheets(properties)'))
    def catalog(self):
        return dict(valueRanges=[dict(values=deepcopy(self.port.state['cases'])),dict(values=deepcopy(self.port.state['requests'])),dict(values=[])])


def rig(monkeypatch):
    runtime,transport,ai,port,db,parent,entry,settings,old=scoped_rig(monkeypatch,columns=True)
    native=runtime.owner.store;whole=deepcopy(native.value);whole.pop(s.HISTORY)
    whole['receipt_hosted_v1']['review_only_plan']=deepcopy(old['legacy_plan']);native.save(whole)
    before=old['config']['before_binding'];receiver=port.state['config'];receiver['folder_id']=before['folder_id']
    port.state['properties']['RECEIPT_REVIEW_CONFIG_JSON']=json.dumps(receiver,separators=(',',':'))
    observer=Observer(port)
    status=lambda:port.call(dict(action='normal_scope_status'))
    config={}
    def evidence():
        ui,_,_=c.ui_evidence(observer)
        return dict(ui,native_peers_digest=digest(c.peers(native.value,storage_migration=config.get(s.STORAGE))))
    initial_evidence=evidence()
    config=c.approval_configuration(native,before,settings.receipt_drive_folder_id,initial_evidence,
        '合成の切替承認・本番適用不可',owner_quiescence_confirmed=True)
    calls=[];fault={};other=dict(finance='a'*64,originals='b'*64,parent='c'*64)
    def invoke(action,key,file_id,payload):
        calls.append(action)
        assert file_id==native.transport.binding.file_id and payload==sha256(native.transport.read()).hexdigest()
        if fault.get('before')==action:raise TimeoutError('Synthetic before delivery')
        result=port.call(dict(action='normal_scope',command=dict(action=action,record_digest=key,file_id=file_id,payload_sha256=payload)))
        if fault.get('mutate')==action:other['finance']='d'*64
        if fault.get('peer_mutate')==action:port.state['properties']['SYNTHETIC_PEER_CHANGE']='retained unexpected change'
        if fault.get('after')==action:raise TimeoutError('Synthetic lost reply')
        return result
    args=dict(observe=lambda:dict(other,ui_digest=digest(c.ui_evidence(observer)[1])),evidence=evidence,status=status,
        guard=Mock(),port=SimpleNamespace(normal_scope=invoke,status=lambda:port.call(dict(action='hosted',command=dict(action='status')))),apply=True)
    return native,config,settings,args,calls,fault,runtime,ai,port,db,parent,entry


def test_actual_cutover_preserves_all_inputs_requests_and_old_source_scope_without_financial_or_parent_write(monkeypatch):
    native,config,settings,args,calls,_,runtime,ai,port,db,parent,entry=rig(monkeypatch)
    before=deepcopy((c.peers(native.value),port.state['cases'],port.state['requests'],db.rows,parent.value))
    assert c.cutover(native,config,settings,**args)==dict(found=1,written=0,needs_review=0,unchanged=0,failure=0)
    assert calls==['pause','apply','resume']
    assert (c.peers(native.value),port.state['cases'],port.state['requests'],db.rows,parent.value)==before
    assert ReceiptOwner(native).read().get('review_only_plan') is None
    assert s.completed(native.value)['readback']['verified'] is True
    assert review_source_folder(settings,native,{})==config['after_binding']['folder_id']
    assert review_source_folder(settings,native,{},entry['source'])==config['before_binding']['folder_id']
    assert c.status_matches(args['status'](),config,after=True,on=True,stopped=False,
        script_peers_digest=s.completed(native.value)['before_script_peers_digest'])
    assert db.calls==ai.analyze_receipt.call_count==0
    with pytest.raises(StateError):c.cutover(native,config,settings,**args)
    assert calls==['pause','apply','resume']


def test_preview_is_read_only_and_keeps_live_plan_and_receiver(monkeypatch):
    native,config,settings,args,calls,_,_,ai,port,db,parent,_=rig(monkeypatch)
    before=deepcopy((native.value,port.state,db.rows,parent.value));args['apply']=False
    assert c.cutover(native,config,settings,**args)['written']==0
    assert (native.value,port.state,db.rows,parent.value)==before and not calls
    assert db.calls==ai.analyze_receipt.call_count==0


@pytest.mark.parametrize('compressed',[False,True])
def test_owner_transport_reaches_actual_cutover_receiver_with_both_storage_formats(monkeypatch,compressed):
    from app.receipt_hosted_review import OwnerReviewPort,RPC_TIMEOUT
    from app.receipt_reimport_production import ReimportStore,encoded
    from app import receipt_storage as storage
    native,config,settings,args,_,_,_,ai,port,db,parent,_=rig(monkeypatch)
    if compressed:
        # Fixture installation only: production has no migration entry point.
        whole=deepcopy(native.value);whole[storage.MARKER]=dict(schema=storage.SCHEMA)
        native.transport.payload=encoded(storage.encode_root(whole))
        native=ReimportStore(native.transport,native.expected_digest,native.spreadsheet_id)
        config['evidence']['native_peers_digest']=digest(c.peers(native.value))
        args['evidence']=lambda:dict(c.ui_evidence(Observer(port))[0],native_peers_digest=digest(c.peers(native.value)))
    calls=[]
    class Session:
        def post(self,url,*,json,timeout,allow_redirects):
            assert url=='https://script.googleapis.com/v1/scripts/'+config['before_binding']['deployment_id']+':run'
            assert timeout==RPC_TIMEOUT and allow_redirects is False
            function,parameters=json['function'],json['parameters'];calls.append(function)
            if function=='receiptHostedNormalScopeStatus':
                assert parameters==[];result=port.call(dict(action='normal_scope_status'))
            else:
                assert function=='receiptHostedNormalScope' and len(parameters)==1
                result=port.call(dict(action='normal_scope',command=parameters[0]))
            return SimpleNamespace(status_code=200,json=lambda:dict(done=True,response={
                '@type':'type.googleapis.com/google.apps.script.v1.ExecutionResponse','result':result}))
    owner=OwnerReviewPort(Session(),config['before_binding']['script_id'],config['before_binding']['deployment_id'])
    args.update(port=owner,status=owner.normal_scope_status)
    before=deepcopy((c.peers(native.value),port.state['cases'],port.state['requests'],db.rows,parent.value))
    assert c.cutover(native,config,settings,**args)['written']==0
    assert calls.count('receiptHostedNormalScope')==3
    assert (c.peers(native.value),port.state['cases'],port.state['requests'],db.rows,parent.value)==before
    assert s.completed(native.value)['readback']['verified'] is True
    assert db.calls==ai.analyze_receipt.call_count==0
    if compressed:assert json.loads(native.transport.read())['schema']==storage.PHYSICAL_SCHEMA
    with pytest.raises(StateError,match='command_forbidden'):owner._execute('unapprovedFunction',[])


def test_native_grid_with_empty_calculated_result_keeps_formula_and_all_inputs(monkeypatch):
    from app import receipt_review_layout as layout
    _,_,_,_,_,_,_,_,port,_,_,_=rig(monkeypatch)
    observer=Observer(port);before=c.ui_evidence(observer)[0]
    index=next(i for i,(_,key) in enumerate(layout.fields()) if key==5)
    cell=port.state['column_cells'][str(index+1)+':2'];formula=cell['userEnteredValue']['formulaValue']
    port.state['column_grid'][index][1]='' # Google omits effectiveValue for a calculated empty string.
    assert c.ui_evidence(observer)[0]==before
    assert port.state['column_cells'][str(index+1)+':2']['userEnteredValue']['formulaValue']==formula


@pytest.mark.parametrize('action',['pause','apply','resume'])
@pytest.mark.parametrize('when',['before','after'])
def test_lost_reply_never_replays_and_leaves_durable_owner_fence(monkeypatch,action,when):
    native,config,settings,args,calls,fault,_,ai,port,db,parent,_=rig(monkeypatch)
    before=deepcopy((c.peers(native.value),db.rows,parent.value));fault[when]=action
    with pytest.raises(TimeoutError):c.cutover(native,config,settings,**args)
    assert calls==['pause','apply','resume'][:['pause','apply','resume'].index(action)+1]
    previous=deepcopy(calls)
    assert native.value[s.HISTORY][digest(config)]['phase']=={'pause':'started','apply':'switched','resume':'verified'}[action]
    with pytest.raises(StateError):ReceiptOwner(native).read()
    with pytest.raises(StateError):c.cutover(native,config,settings,**args)
    assert calls==previous and (c.peers(native.value),db.rows,parent.value)==before
    assert db.calls==ai.analyze_receipt.call_count==0


@pytest.mark.parametrize('action',['pause','apply','resume'])
def test_independent_observation_drift_stops_without_repair_or_retry(monkeypatch,action):
    native,config,settings,args,calls,fault,_,ai,_,db,_,_=rig(monkeypatch);fault['mutate']=action
    with pytest.raises(StateError):c.cutover(native,config,settings,**args)
    assert native.value[s.HISTORY][digest(config)]['phase']!='complete'
    previous=deepcopy(calls)
    with pytest.raises(StateError):c.cutover(native,config,settings,**args)
    assert calls==previous and db.calls==ai.analyze_receipt.call_count==0


@pytest.mark.parametrize('change',['quiescence','folder','principal','deployment','native_file','native_digest','catalog','requests','inputs'])
def test_fixed_preimage_drift_is_denied_before_first_script_mutation(monkeypatch,change):
    native,config,settings,args,calls,_,_,ai,_,db,_,_=rig(monkeypatch)
    if change=='quiescence':config['owner_quiescence_confirmed']=False
    if change=='folder':config['after_binding']['folder_id']=config['before_binding']['folder_id']
    if change=='principal':config['after_binding']['owner_email']='other@synthetic.invalid'
    if change=='deployment':config['after_binding']['deployment_id']='other-synthetic-deployment'
    if change=='native_file':config['native_file_id']='other-synthetic-native'
    key={'native_digest':'native_peers_digest','catalog':'catalog_digest','requests':'requests_digest','inputs':'ui_inputs_digest'}.get(change)
    if key:config['evidence'][key]='0'*64
    before=deepcopy(native.value)
    with pytest.raises(StateError):c.cutover(native,config,settings,**args)
    assert native.value==before and not calls and db.calls==ai.analyze_receipt.call_count==0


@pytest.mark.parametrize('action',['pause','apply','resume'])
def test_script_peer_change_during_maintenance_keeps_unfinished_fence(monkeypatch,action):
    native,config,settings,args,calls,fault,_,ai,_,db,_,_=rig(monkeypatch);fault['peer_mutate']=action
    with pytest.raises(StateError):c.cutover(native,config,settings,**args)
    assert native.value[s.HISTORY][digest(config)]['phase']!='complete'
    previous=deepcopy(calls)
    with pytest.raises(StateError):c.cutover(native,config,settings,**args)
    assert calls==previous and db.calls==ai.analyze_receipt.call_count==0


def test_configuration_is_manual_only_and_cannot_mix_a_financial_or_other_operator(monkeypatch):
    _,config,_,_,_,_,_,_,_,_,_,_=rig(monkeypatch)
    env=dict(GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(dict(review_normal_cutover=config)),GITHUB_EVENT_NAME='schedule',MANUAL_SCOPE='drive_receipts',MANUAL_MODE='apply')
    assert c.selected_configuration(env) is None
    env['GITHUB_EVENT_NAME']='workflow_dispatch';assert c.selected_configuration(env)==config
    for name in ('review_manual_posting','review_pdf_posting','review_column_cutover','review_source_binding_installation'):
        env['GOOGLE_RECEIPT_OWNER_TOKEN_JSON']=json.dumps(dict(review_normal_cutover=config,**{name:{}}))
        with pytest.raises(StateError):c.selected_configuration(env)


@pytest.mark.parametrize('mode',['preview','apply'])
@pytest.mark.parametrize('storage_migration',[False,True])
def test_actual_parent_scan_child_factory_script_and_independent_readback_use_only_metadata_authority(monkeypatch,tmp_path,mode,storage_migration):
    from app import production_flow as flow,production_source as source,receipt_hosted as hosted
    from app import receipt_confirmation_production as context,receipt_hosted_review as review,google_clients as clients,receipt_parent_recovery as recovery
    from app.receipt_hosted_writer import ReviewOnlyReceiptAuthority
    native,config,settings,_,_,_,runtime,ai,port,db,parent,entry=rig(monkeypatch)
    if storage_migration:
        from app.receipt_storage import SCHEMA
        config[s.STORAGE]=dict(schema=SCHEMA,before_native_sha256=sha256(native.payload).hexdigest(),approval_reference='Synthetic migration approval; never production')
    # A normal completed card update after preparing the fixed receipt/UI
    # approval must not require freezing all accounting progress during approval.
    parent.complete('receipts',dict(written=0),0)
    parent.begin('aupay_card','c'*32);parent.complete('aupay_card',dict(written=5),0)
    db.rows['取込データ'].extend([['synthetic-card-'+str(n)]+['']*11 for n in range(5)])
    env=dict(runtime.writer.authority.env,GITHUB_EVENT_NAME='workflow_dispatch',GITHUB_RUN_ATTEMPT='1',
        GITHUB_ACTOR='tmoriuchi1401-source',GITHUB_TRIGGERING_ACTOR='tmoriuchi1401-source',MANUAL_SCOPE='drive_receipts',MANUAL_MODE=mode,
        RECEIPT_CONFIRMATION_BINDING='synthetic-native-binding',RECEIPT_HOSTED_REVIEW_BINDING=json.dumps(config['before_binding']),
        GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(dict(review_only_plan=native.value['receipt_hosted_v1']['review_only_plan'],review_normal_cutover=config)),
        GEMINI_API_KEY='SYNTHETIC_NEVER_AI',GOOGLE_GMAIL_TOKEN_JSON='SYNTHETIC_NEVER_MAIL',BANK_AUDIT_KEY_JSON='SYNTHETIC_NEVER_BANK',
        AUPAY_CARD_RECURRING_AUTHORITY_JSON='SYNTHETIC_NEVER_CARD',GITHUB_STEP_SUMMARY='SYNTHETIC_PRIVATE')
    env.pop('RECEIPT_PARENT_ATTEMPT',None);env.pop('RECEIPT_REVIEW_ONLY_PARENT_SHA256',None)
    settings.validate=lambda **_:None;opened=[];source_reads=[]
    def open_context(current,apply):opened.append(apply);return settings,native,db,lambda *_:pytest.fail('original bytes')
    monkeypatch.setattr(context,'open_context',open_context)
    monkeypatch.setattr(hosted,'production_authority',lambda _,current:ReviewOnlyReceiptAuthority(current,parent))
    monkeypatch.setattr(review,'_open_port',lambda *_:(port,config['before_binding']))
    monkeypatch.setattr(review,'open_registration_observer',lambda *_a,**_kw:Observer(port))
    monkeypatch.setattr('app.sheets.SheetsReadPacer',lambda **_:Mock())
    monkeypatch.setattr(recovery,'financial_observation',lambda *_:dict(financial_sha256=digest(db.rows),financial_metadata_sha256='f'*64))
    monkeypatch.setattr(clients,'read_only_sheets_service',lambda:object())
    monkeypatch.setattr(source,'read_only_sheets_service',lambda:object())
    monkeypatch.setattr(source,'SheetsDB',lambda *_a,**_kw:SimpleNamespace(sid=native.spreadsheet_id,svc=object()))
    monkeypatch.setattr(source,'make_receipt_pipeline',lambda *_:pytest.fail('AI or ordinary financial factory'))
    port.normal_scope=lambda action,key,fid,payload:port.call(dict(action='normal_scope',command=dict(action=action,record_digest=key,file_id=fid,payload_sha256=payload)))
    port.normal_scope_status=lambda:port.call(dict(action='normal_scope_status'))
    class OwnerSession:
        def get(self,url,*,params,timeout,allow_redirects):
            assert url.endswith('/'+entry['source']['source_id']) and timeout==30 and allow_redirects is False
            source_reads.append(url)
            return SimpleNamespace(status_code=200,json=lambda:dict(id=entry['source']['source_id'],version=entry['source']['version'],
                sha256Checksum=entry['source']['sha256'],mimeType=entry['source']['mime_type'],trashed=False,
                parents=[config['before_binding']['folder_id']],owners=[dict(emailAddress=config['before_binding']['owner_email'])]))
    port.session=OwnerSession();real_run=flow.subprocess.run;seen=[]
    def child(command,**kw):
        if command[0]=='node':return real_run(command,**kw)
        assert command[2:]==['app.production_source','receipts',mode];current=kw['env'];seen.append(current)
        assert not set(current)&{'GEMINI_API_KEY','GOOGLE_GMAIL_TOKEN_JSON','BANK_AUDIT_KEY_JSON','AUPAY_CARD_RECURRING_AUTHORITY_JSON','GITHUB_STEP_SUMMARY'}
        assert current['GOOGLE_RECEIPT_OWNER_TOKEN_JSON']==env['GOOGLE_RECEIPT_OWNER_TOKEN_JSON']
        assert current['RECEIPT_REVIEW_ONLY_PARENT_SHA256']==sha256(parent.payload).hexdigest()
        with monkeypatch.context() as scope:
            for k,v in current.items():scope.setenv(k,str(v))
            result=source.receipts(settings,apply=mode=='apply')
        return SimpleNamespace(returncode=0,stdout=json.dumps(result),stderr='')
    monkeypatch.setattr(flow.subprocess,'run',child)
    before=deepcopy((native.value,db.rows,parent.value))
    result=flow.assemble(env,tmp_path,apply=mode=='apply',bank_apply=False,ledger=parent)['receipts']()
    assert result['written']==0 and len(seen)==1 and opened==[False,mode=='apply']
    assert (db.rows,parent.value)==before[1:] and db.calls==ai.analyze_receipt.call_count==0
    assert source_reads and all(r['phase']=='ready' for r in parent.value['sources'].values())
    if mode=='preview':assert native.value==before[0]
    else:assert s.completed(native.value)['config']==config and c.peers(native.value,storage_migration=config.get(s.STORAGE))==c.peers(before[0],storage_migration=config.get(s.STORAGE))


@pytest.mark.parametrize('apply',[False,True])
def test_missing_normal_configuration_never_falls_back_to_inbox_or_ai(monkeypatch,tmp_path,apply):
    from app import production_source as source
    path=tmp_path/'scan.json';path.write_text(json.dumps(dict(normal_operation=s.SCHEMA)))
    monkeypatch.setenv('RECEIPT_SCAN_PLAN',str(path));monkeypatch.delenv('GOOGLE_RECEIPT_OWNER_TOKEN_JSON',raising=False)
    monkeypatch.setattr(source,'SheetsDB',lambda *_a,**_kw:object());monkeypatch.setattr(source,'read_only_sheets_service',lambda:object())
    monkeypatch.setattr(source,'make_receipt_pipeline',lambda *_:pytest.fail('AI fallback'))
    with pytest.raises(ValueError,match='receipt_review_only_scan_invalid'):
        source.receipts(SimpleNamespace(spreadsheet_id='synthetic-financial',validate=lambda **_:None),apply=apply)


def test_missing_old_metadata_plan_is_rejected_before_financial_parent_begin(monkeypatch,tmp_path):
    from app import production_flow as flow
    _,config,_,_,_,_,_,_,_,_,parent,_=rig(monkeypatch)
    env=dict(GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(dict(review_normal_cutover=config)),
        GITHUB_EVENT_NAME='workflow_dispatch',MANUAL_SCOPE='drive_receipts',MANUAL_MODE='apply')
    before=deepcopy(parent.value)
    monkeypatch.setattr(flow,'invoke',lambda *_a,**_kw:pytest.fail('child launched'))
    with pytest.raises(StateError,match='metadata_authority_required'):
        flow.assemble(env,tmp_path,apply=True,bank_apply=False,ledger=parent)['receipts']()
    assert parent.value==before
