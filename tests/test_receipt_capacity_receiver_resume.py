"""Synthetic existing Script lifecycle; no real owner or production effects."""
from copy import deepcopy
from hashlib import sha256
import base64,gzip,json
from types import SimpleNamespace
from unittest.mock import Mock
import pytest
from app import receipt_capacity_receiver_resume as resume,receipt_stopped_parent_recovery as repair
from app import receipt_capacity_derived_steps as steps,receipt_capacity_financial_pause as pause
from app.page_receipt_model import digest
from app.drive_run_state import StateError
from app.receipt_reimport_production import ReimportStore
from test_receipt_stopped_parent_recovery import chained,completed,rig as parent_rig
from test_receipt_column_layout import ColumnScriptReview
from test_receipt_column_cutover import ScriptObserver


def packet(args,floor=101,mode='apply'):
    native=args['native'];reference=next(iter(native.value[repair.HISTORY]));archive=native.value[repair.HISTORY][reference]
    old=archive['record'];operation=native.value[steps.c.HISTORY][old['capacity_record_digest']]
    receiver=args['receiver']()
    result=dict(schema=resume.SCHEMA,approval_reference='Synthetic explicit receiver lifecycle; financial stays OFF',
        mode=mode,dispatch_floor=floor,**{k:old[k]for k in ('failed_run','failed_sha','failed_event','native_file_id','case_count')},
        before_native_sha256=sha256(native.payload).hexdigest(),operation_digest=digest(operation),
        record_digest=old['capacity_record_digest'],before_source_digest=operation['derived_steps']['current_source_digest'],
        parent_archive_reference=reference,parent_sha256=sha256(args['parent'].read()).hexdigest(),
        manifest_digest=digest(native.value['manifest']),receiver_status=receiver,receiver_sha256=digest(receiver),
        before_phase=operation['phase'],**args['observe']())
    result['evidence_reference']=digest(result)
    return result


def rig(completed,mode='apply',alternate_chunks=False,bank_chain=False):
    if bank_chain:
        original,t,transport,_=chained(completed,6)
        parent=SimpleNamespace(transport=transport,binding=original['binding'])
        observed=original['observe']()
        original['observe']=lambda:deepcopy(observed)
        original['verify_bank_runs']=Mock()
    else:
        original,t,parent,observed=parent_rig(completed)
    if alternate_chunks:
        from app import receipt_storage as storage
        wire=json.loads(t.payload)
        for chunk in wire[storage.MARKER]['archives']:
            raw=gzip.decompress(base64.b64decode(chunk['data_b64']))
            chunk['data_b64']=base64.b64encode(gzip.compress(raw,compresslevel=1,mtime=0)).decode()
        t.payload=storage.encoded(wire)
        original['native']=ReimportStore(t,original['native'].expected_digest,original['native'].spreadsheet_id)
        original['record']['native_sha256']=sha256(t.payload).hexdigest()
    port=ColumnScriptReview(100);port.state=deepcopy(completed[3]);port.flags=deepcopy(completed[4]);port.bootstrap_transport=t
    observer=ScriptObserver(port);plan=deepcopy(completed[5]);calls=[]
    observed['receiver_sha256']=digest(observer.registration_status(plan['cases'][0]['entry']['request_id']))
    original['record']['receiver_sha256']=observed['receiver_sha256']
    original['record']['evidence_reference']=digest({k:v for k,v in original['record'].items()if k!='evidence_reference'})
    repair.reconcile(**original)
    native=ReimportStore(t,original['native'].expected_digest,original['native'].spreadsheet_id)
    args=dict(native=native,parent=parent.transport,binding=parent.binding,guard=Mock(),
        observe=lambda:{k:observed[k]for k in resume.IMMUTABLE},
        receiver=lambda:observer.registration_status(plan['cases'][0]['entry']['request_id']),
        load_backup=completed[6]['load_backup'],verify=lambda p,on,stop:steps.c.independent_readback(observer,p,on,stop),
        apply=mode=='apply',before_send=Mock())
    def rpc(action):
        calls.append(action);current=args['native']
        return port.call(dict(action='column_cutover',command=dict(action='capacity_'+action,
            record_digest=args['record']['record_digest'],file_id=t.binding.file_id,payload_sha256=sha256(current.payload).hexdigest())))
    args['rpc']=rpc;args['record']=packet(args,mode=mode)
    return args,t,parent,port,calls


def test_preview_uses_no_new_fence_or_receiver_mutation(completed):
    args,t,parent,port,calls=rig(completed,'preview');before=(t.payload,parent.transport.read(),deepcopy(port.state['requests']))
    assert resume.operate(**args)['mode']=='preview'
    assert (t.payload,parent.transport.read(),port.state['requests'])==before
    assert t.writes==parent.transport.writes==1 and not calls
    args['before_send'].assert_not_called()


