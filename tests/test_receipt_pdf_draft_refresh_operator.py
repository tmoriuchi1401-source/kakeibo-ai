"""Existing CAS Root with synthetic metadata delivery/readback only."""
from copy import deepcopy
from types import SimpleNamespace
import pytest
from app import receipt_pdf_draft_refresh as p,receipt_pdf_draft_refresh_operator as operator
from app import receipt_review_capacity_cutover as capacity
from app.receipt_hosted import ReceiptOwner
from app.drive_run_state import StateError
from test_receipt_pdf_draft_refresh import rig as pdf_rig
from test_receipt_capacity_cutover import rig as capacity_rig


def test_completed_capacity_refresh_scan_uses_existing_metadata_owner_without_intake(monkeypatch,tmp_path):
    import json
    from app import receipt_review_column_cutover as cutover,receipt_confirmation_production as context
    native,batch,args,calls,*_=rig(monkeypatch)
    config=batch['config'];scan=tmp_path/'scan.json'
    env=dict(GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(dict(review_column_cutover=config,review_column_refresh=batch['selection'])),
        GITHUB_EVENT_NAME='workflow_dispatch',GITHUB_RUN_ATTEMPT='1',GITHUB_ACTOR='owner',GITHUB_TRIGGERING_ACTOR='owner',
        GITHUB_REPOSITORY='owner/repo',MANUAL_SCOPE='drive_receipts',MANUAL_MODE='preview',RECEIPT_HOSTED_REVIEW_BINDING='bound',
        RECEIPT_REVIEW_ONLY_PARENT_SHA256='a'*64,RECEIPT_SCAN_PLAN=str(scan))
    monkeypatch.setattr(context,'open_context',lambda *_:(None,native,None,None))
    before=deepcopy(native.value)
    assert cutover.prepare_scan(env)['written']==0
    assert json.loads(scan.read_text())==dict(sources=[],multipage_sources=[],hosted_receipts=True,review_only=True)
    assert native.value==before and not calls
    env['GITHUB_EVENT_NAME']='schedule'
    assert cutover.selected_configuration(env)is None


def rig(monkeypatch,*,managed=True,fault=None):
    service,entry,request,observation,db=pdf_rig(monkeypatch)
    plan=p.prepare(service,entry,request,observation,capacity=100)
    native,config,args,*_=capacity_rig(monkeypatch)
    check=args['verify'];args['verify']=lambda *a:dict(check(*a),postimage_digest='c'*64)
    capacity.cutover(native,config,**args)
    whole=deepcopy(native.value);whole['receipt_hosted_v1']['requests'][entry['request_id']]=request;native.save(whole)
    selected=dict(record_digest=p.digest(config),approval_reference='synthetic active quiescence',owner_quiescence_confirmed=True,
        receiver_lifecycle='pause_and_resume'if managed else'already_off')
    batch=p.bundle([plan],config,selected,catalog_rows=[['catalog header'],p.case_row(entry)],request_rows=[['history header']],source_digest='a'*64)
    flags=[managed,False];ui=['old'];calls=[];protected={'financial':'unchanged','originals':'unchanged'}
    proof=dict(verified=True,postimage_digest='b'*64,catalog_digest=batch['catalog_digest'],requests_digest=batch['requests_digest'])
    def rpc(action,key,file_id,payload):
        calls.append(action);assert key==batch['digest']and payload==operator.sha256(native.payload).hexdigest()
        record=native.value[capacity.HISTORY][key]
        assert record['phase']=={'capacity_refresh_pause':'started','capacity_refresh_apply':'started',
            'capacity_refresh_finish':'verified','capacity_refresh_resume':'restart_started'}[action]
        if fault=='before_apply'and action=='capacity_refresh_apply':raise TimeoutError('Synthetic unknown delivery')
        if action.endswith('_pause'):flags[:]=[False,False];answer=dict(receiver_paused=True)
        elif action.endswith('_apply'):
            assert native.value['receipt_hosted_v1']['requests'][entry['request_id']]==request
            flags[:]=[False,True];ui[0]='new';answer=dict(cases=1)
            if fault=='financial':protected['financial']='changed'
            if fault=='after_apply':raise TimeoutError('Synthetic lost acknowledgement')
        elif action.endswith('_finish'):
            assert native.value['receipt_hosted_v1']['requests'][entry['request_id']]==plan['request']
            flags[:]=[False,False];answer=dict(verified=True)
        else:
            flags[:]=[True,False];answer=dict(receiver_resumed=True)
            if fault=='after_resume':raise TimeoutError('Synthetic lost resume acknowledgement')
        return dict(record_digest=key,financial_write_count=0,**answer)
    def verify(batch,on,stopped):
        if ui[0]!='new'or flags!=[on,stopped]or fault=='readback':raise StateError('synthetic_refresh_readback_changed')
        return deepcopy(proof)
    callbacks=dict(capture=lambda:'a'*64,observe=lambda:deepcopy(protected),guard=lambda:None,
        port=SimpleNamespace(cutover_columns=rpc),verify=verify,status=lambda on,stopped:flags==[on,stopped],apply=True)
    return native,batch,callbacks,calls,entry,request,plan,db


