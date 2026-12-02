"""Actual failed Script -> unchanged legacy proof -> append-only operator closure."""
from copy import deepcopy
import json

import pytest

from app import receipt_review_column_cutover as c,receipt_review_column_reconciliation as r
from app.drive_run_state import StateError
from app.receipt_hosted import ReceiptOwner
from test_receipt_column_cutover import script_fixture,ScriptObserver


def failed(monkeypatch):
    runtime,native,config,original,archive,port,db,parent,ai=script_fixture(monkeypatch)
    config['receiver_lifecycle']='pause_and_resume'
    receiver=json.loads(port.state['properties']['RECEIPT_REVIEW_CONFIG_JSON']);receiver['enabled']=True
    port.state['properties'].update(RECEIPT_REVIEW_CONFIG_JSON=json.dumps(receiver),RECEIPT_REVIEW_REGISTER_ENABLED='true')
    unrelated=dict(financial_sha256='a'*64,financial_metadata_sha256='c'*64,originals='b'*64)
    observer=ScriptObserver(port)
    def pause(key,payload):
        port.cutover_columns('pause',key,config['native_file_id'],payload);return True
    def resume(*_):pytest.fail('failed cutover must not resume')
    port.flags['batch_rejection']=dict(http=400,body=json.dumps(dict(error=dict(status='INVALID_ARGUMENT',message='Synthetic rejection'))))
    with pytest.raises(StateError,match='review_write_unknown'):
        c.cutover(native,config,capture=lambda:deepcopy(original),observe=lambda:deepcopy(unrelated),guard=runtime.writer.authority.check,
            port=port,verify=lambda *_:pytest.fail('no new UI'),apply=True,pause=pause,resume=resume)
    port.flags.clear();key=c.digest(config);operation=deepcopy(native.value[c.HISTORY][key])
    approval=dict(schema=r.SCHEMA,record_digest=key,operation_digest=c.digest(operation),failed_run_id='1234',approval_reference='Synthetic explicit no-effect closure approval')
    def status(enabled,stopped):
        value=observer.registration_status(archive['cases'][0]['entry']['request_id'])
        return value['registration_enabled'] is enabled and value['backend_enabled'] is enabled and value['stopped'] is stopped
    args=dict(guard=runtime.writer.authority.check,observe=lambda:deepcopy(unrelated),
        verify_legacy=lambda a:c.legacy_readback(observer,a),status=status,port=port,apply=True)
    return native,config,approval,args,port,db,parent,ai,operation,unrelated


def test_preview_is_read_only_and_operator_closes_without_altering_or_resending_old_record(monkeypatch):
    native,config,approval,args,port,db,parent,ai,old,unrelated=failed(monkeypatch)
    key=c.digest(config);before=deepcopy((native.value,db.rows,parent.value));prior_calls=len(port.calls)
    assert r.reconcile(native,config,approval,**dict(args,apply=False))['written']==0
    assert native.value==before[0] and set(port.calls[prior_calls:])<={'column_cutover_raw','registration_status'}
    prior_calls=len(port.calls)
    assert r.reconcile(native,config,approval,**args)['written']==0
    assert native.value[c.HISTORY][key]==old and r.resolved(native.value,key,old)
    assert {k:v for k,v in native.value.items() if k!=r.HISTORY}==before[0]
    assert ReceiptOwner(native).read()==before[0]['receipt_hosted_v1'] and args['status'](True,False)
    assert (db.rows,parent.value)==before[1:] and db.calls==ai.analyze_receipt.call_count==0
    assert port.calls[prior_calls:].count('column_cutover')==2
    calls=len(port.calls)
    with pytest.raises(StateError):r.reconcile(native,config,approval,**args)
    with pytest.raises(StateError):c.preflight(native,config)
    assert len(port.calls)==calls  # The failed record can NEVER be sent again.
    changed=deepcopy(native.value);changed[r.HISTORY][key]['operation_digest']='f'*64
    assert not r.resolved(changed,key,old)
    native.value=changed
    with pytest.raises(StateError,match='unknown_no_retry'):ReceiptOwner(native)


