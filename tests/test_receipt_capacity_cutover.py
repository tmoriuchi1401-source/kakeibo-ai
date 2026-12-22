from copy import deepcopy
from hashlib import sha256
from types import SimpleNamespace
import pytest
from app import receipt_review_capacity_cutover as c,receipt_review_capacity_migration as migration
from app.receipt_hosted import ReceiptOwner
from app.drive_run_state import StateError
from test_receipt_capacity_migration import fixture
from test_receipt_capacity_backup import encoded
from test_receipt_column_cutover import rig as old_rig


def test_capacity_configuration_uses_existing_operator_selection_without_intercepting_schedule(monkeypatch):
    import json
    from app import receipt_review_column_cutover as operator
    _,config,_,_,_,_,_,_,_,_,_=rig(monkeypatch)
    env=dict(GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(dict(review_column_cutover=config)),
        GITHUB_EVENT_NAME='schedule',MANUAL_SCOPE='core',MANUAL_MODE='apply')
    assert operator.configuration(env)==config and operator.selected_configuration(env) is None
    env.update(GITHUB_EVENT_NAME='workflow_dispatch',MANUAL_SCOPE='drive_receipts',MANUAL_MODE='preview',
        GITHUB_RUN_ATTEMPT='1',GITHUB_ACTOR='owner',GITHUB_TRIGGERING_ACTOR='owner',GITHUB_REPOSITORY='owner/repo',
        RECEIPT_HOSTED_REVIEW_BINDING='bound')
    assert operator.selected_configuration(env)==config
    operator.execution_request(env,config)
    env['GITHUB_RUN_ATTEMPT']='2'
    with pytest.raises(StateError):operator.execution_request(env,config)


@pytest.mark.parametrize('mode,apply',[('preview',True),('apply',False)])
def test_capacity_mode_mismatch_cannot_create_owner_or_context(monkeypatch,mode,apply):
    import json
    from app import receipt_review_column_cutover as operator,receipt_confirmation_production as context,receipt_hosted as hosted
    _,config,_,_,_,_,_,_,_,_,_=rig(monkeypatch)
    env=dict(GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(dict(review_column_cutover=config)),
        GITHUB_EVENT_NAME='workflow_dispatch',GITHUB_RUN_ATTEMPT='1',GITHUB_ACTOR='owner',GITHUB_TRIGGERING_ACTOR='owner',
        GITHUB_REPOSITORY='owner/repo',MANUAL_SCOPE='drive_receipts',MANUAL_MODE=mode,RECEIPT_HOSTED_REVIEW_BINDING='bound')
    monkeypatch.setattr(context,'open_context',lambda *_:pytest.fail('context created'))
    monkeypatch.setattr(hosted,'production_authority',lambda *_:pytest.fail('authority created'))
    with pytest.raises(StateError):operator.run_from_environment(object(),env,apply=apply)


def test_capacity_scan_uses_existing_review_only_plan_and_never_starts_normal_intake(monkeypatch,tmp_path):
    import json
    from app import receipt_review_column_cutover as operator,receipt_confirmation_production as context
    native,config,_,calls,_,_,db,parent,ai,_,_=rig(monkeypatch)
    scan=tmp_path/'scan.json'
    env=dict(GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(dict(review_column_cutover=config)),
        GITHUB_EVENT_NAME='workflow_dispatch',GITHUB_RUN_ATTEMPT='1',GITHUB_ACTOR='owner',GITHUB_TRIGGERING_ACTOR='owner',
        GITHUB_REPOSITORY='owner/repo',MANUAL_SCOPE='drive_receipts',MANUAL_MODE='preview',RECEIPT_HOSTED_REVIEW_BINDING='bound',
        RECEIPT_REVIEW_ONLY_PARENT_SHA256='a'*64,RECEIPT_SCAN_PLAN=str(scan))
    def read_only(current,apply):
        assert current is env and apply is False
        return object(),native,db,lambda *_:pytest.fail('original download')
    monkeypatch.setattr(context,'open_context',read_only)
    before=deepcopy((native.value,db.rows,parent.value))
    assert operator.prepare_scan(env)['written']==0
    assert json.loads(scan.read_text())==dict(sources=[],multipage_sources=[],hosted_receipts=True,review_only=True)
    assert (native.value,db.rows,parent.value)==before and not calls and db.calls==ai.analyze_receipt.call_count==0