@pytest.mark.parametrize('bank_chain',[False,True])
def test_real_script_resume_keeps_financial_off_archive_and_same_packet_idempotence(completed,bank_chain):
    args,t,parent,port,calls=rig(completed,bank_chain=bank_chain);old_archive=deepcopy(args['native'].value[repair.HISTORY])
    result=resume.operate(**args)
    assert result['mode']=='receiver_resumed_financial_off'and result['Root_write_requests']==3
    assert result['receiver_RPC_requests']==2 and calls==['finish','resume']
    assert parent.transport.writes==1 and t.writes==4
    native=args['native'];assert native.value['receipt_hosted_v1']['financial_write_enabled']is False
    assert native.value[repair.HISTORY]==old_archive
    paused=native.value[pause.KEY][next(iter(native.value[pause.KEY]))]
    assert pause.restored_preimage(native.value,paused)==native.value[steps.c.HISTORY][args['record']['record_digest']]['readback']['postimage_digest']
    before=(t.writes,parent.transport.writes,len(calls));args['before_send'].reset_mock()
    assert resume.operate(**args)['mode']=='verified_read_only'
    assert (t.writes,parent.transport.writes,len(calls))==before
    args['before_send'].assert_not_called()


@pytest.mark.parametrize('action',['finish','resume'])
def test_lost_rpc_is_not_replayed_and_fresh_fence_observes_delivered_effect(completed,action):
    args,t,parent,port,calls=rig(completed);original=args['rpc']
    def lost(name):
        result=original(name)
        if name==action:raise OSError('synthetic lost final RPC response')
        return result
    args['rpc']=lost
    with pytest.raises(OSError):resume.operate(**args)
    before=(t.writes,parent.transport.writes,len(calls))
    with pytest.raises(StateError):resume.operate(**args)
    assert (t.writes,parent.transport.writes,len(calls))==before
    args.update(native=ReimportStore(t,args['native'].expected_digest,args['native'].spreadsheet_id),rpc=original,before_send=Mock())
    args['record']=packet(args,floor=102)
    result=resume.operate(**args)
    assert result['mode']=='receiver_resumed_financial_off'
    assert result['receiver_RPC_requests']==(1 if action=='finish'else 0)
    assert calls.count(action)==1 and parent.transport.writes==1


def test_unknown_first_root_write_and_new_dispatch_are_both_held(completed):
    args,t,parent,port,calls=rig(completed);before=t.payload;t.fail_before=True
    with pytest.raises(StateError):resume.operate(**args)
    assert t.payload==before and not calls and parent.transport.writes==1
    writes=t.writes;t.fail_before=False
    args['before_send']=Mock(side_effect=StateError('synthetic dispatch replay fence'))
    with pytest.raises(StateError):resume.operate(**args)
    assert t.writes==writes and not calls


@pytest.mark.parametrize('fault',['parent','Root','observation','guard','packet','owner_STOP'])
def test_changed_protected_state_or_authority_never_reaches_lifecycle_writes(completed,fault):
    args,t,parent,port,calls=rig(completed)
    if fault=='parent':parent.transport.payload+=b' '
    elif fault=='Root':t.payload+=b' '
    elif fault=='observation':args['observe']=lambda:{k:'0'*64 for k in resume.IMMUTABLE}
    elif fault=='guard':args['guard'].side_effect=StateError('synthetic authority denied')
    elif fault=='packet':args['record']['approval_reference']='Unbound changed instruction'
    else:
        original=args['receiver'];args['receiver']=lambda:dict(original(),stopped=False)
    with pytest.raises(StateError):resume.operate(**args)
    assert t.writes==parent.transport.writes==1 and not calls


def test_owner_stop_observation_after_finish_blocks_resume(completed):
    args,t,parent,port,calls=rig(completed);original=args['receiver']
    def receiver():
        current=original()
        if args['native'].value[steps.c.HISTORY][args['record']['record_digest']]['phase']=='restart_started':
            current=dict(current,stopped=True)
        return current
    args['receiver']=receiver
    with pytest.raises(StateError):resume.operate(**args)
    assert calls==['finish']and parent.transport.writes==1
    assert args['native'].value['receipt_hosted_v1']['financial_write_enabled']is False


def test_different_valid_hosted_compression_is_preserved_byte_for_byte(completed):
    from app import receipt_storage as storage
    args,t,parent,port,calls=rig(completed,alternate_chunks=True)
    before=json.loads(t.payload)[storage.MARKER]
    assert resume.operate(**args)['mode']=='receiver_resumed_financial_off'
    assert json.loads(t.payload)[storage.MARKER]==before
    assert resume.operate(**args)['mode']=='verified_read_only'
    assert parent.transport.writes==1 and calls==['finish','resume']


@pytest.mark.parametrize('fault',['scope','mode','competing_selector','authentication'])
def test_explicit_environment_entry_denies_before_google_context(monkeypatch,fault):
    from app import receipt_confirmation_production as context,receipt_parent_recovery as entry,aupay_card_window_preview as github
    record=dict(schema=resume.SCHEMA,mode='preview',failed_event='schedule')
    owner=dict(receipt_parent_reconciliation=record)
    if fault=='competing_selector':owner['review_column_cutover']={}
    env=dict(GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(owner),
        MANUAL_SCOPE='core'if fault=='scope'else'receipt_confirmation',MANUAL_MODE='apply'if fault=='mode'else'preview')
    monkeypatch.setattr(resume,'checked',lambda r:r)
    monkeypatch.setattr(context,'open_context',lambda *_:pytest.fail('Google context opened'))
    if fault=='authentication':
        monkeypatch.setattr(github,'GitHub',lambda _:object())
        monkeypatch.setattr(repair,'execution_guard',lambda *a,**k:(_ for _ in ()).throw(StateError('synthetic owner authentication denied')))
    with pytest.raises(StateError):entry._run_from_environment(env,apply=False)
