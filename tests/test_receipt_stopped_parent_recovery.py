"""Synthetic exact-state recovery; no production credentials or live effects."""
import base64,json
from copy import deepcopy
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import Mock
import pytest
from app import receipt_stopped_parent_recovery as p,receipt_capacity_derived_steps as steps
from app.page_receipt_model import digest
from app.drive_run_state import StateError
from app.production_ledger import ProductionLedger
from app.receipt_reimport_production import ReimportStore
from test_receipt_reimport_production import MemoryTransport
from test_receipt_capacity_derived_steps import retained_fixture


@pytest.fixture(scope='module')
def completed(retained_fixture):
    native,config,approval,args,_,_,_,_,_,parent,_=retained_fixture()
    assert steps.run(native,config,approval,**args,keep_stopped=True)['written']==0
    assert native.value[steps.c.HISTORY][digest(config)]['phase']=='verified'
    # This operator targets the already migrated physical store. Materialize
    # that format only in the isolated completed synthetic fixture.
    from app import receipt_storage as storage
    value=deepcopy(native.value);value[storage.MARKER]=dict(schema=storage.SCHEMA)
    # The reused UI fixture predates normal inbox operation. This synthetic
    # target uses a normal owner, not the historical review-only owner.
    value['receipt_hosted_v1'].pop('review_only_plan')
    transport=MemoryTransport(storage.encoded(storage.encode_root(value)))
    transport.binding=deepcopy(native.transport.binding)
    native=ReimportStore(transport,native.expected_digest,native.spreadsheet_id)
    return native,config,parent


def rig(completed,mode='apply'):
    old,config,old_parent=completed
    transport=MemoryTransport(old.payload);transport.binding=deepcopy(old.transport.binding)
    native=ReimportStore(transport,old.expected_digest,old.spreadsheet_id)
    parent=ProductionLedger(MemoryTransport(old_parent.payload),old_parent.binding)
    initial=parent.payload
    parent.begin('receipts','e'*32);parent.fail('receipts')
    # The original schedule also completed unrelated stages. Keep those exact.
    parent.begin('bank','f'*32);parent.complete('bank',dict(found=1,written=0),2.0)
    parent.transport.writes=0
    operation=native.value[steps.c.HISTORY][digest(config)]
    record=dict(schema=p.SCHEMA,approval_reference='Synthetic separate zero-business-effect reconciliation',
        mode=mode,dispatch_floor=100,failed_run=90,failed_sha='a'*40,failed_event='schedule',
        failure_boundary='native_preflight_before_business_effects',confirmed_no_business_effects=True,
        failure_evidence_sha256='b'*64,parent_sha256=sha256(parent.payload).hexdigest(),parent_attempt='e'*32,
        initial_parent_exact_b64=base64.b64encode(initial).decode(),native_file_id=transport.binding.file_id,
        native_sha256=sha256(native.payload).hexdigest(),manifest_digest=digest(native.value['manifest']),
        capacity_record_digest=digest(config),capacity_operation_digest=digest(operation),case_count=operation['cases'],
        **{k:'c'*64 for k in p.OBS})
    record['evidence_reference']=digest(record)
    observed={k:record[k]for k in p.OBS}
    args=dict(record=record,native=native,parent=parent.transport,binding=parent.binding,observe=lambda:deepcopy(observed),
        guard=Mock(),apply=mode=='apply',operator=dict(run_id=101,sha='d'*40,attempt=1),before_send=Mock())
    return args,transport,parent,observed


def test_preview_is_read_only_and_preserves_all_fences(completed):
    args,t,parent,_=rig(completed,'preview');before=(t.payload,parent.payload)
    assert p.reconcile(**args)['mode']=='preview'
    assert (t.payload,parent.payload)==before and t.writes==parent.transport.writes==0
    args['before_send'].assert_not_called()


def test_apply_archives_exact_pending_then_releases_only_that_attempt(completed):
    args,t,parent,_=rig(completed);before=deepcopy(args['native'].value);raw=parent.payload
    expected=p.parent_proposal(raw,parent.binding,args['record'])
    result=p.reconcile(**args)
    assert result['financial_write_requests']==result['AI_requests']==0 and result['receiver_stopped']
    assert t.writes==parent.transport.writes==1 and parent.transport.read()==expected
    after=deepcopy(args['native'].value);history=after.pop(p.HISTORY)
    assert after==before and len(history)==1
    archive=history[args['record']['evidence_reference']]
    assert base64.b64decode(archive['original_parent_exact_b64'])==raw
    assert args['native'].value['receipt_hosted_v1']['financial_write_enabled']is False
    args['before_send'].reset_mock()
    assert p.reconcile(**args)['mode']=='verified_read_only'
    assert t.writes==parent.transport.writes==1
    args['before_send'].assert_not_called()


@pytest.mark.parametrize('target,after',[('root',False),('root',True),('parent',False),('parent',True)])
def test_unknown_delivery_never_replays_a_write(completed,target,after):
    args,t,parent,_=rig(completed);transport=t if target=='root'else parent.transport
    setattr(transport,'fail_after'if after else'fail_before',True)
    if target=='root'and after:
        # The existing store positively reads back this exact postimage and
        # continues once; a lost HTTP response alone is not an unknown effect.
        assert p.reconcile(**args)['mode']=='reconciled_stopped_preflight'
    else:
        with pytest.raises((OSError,StateError)):p.reconcile(**args)
    before=(t.writes,parent.transport.writes)
    # Fresh runner observes the actual saved postimage; a new dispatch cannot
    # repeat the first unanswered archive request even if it was not delivered.
    fresh=ReimportStore(t,args['native'].expected_digest,args['native'].spreadsheet_id)
    args.update(native=fresh,before_send=Mock(side_effect=StateError('synthetic_dispatch_replay')))
    if after:
        assert p.reconcile(**args)['mode']=='verified_read_only'
    else:
        with pytest.raises(StateError):p.reconcile(**args)
    assert (t.writes,parent.transport.writes)==before