@pytest.mark.parametrize('managed',[False,True])
def test_metadata_once_keeps_old_history_and_same_uuid_without_financial_changes(monkeypatch,managed):
    native,batch,args,calls,entry,request,plan,db=rig(monkeypatch,managed=managed)
    before=deepcopy(native.value);result=operator.run(native,batch,**args)
    assert result['written']==0 and result['review_rows']==1 and not db.writes
    current=native.value[capacity.HISTORY][batch['digest']]
    assert current['phase']=='complete'and operator.plans(current['batch'])[0]['before_entry']==entry
    assert native.value['receipt_hosted_v1']['requests'][entry['request_id']]==plan['request']
    assert operator.unrelated(native.value,batch['digest'],[plan])==operator.unrelated(before,batch['digest'],[plan])
    assert calls==(['capacity_refresh_pause']if managed else[])+['capacity_refresh_apply','capacity_refresh_finish']+(['capacity_refresh_resume']if managed else[])
    ReceiptOwner(native).read()
    saved=deepcopy((native.value,calls))
    with pytest.raises(StateError):operator.run(native,batch,**args)
    assert (native.value,calls)==saved


def test_dryrun_has_no_native_intent_script_or_financial_effect(monkeypatch):
    native,batch,args,calls,*_=rig(monkeypatch)
    before=deepcopy(native.value);answer=operator.run(native,batch,**dict(args,apply=False))
    assert answer['review_rows']==answer['written']==0 and native.value==before and not calls


def test_lost_apply_response_recovers_only_complete_postimage_without_repeating_write(monkeypatch):
    native,batch,args,calls,*_=rig(monkeypatch,fault='after_apply')
    assert operator.run(native,batch,**args)['review_rows']==1
    record=native.value[capacity.HISTORY][batch['digest']]
    assert record['apply_delivery']=='reconciled_exact_readback'and record['apply_error_type']=='TimeoutError'
    assert calls.count('capacity_refresh_apply')==1 and record['phase']=='complete'


@pytest.mark.parametrize('fault',['before_apply','readback','financial','after_resume'])
def test_incomplete_delivery_or_changed_protected_data_retains_native_fence_without_resend(monkeypatch,fault):
    native,batch,args,calls,*_=rig(monkeypatch,fault=fault)
    with pytest.raises((StateError,TimeoutError)):operator.run(native,batch,**args)
    assert native.value[capacity.HISTORY][batch['digest']]['phase']!='complete'
    with pytest.raises(StateError,match='unknown_no_retry'):ReceiptOwner(native).read()
    before=deepcopy((native.value,calls))
    with pytest.raises(StateError):operator.run(native,batch,**args)
    assert (native.value,calls)==before and calls.count('capacity_refresh_apply')==1


def test_existing_root_capacity_limit_stops_before_native_or_script_effect(monkeypatch):
    native,batch,args,calls,*_=rig(monkeypatch);before=deepcopy(native.value)
    monkeypatch.setattr('app.receipt_storage.MAX_TEXT_UNITS',1)
    with pytest.raises(StateError):operator.run(native,batch,**args)
    assert native.value==before and not calls