def rig(monkeypatch,*,managed=True):
    native,_,old,_,_,_,runtime,db,parent,ai,_=old_rig(monkeypatch)
    from app.receipt_reimport_production import ReimportStore,encoded as encode_native
    from test_receipt_reimport_production import MemoryTransport
    value=deepcopy(native.value);value['manifest']['owner_email']='owner@example.invalid'
    binding=native.transport.binding
    native=ReimportStore(MemoryTransport(encode_native(value)),c.digest(value['manifest']),native.spreadsheet_id)
    native.transport.binding=binding
    args=list(fixture(42));before=args[0];before.update(spreadsheet_id='synthetic-review-book',sheet_metadata={},
        row_metadata=[{}for _ in before['cells']],column_metadata=[{},{}])
    plan=migration.prepare(*args)
    archive=dict(schema='receipt-review-capacity-backup-v1',source=c.source_guard(before),catalog_rows=args[2],request_rows=args[3],
        record=dict(captured_at='2026-01-01T00:00:00Z',source_digest=c.digest(c.source_guard(before)),
            catalog_digest=c.digest(args[2]),requests_digest=c.digest(args[3]),new_uuids=0,financial_write_count=0))
    _,ref=encoded(archive);ref['owner_email']=native.value['manifest']['owner_email']
    config=c.configuration(plan,ref,'Synthetic explicit capacity maintenance',native.transport.binding.file_id,
        owner_quiescence_confirmed=True,receiver_lifecycle='pause_and_resume'if managed else'already_off')
    calls=[];flags=[managed,False];fault={};proof=dict(verified=True,cases=1,new_uuids=0,financial_write_count=0)
    def invoke(action,key,file_id,payload):
        calls.append(action);record=native.value[c.HISTORY][key]
        assert file_id==native.transport.binding.file_id and payload==sha256(native.payload).hexdigest()
        assert record['config']==config and record['schema']==c.SCHEMA and 'archive_packed'not in record
        assert record['phase']=={'capacity_pause':'started','capacity_apply':'started','capacity_finish':'verified','capacity_resume':'restart_started'}[action]
        if fault.get('before')==action:raise TimeoutError('Synthetic pre-delivery failure')
        if action=='capacity_pause':flags[:]=[False,False];answer=dict(receiver_paused=True)
        elif action=='capacity_apply':flags[:]=[False,True];answer=dict(cases=1)
        elif action=='capacity_finish':flags[:]=[False,False];answer=dict(verified=True)
        else:flags[:]=[True,False];answer=dict(receiver_resumed=True)
        if fault.get('after')==action:raise TimeoutError('Synthetic lost response')
        return dict(record_digest=key,financial_write_count=0,**answer)
    def verify(plan,enabled,stopped):
        assert flags==[enabled,stopped]
        if fault.get('readback'):raise StateError('Synthetic independent readback mismatch')
        return deepcopy(proof)
    callbacks=dict(load_backup=lambda _:deepcopy(archive),capture=lambda:deepcopy(plan),observe=old['observe'],guard=old['guard'],
        port=SimpleNamespace(cutover_columns=invoke),verify=verify,status=lambda enabled,stopped:flags==[enabled,stopped],apply=True)
    return native,config,callbacks,calls,fault,runtime,db,parent,ai,plan,archive


