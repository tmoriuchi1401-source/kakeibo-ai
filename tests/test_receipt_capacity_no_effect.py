"""Unchanged failed capacity continuation: closure, never write replay."""
from copy import deepcopy
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import Mock
import json
import pytest
from app import receipt_capacity_no_effect as n,receipt_review_capacity_cutover as c
from app import receipt_review_capacity_recovery as recovery,receipt_capacity_financial_pause as pause
from app.receipt_hosted import ReceiptOwner
from app.drive_run_state import StateError
from test_receipt_capacity_recovery import started


def rig(monkeypatch):
    native,config,old,original,db,parent,ai=started(monkeypatch)
    key=c.digest(config);whole=deepcopy(native.value)
    whole[c.HISTORY][key]['recovery']=dict(schema=recovery.SCHEMA,phase='started',approval=old,
        before_operation=deepcopy(original),no_effect_readback=dict(record_digest=key,no_effect_verified=True,
            cases=original['cases'],financial_write_count=0))
    c.save(native,whole)
    approval=dict(schema=n.SCHEMA,record_digest=key,operation_digest=c.digest(whole[c.HISTORY][key]),
        before_native_sha256=sha256(native.payload).hexdigest(),failed_run_id='123456790',
        approval_reference='Synthetic independent unchanged-preimage reconciliation')
    flags=dict(enabled=False,stopped=True)
    observation=dict(financial_sha256='a'*64,registry_sha256=old['registry_sha256'])
    calls=[]
    def rpc(action,record,file_id,payload):
        calls.append(action)
        assert record==key and file_id==config['native_file_id'] and payload==sha256(native.payload).hexdigest()
        assert native.value[c.HISTORY][key]==whole[c.HISTORY][key]
        if action=='capacity_no_effect_finish':
            assert native.value[n.HISTORY][key]['phase']=='started'
            flags['stopped']=False
            return dict(record_digest=key,no_effect_verified=True,financial_write_count=0)
        assert action=='capacity_no_effect_resume'and native.value[n.HISTORY][key]['phase']=='verified'
        flags['enabled']=True
        return dict(record_digest=key,receiver_resumed=True,financial_write_count=0)
    args=dict(guard=Mock(),observe=lambda:deepcopy(observation),
        verify_preimage=lambda:n.proof(config,original['cases']),
        status=lambda enabled,stopped:flags==dict(enabled=enabled,stopped=stopped),
        port=SimpleNamespace(cutover_columns=rpc),apply=True)
    return native,config,approval,args,calls,db,parent,ai,deepcopy(whole[c.HISTORY][key])


@pytest.mark.parametrize('apply',[False,True])
def test_closes_only_positive_full_preimage_and_preserves_every_failed_intent(monkeypatch,apply):
    native,config,approval,args,calls,db,parent,ai,operation=rig(monkeypatch)
    before=deepcopy(native.value);other=(deepcopy(db.rows),parent.payload)
    with pytest.raises(StateError):ReceiptOwner(native).read()
    assert n.reconcile(native,config,approval,**dict(args,apply=apply))['written']==0
    assert native.value[c.HISTORY][c.digest(config)]==operation
    if apply:
        assert n.resolved(native.value,c.digest(config),operation)
        ReceiptOwner(native).read()
        assert calls==['capacity_no_effect_finish','capacity_no_effect_resume']
        restored=deepcopy(native.value);restored.pop(n.HISTORY);assert restored==before
        with pytest.raises(StateError):n.reconcile(native,config,approval,**args)
    else:assert native.value==before and calls==[]
    assert (db.rows,parent.payload)==other and db.calls==ai.analyze_receipt.call_count==0


def test_first_failed_attempt_also_closes_without_replay(monkeypatch):
    native,config,approval,args,calls,*_=rig(monkeypatch);key=c.digest(config)
    whole=deepcopy(native.value);whole[c.HISTORY][key].pop('recovery');c.save(native,whole)
    operation=deepcopy(whole[c.HISTORY][key]);approval.update(operation_digest=c.digest(operation),
        before_native_sha256=sha256(native.payload).hexdigest())
    def rpc(action,*unused):
        calls.append(action)
        return dict(record_digest=key,financial_write_count=0,
            **({'no_effect_verified':True}if action.endswith('_finish')else{'receiver_resumed':True}))
    args.update(port=SimpleNamespace(cutover_columns=rpc),status=lambda *_:True)
    assert n.reconcile(native,config,approval,**args)['written']==0
    assert native.value[c.HISTORY][key]==operation and n.resolved(native.value,key,operation)
    ReceiptOwner(native).read()