@pytest.mark.parametrize('fault',['observation','parent','financial_on','root_stop','operation','file_binding','operator','guard','dispatch'])
def test_changed_state_or_authority_denies_before_writes(completed,fault):
    args,t,parent,observed=rig(completed)
    if fault=='observation':observed['ui_sha256']='0'*64
    elif fault=='parent':parent.begin('paypay','f'*32);parent.transport.writes=0
    elif fault=='financial_on':args['native'].value['receipt_hosted_v1']['financial_write_enabled']=True
    elif fault=='root_stop':args['native'].value['receipt_hosted_v1']['stopped']=True
    elif fault=='operation':args['native'].value[steps.c.HISTORY][args['record']['capacity_record_digest']]['phase']='complete'
    elif fault=='file_binding':t.binding=SimpleNamespace(file_id='different-file-id')
    elif fault=='operator':args['operator']['attempt']=True
    elif fault=='guard':args['guard'].side_effect=StateError('synthetic_denied')
    else:args['before_send'].side_effect=StateError('synthetic_replay')
    with pytest.raises(StateError):p.reconcile(**args)
    assert t.writes==parent.transport.writes==0


@pytest.mark.parametrize('fault',['old_success_changed','extra_generation','other_pending','receipt_counts'])
def test_proposal_rejects_unexplained_parent_changes(completed,fault):
    args,_,parent,_=rig(completed);value=json.loads(parent.payload)
    if fault=='old_success_changed':value['sources']['receipts']['last_success']='2026-01-01T00:00:00+00:00'
    elif fault=='extra_generation':value['generation']+=1
    elif fault=='other_pending':value['sources']['bank'].update(phase='pending',attempt='f'*32)
    else:value['sources']['receipts']['counts']={'written':1}
    raw=json.dumps(value).encode();record=deepcopy(args['record']);record['parent_sha256']=sha256(raw).hexdigest()
    record['evidence_reference']=digest({k:v for k,v in record.items()if k!='evidence_reference'})
    with pytest.raises(StateError):p.parent_proposal(raw,parent.binding,record)


def test_root_change_during_postarchive_observation_blocks_parent_release(completed):
    args,t,parent,observed=rig(completed)
    def observe():
        if t.writes:t.payload+=b' '
        return deepcopy(observed)
    args['observe']=observe
    with pytest.raises(StateError):p.reconcile(**args)
    assert t.writes==1 and parent.transport.writes==0


@pytest.mark.parametrize('fault',['mode','scope','authentication'])
def test_environment_entry_denies_before_context_or_observer(monkeypatch,fault):
    from app import receipt_confirmation_production as c,receipt_parent_recovery as existing
    # This is a parser/authentication denial test, not a fabricated identity.
    monkeypatch.setattr(c,'open_context',lambda *_:pytest.fail('Google context opened'))
    if fault=='authentication':
        monkeypatch.setattr(p,'checked',lambda r:r)
        monkeypatch.setattr(p,'execution_guard',lambda *a,**k:(_ for _ in ()).throw(StateError('synthetic_auth_denied')))
        from app import aupay_card_window_preview as api
        monkeypatch.setattr(api,'GitHub',lambda _:object())
    record=dict(schema=p.SCHEMA,mode='preview',failed_event='schedule')
    env=dict(GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(dict(receipt_parent_reconciliation=record)),
        MANUAL_SCOPE='core'if fault=='scope'else'receipt_confirmation',MANUAL_MODE='apply'if fault=='mode'else'preview')
    with pytest.raises(StateError):existing._run_from_environment(env,apply=False)


@pytest.mark.parametrize('fault',[None,'second_run','rerun','bool_attempt','wrong_head','incomplete_inventory','duplicate_id','bool_id','negative_total'])
def test_manual_dispatch_inventory_is_only_a_replay_fence(fault):
    record=dict(dispatch_floor=100);env=dict(GITHUB_RUN_ID='101',GITHUB_SHA='d'*40)
    runs=[dict(id=101,event='workflow_dispatch',head_sha='d'*40,run_attempt=1)]
    rows=dict(total_count=1,workflow_runs=runs)
    if fault=='second_run':runs.append(dict(runs[0],id=102));rows['total_count']=2
    elif fault=='rerun':runs[0]['run_attempt']=2
    elif fault=='bool_attempt':runs[0]['run_attempt']=True
    elif fault=='wrong_head':runs[0]['head_sha']='a'*40
    elif fault=='incomplete_inventory':rows['total_count']=200
    elif fault=='duplicate_id':runs.append(deepcopy(runs[0]));rows['total_count']=2
    elif fault=='bool_id':runs[0]['id']=True
    elif fault=='negative_total':rows['total_count']=-1
    github=Mock();github.get.return_value=rows
    if fault:
        with pytest.raises(StateError):p.single_dispatch(env,record,github)
    else:p.single_dispatch(env,record,github)