@pytest.mark.parametrize('managed',[False,True])
def test_existing_native_journal_archives_only_backup_pin_and_completes_without_financial_effects(monkeypatch,managed):
    native,config,args,calls,_,_,db,parent,ai,_,_=rig(monkeypatch,managed=managed)
    before=deepcopy((native.value,db.rows,parent.value))
    assert c.cutover(native,config,**dict(args,apply=False))['written']==0
    assert not calls and (native.value,db.rows,parent.value)==before
    assert c.cutover(native,config,**args)['written']==0
    expected=['capacity_pause','capacity_apply','capacity_finish','capacity_resume']if managed else['capacity_apply','capacity_finish']
    assert calls==expected and native.value[c.HISTORY][c.digest(config)]['phase']=='complete'
    assert {k:v for k,v in native.value.items()if k!=c.HISTORY}==before[0]
    assert ReceiptOwner(native).read()==before[0]['receipt_hosted_v1']
    assert (db.rows,parent.value)==before[1:]and db.calls==ai.analyze_receipt.call_count==0
    with pytest.raises(StateError):c.cutover(native,config,**args)
    assert calls==expected


@pytest.mark.parametrize('action',['capacity_pause','capacity_apply','capacity_finish','capacity_resume'])
@pytest.mark.parametrize('when',['before','after'])
def test_unknown_delivery_retains_existing_global_fence_and_never_resends(monkeypatch,action,when):
    native,config,args,calls,fault,_,db,parent,ai,_,_=rig(monkeypatch)
    before=deepcopy((db.rows,parent.value));fault[when]=action
    with pytest.raises(TimeoutError):c.cutover(native,config,**args)
    assert native.value[c.HISTORY][c.digest(config)]['phase']!='complete'
    with pytest.raises(StateError,match='unknown_no_retry'):ReceiptOwner(native).read()
    old=deepcopy(calls)
    with pytest.raises(StateError):c.cutover(native,config,**args)
    assert calls==old and (db.rows,parent.value)==before and db.calls==ai.analyze_receipt.call_count==0


@pytest.mark.parametrize('fault',['preimage','catalog','history','uuid','quiescence','native','source_layout','backup_owner'])
def test_changed_input_history_identity_or_approval_stops_before_any_rpc_or_native_save(monkeypatch,fault):
    native,config,args,calls,_,_,_,_,_,plan,archive=rig(monkeypatch);before=deepcopy(native.value)
    if fault=='preimage':plan['before']['cells'][9][1]['note']='New unsent owner note'
    elif fault=='catalog':archive['catalog_rows'].append(['new history'])
    elif fault=='history':archive['request_rows'].append(['new request'])
    elif fault=='uuid':plan['cases'][0]['logical'][93]='new-request-uuid'
    elif fault=='quiescence':config['owner_quiescence_confirmed']=False
    elif fault=='native':config['native_file_id']='different-native-file'
    elif fault=='source_layout':config['source_layout']='0'*64
    else:config['backup']['owner_email']='different@example.invalid'
    with pytest.raises((StateError,ValueError)):c.cutover(native,config,**args)
    assert not calls and native.value==before


def test_independent_readback_failure_does_not_finish_or_enable_receiver(monkeypatch):
    native,config,args,calls,fault,_,_,_,_,_,_=rig(monkeypatch);fault['readback']=True
    with pytest.raises(StateError):c.cutover(native,config,**args)
    assert calls==['capacity_pause','capacity_apply']
    assert native.value[c.HISTORY][c.digest(config)]['phase']=='started'
    with pytest.raises(StateError,match='unknown_no_retry'):ReceiptOwner(native).read()


def test_backup_rebuilds_same_script_input_binding_without_losing_integral_quantities_or_derived_formulas(monkeypatch):
    from test_receipt_hosted_connection import script
    native,config,args,_,_,_,_,_,_,plan,archive=rig(monkeypatch)
    # Formula results are transient; retained formulas and owner inputs are the
    # restorable preimage. They cannot become fresh registration authority.
    reply=script([dict(action='capacity_archive_plan',archive=archive,spreadsheet_id=config['spreadsheet_id'])])
    assert reply['errors']==[] and reply['writes']==0
    answer=reply['outputs'][0]
    assert answer['requests']==plan['requests']and answer['cases_digest']==c.cases_digest(plan)
    before=c.cases_digest(plan);changed=deepcopy(plan);changed['cases'][0]['logical'][4:7]=[99999,-99999,'Transient display']
    assert c.cases_digest(changed)==before
    changed['cases'][0]['logical'][7]='Changed unsent note'
    assert c.cases_digest(changed)!=before