@pytest.mark.parametrize('fault',['input','catalog','history','registry','finance','source','root','approval','receiver'])
def test_drift_never_recovers_receiver_or_changes_root(monkeypatch,fault):
    native,config,approval,args,calls,*_=rig(monkeypatch)
    if fault in {'input','catalog','history'}:
        args['verify_preimage']=lambda:dict(n.proof(config,1),verified=False)
    elif fault in {'registry','finance','source'}:
        observation=args['observe']();observation[{'registry':'registry_sha256','finance':'financial_sha256','source':'sources'}[fault]]='0'*64
        args['observe']=lambda:observation
    elif fault=='root':
        whole=deepcopy(native.value);whole['unexpected_old_fence_drift']=True;c.save(native,whole)
        approval['before_native_sha256']=sha256(native.payload).hexdigest()
    elif fault=='approval':approval['operation_digest']='0'*64
    else:args['status']=lambda *_:False
    before=deepcopy((native.value,native.payload))
    with pytest.raises(StateError):n.reconcile(native,config,approval,**args)
    assert (native.value,native.payload)==before and calls==[]


def test_lost_resume_never_replays_and_does_not_resolve_started_fence(monkeypatch):
    native,config,approval,args,calls,*_=rig(monkeypatch)
    original=args['port'].cutover_columns
    def rpc(action,*rest):
        if action.endswith('_resume'):raise TimeoutError('synthetic uncertain transport')
        return original(action,*rest)
    args['port']=SimpleNamespace(cutover_columns=rpc)
    with pytest.raises(TimeoutError):n.reconcile(native,config,approval,**args)
    assert native.value[n.HISTORY][c.digest(config)]['phase']=='verified'
    assert not n.resolved(native.value,c.digest(config),native.value[c.HISTORY][c.digest(config)])
    with pytest.raises(StateError):ReceiptOwner(native).read()
    with pytest.raises(StateError):n.reconcile(native,config,approval,**args)
    assert calls==['capacity_no_effect_finish']


def test_no_effect_proof_allows_prior_on_restoration_only_with_exact_pre_pause_root(monkeypatch):
    native,config,approval,args,*_=rig(monkeypatch)
    n.reconcile(native,config,approval,**args)
    paused=next(iter(native.value[pause.KEY].values()))
    assert pause.restored_preimage(native.value,paused)==paused['record']['observations']['capacity_ui_sha256']
    assert pause.is_original_layout(native.value,config)
    whole=deepcopy(native.value);whole['unexpected_root_delta']=True
    with pytest.raises(StateError):pause.restored_preimage(whole,paused)


def test_selection_conflicts_and_forged_orphan_proof_fail_closed(monkeypatch):
    native,config,approval,args,*_=rig(monkeypatch)
    assert n.selection({},config)is None
    assert n.selection(dict(GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps({n.KEY:approval})),config)==approval
    for key in (recovery.KEY,'review_pdf_draft_refresh','review_column_restore','review_column_no_effect'):
        with pytest.raises(StateError):n.selection(dict(GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps({n.KEY:approval,key:{}})),config)
    whole=deepcopy(native.value);whole[n.HISTORY]={'orphan':dict(phase='complete')};c.save(native,whole)
    with pytest.raises(StateError):ReceiptOwner(native).read()


@pytest.mark.parametrize('mode',['preview','apply'])
def test_existing_scan_entry_selects_metadata_only_and_preserves_root(monkeypatch,tmp_path,mode):
    from app import receipt_review_column_cutover as operator,receipt_confirmation_production as context
    native,config,approval,*_=rig(monkeypatch);target=tmp_path/'scan.json'
    env=dict(GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(dict(review_column_cutover=config,**{n.KEY:approval})),
        GITHUB_EVENT_NAME='workflow_dispatch',GITHUB_RUN_ATTEMPT='1',GITHUB_REPOSITORY='owner/repo',
        GITHUB_ACTOR='owner',GITHUB_TRIGGERING_ACTOR='owner',MANUAL_SCOPE='drive_receipts',MANUAL_MODE=mode,
        RECEIPT_HOSTED_REVIEW_BINDING='synthetic-existing-binding',RECEIPT_REVIEW_ONLY_PARENT_SHA256='a'*64,
        RECEIPT_SCAN_PLAN=str(target))
    monkeypatch.setattr(context,'open_context',lambda current,apply:(None,native,None,None)
        if current is env and apply is False else pytest.fail('unexpected native writer'))
    before=deepcopy((native.value,native.payload))
    assert operator.prepare_scan(env)['written']==0
    assert json.loads(target.read_text())==dict(sources=[],multipage_sources=[],hosted_receipts=True,review_only=True)
    assert (native.value,native.payload)==before