@pytest.mark.parametrize('fault',['native','financial','ui','own_stop','finish_unknown','resume_unknown'])
def test_mismatch_or_unknown_never_fakes_completion_retries_or_releases_parent(monkeypatch,fault):
    native,config,approval,args,port,db,parent,ai,old,unrelated=failed(monkeypatch)
    before=deepcopy((db.rows,parent.value,native.value['receipt_hosted_v1']));key=c.digest(config)
    if fault=='native':native.value['unrelated_native']='preserve this concurrent change'
    if fault=='financial':
        observations=[0];observe=args['observe']
        def changing():
            observations[0]+=1
            if observations[0]>1:unrelated['financial_sha256']=format(observations[0],'064x')
            return observe()
        args['observe']=changing
    if fault=='ui':port.state['ui'][0][7]='New owner draft; never overwrite'
    if fault=='own_stop':port.state['properties']['RECEIPT_REVIEW_STOPPED']='other_permanent_fence'
    invoke=port.cutover_columns;calls=[]
    def rpc(action,*a):
        calls.append(action);result=invoke(action,*a)
        if fault=='finish_unknown' and action=='no_effect_finish' or fault=='resume_unknown' and action=='no_effect_resume':raise TimeoutError('Synthetic lost response')
        return result
    port.cutover_columns=rpc
    with pytest.raises(TimeoutError if fault.endswith('unknown') else StateError):r.reconcile(native,config,approval,**args)
    count=len(calls)
    with pytest.raises(StateError):r.reconcile(native,config,approval,**args)
    with pytest.raises(StateError,match='unknown_no_retry'):ReceiptOwner(native)
    assert len(calls)==count and native.value[c.HISTORY][key]==old
    assert (db.rows,parent.value,native.value['receipt_hosted_v1'])==before and db.calls==ai.analyze_receipt.call_count==0


def test_existing_scan_entry_keeps_no_effect_operator_preview_read_only_and_schedule_unselected(monkeypatch,tmp_path):
    native,config,approval,_,_,_,_,_,_,_=failed(monkeypatch)
    before=deepcopy(native.value)
    env=dict(GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(dict(review_column_cutover=config,review_column_no_effect=approval)),
        GITHUB_EVENT_NAME='workflow_dispatch',GITHUB_RUN_ATTEMPT='1',GITHUB_ACTOR='owner',GITHUB_TRIGGERING_ACTOR='owner',
        GITHUB_REPOSITORY='owner/repo',MANUAL_SCOPE='drive_receipts',MANUAL_MODE='preview',RECEIPT_HOSTED_REVIEW_BINDING='synthetic-bound',
        RECEIPT_REVIEW_ONLY_PARENT_SHA256='a'*64,RECEIPT_SCAN_PLAN=str(tmp_path/'plan.json'))
    from app import receipt_confirmation_production as context
    monkeypatch.setattr(context,'open_context',lambda current,apply:(None,native,None,None))
    assert c.prepare_scan(env)['written']==0 and native.value==before
    assert json.loads((tmp_path/'plan.json').read_text())==dict(sources=[],multipage_sources=[],hosted_receipts=True,review_only=True)
    assert c.selected_configuration(dict(env,GITHUB_EVENT_NAME='schedule',MANUAL_SCOPE='core')) is None


def test_orphan_or_malformed_reconciliation_never_makes_native_owner_ready(monkeypatch):
    native,_,_,_,_,_,_,_,_,_=failed(monkeypatch)
    for value in ([],{'orphan':dict(phase='complete')}):
        native.value[r.HISTORY]=value
        with pytest.raises(StateError,match='unknown_no_retry'):ReceiptOwner(native)


def test_unrelated_completed_periodic_progress_is_frozen_fresh_without_expiring_target_approval(monkeypatch):
    from hashlib import sha256
    native,config,approval,args,_,db,parent,_,old,unrelated=failed(monkeypatch)
    parent.begin('aupay_card','c'*32);parent.complete('aupay_card',dict(written=5),0)
    db.rows['取込データ'].extend([['synthetic-card-'+str(n)] for n in range(5)])
    args['guard'].__self__.env['RECEIPT_REVIEW_ONLY_PARENT_SHA256']=sha256(parent.payload).hexdigest()
    unrelated['financial_sha256']='d'*64;unrelated['financial_metadata_sha256']='e'*64
    before=deepcopy((db.rows,parent.value));r.reconcile(native,config,approval,**args)
    proof=native.value[r.HISTORY][c.digest(config)]
    assert proof['unrelated_before']==unrelated and proof['historical_unrelated_sha256']==c.digest(old['unrelated_before'])
    assert native.value[c.HISTORY][c.digest(config)]==old and (db.rows,parent.value)==before