@pytest.mark.parametrize('fault',[None,'verify','input_note','catalog','proof','backup','other_STOP'])
def test_actual_script_keeps_capacity_stop_for_changed_preimage_or_unbound_proof(monkeypatch,fault):
    from test_receipt_capacity_script_cutover import setup
    native,config,args,calls,port,observer,plan,db,parent,ai=setup(monkeypatch)
    key=c.digest(config);whole=deepcopy(native.value);whole['receipt_hosted_v1'].pop('review_only_plan',None)
    base=dict(schema=c.SCHEMA,phase='started',config=config,native_before_sha256='a'*64,
        unrelated_before_sha256=c.digest(dict(financial_sha256='a'*64)),cases=len(plan['cases']))
    old=dict(schema=recovery.SCHEMA,record_digest=key,operation_digest=c.digest(base),before_native_sha256='b'*64,
        before_root_digest='c'*64,failed_run_id='123456789',approval_reference='Synthetic old attempt',
        registry_sha256='d'*64,peer_sha256='e'*64,unrelated_sha256=base['unrelated_before_sha256'])
    operation=dict(base,recovery=dict(schema=recovery.SCHEMA,phase='started',approval=old,before_operation=base,
        no_effect_readback=dict(record_digest=key,no_effect_verified=True,cases=base['cases'],financial_write_count=0)))
    approval=dict(schema=n.SCHEMA,record_digest=key,operation_digest=c.digest(operation),before_native_sha256='f'*64,
        failed_run_id='123456790',approval_reference='Synthetic independently checked closure')
    unrelated=dict(financial_sha256='a'*64,registry_sha256='d'*64)
    record=dict(schema=n.SCHEMA,phase='started',approval=approval,operation_digest=c.digest(operation),
        preimage_readback=n.proof(config,base['cases']),unrelated_before=unrelated,
        unrelated_sha256=c.digest(unrelated),receiver_readback={})
    whole.setdefault(c.HISTORY,{})[key]=operation;whole[n.HISTORY]={key:record}
    paused=dict(schema=pause.SCHEMA,capacity_configuration=config,financial_write_enabled=False,
        native_file_id=config['native_file_id'],observations=dict(registry_sha256='d'*64,peer_sha256='e'*64))
    whole[pause.KEY]={c.digest(paused):dict(schema=pause.SCHEMA,phase='paused',record=paused)}
    if fault=='verify':whole.pop(n.HISTORY)
    if fault=='proof':record['approval']['operation_digest']='0'*64
    c.save(native,whole)
    props=port.state['properties'];runtime=json.loads(props['RECEIPT_REVIEW_CONFIG_JSON']);runtime['enabled']=False
    props['RECEIPT_REVIEW_CONFIG_JSON']=json.dumps(runtime);props['RECEIPT_REVIEW_REGISTER_ENABLED']='false'
    props['RECEIPT_REVIEW_STOPPED']='capacity:'+key
    if fault=='input_note':port.state['column_cells'].setdefault('10:2',{})['note']='New unsent owner input'
    elif fault=='catalog':port.state['cases'][1][0]='Unbound different case'
    elif fault=='backup':port.flags['drive_metadata_by_id'][config['backup']['file_id']]['version']='2'
    elif fault=='other_STOP':props['RECEIPT_REVIEW_STOPPED']='Another independent STOP'
    before=deepcopy(port.state)
    if fault in (None,'verify'):
        action='capacity_no_effect_verify'if fault=='verify'else'capacity_no_effect_finish'
        result=port.cutover_columns(action,key,config['native_file_id'],sha256(native.payload).hexdigest())
        expected=dict(record_digest=key,no_effect_verified=True,financial_write_count=0)
        if fault=='verify':expected['cases']=len(plan['cases']);assert port.state==before
        else:
            expected_state=deepcopy(before);expected_state['properties'].pop('RECEIPT_REVIEW_STOPPED')
            assert port.state==expected_state
        assert result==expected and port.last_reply['writes']==0 and port.last_reply['batches']==[]
        return
    with pytest.raises(StateError):port.cutover_columns('capacity_no_effect_finish',key,config['native_file_id'],sha256(native.payload).hexdigest())
    assert port.state==before
    assert port.last_reply['writes']==0 and port.last_reply['batches']==[]
    assert db.calls==ai.analyze_receipt.call_count==0
