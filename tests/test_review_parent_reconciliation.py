"""One exact operator release, archive first; never run the failed source."""
import base64
from copy import deepcopy
from hashlib import sha256
from unittest.mock import Mock

import pytest

from app import review_parent_reconciliation as r,receipt_parent_recovery as existing
from app.drive_run_state import StateBinding,StateError
from app.production_ledger import ProductionLedger,initial_ledger
from app.receipt_reimport_production import encoded
from app.page_receipt_model import digest
from test_receipt_reimport_production import fixtures,MemoryTransport
from test_receipt_parent_recovery import operator_environment,github_fixture


def fixture(monkeypatch):
    # Transport/failure tests isolate hosted validation, which has its own
    # real posted-intent coverage below and in the manual posting suite.
    native,transport,_=fixtures()
    plan=dict(schema='receipt-hosted-review-only-plan-v1',entries=[{'synthetic':'one'},{'synthetic':'two'}],digest='b'*64)
    state=dict(review_only_plan=plan,financial_write_enabled=False,stopped=False,
        records={str(i):dict(state='posted') for i in range(2)},
        requests={str(i):dict(state='complete',posting=dict(phase='complete')) for i in range(2)})
    from app import receipt_hosted,receipt_purpose_owner
    monkeypatch.setattr(receipt_hosted.ReceiptOwner,'read',lambda _:deepcopy(state))
    monkeypatch.setattr(receipt_purpose_owner,'check_review_only_plan',lambda value:value)
    binding=StateBinding('production_run','synthetic-sheet','synthetic-folder','synthetic-parent')
    parent=MemoryTransport(initial_ledger(binding));ledger=ProductionLedger(parent,binding)
    ledger.begin('review_apply','c'*32);ledger.fail('review_apply')
    record=dict(schema=r.SCHEMA,failed_run=123,failed_sha='a'*40,parent_sha256=sha256(parent.read()).hexdigest(),
        parent_attempt='c'*32,native_sha256=sha256(native.payload).hexdigest(),manifest_digest=digest(native.value['manifest']),
        plan_digest=plan['digest'],legacy_rows=2,initial_parent_exact_b64=base64.b64encode(parent.read()).decode(),
        failure_evidence_sha256='e'*64,**{key:str(i+1)*64 for i,key in enumerate(r.OBSERVATIONS)})
    record['evidence_reference']=digest(record)
    return dict(record=record,parent=parent,binding=binding,native=native,
        observe=Mock(return_value={key:record[key] for key in r.OBSERVATIONS}),guard=Mock(),apply=True,
        operator=dict(run_id=456,sha='b'*40,attempt=1)),state


def test_zero_write_preview_then_archive_exact_old_attempt_and_release_one_source(monkeypatch):
    k,_=fixture(monkeypatch);before=k['parent'].read();native=deepcopy(k['native'].value);writes=k['parent'].writes
    assert r.reconcile(**dict(k,apply=False))['financial_write_requests']==0
    assert k['parent'].writes==writes and k['native'].transport.writes==0
    assert r.reconcile(**k)['automatic_resume'] is False
    after=ProductionLedger(k['parent'],k['binding']).value
    expected=ProductionLedger(MemoryTransport(before),k['binding']).value
    expected['generation']+=1;expected['sources']['review_apply'].update(phase='ready',attempt='',error='')
    assert after==expected and k['parent'].writes==writes+1
    whole=k['native'].value;archive=whole[r.HISTORY][digest(k['record'])]
    assert base64.b64decode(archive['original_parent_exact_b64'])==before
    assert archive['record']==k['record'] and archive['expected_parent_after_sha256']==sha256(k['parent'].read()).hexdigest()
    assert {key:whole[key] for key in native}==native
    with pytest.raises(StateError):r.reconcile(**k)


@pytest.mark.parametrize('change',[*r.OBSERVATIONS,'native','parent','other_pending','unposted','stopped','financial_on','request_pending','record'])
def test_changed_evidence_or_any_unresolved_authority_prevents_both_writes(monkeypatch,change):
    k,state=fixture(monkeypatch)
    if change in r.OBSERVATIONS:k['observe'].return_value[change]='f'*64
    if change=='native':k['native'].payload+=b' '
    if change=='parent':k['parent'].payload+=b' '
    if change=='other_pending':ProductionLedger(k['parent'],k['binding']).begin('bank','d'*32)
    if change=='unposted':state['records']['0']['state']='writer_started'
    if change=='stopped':state['stopped']=True
    if change=='financial_on':state['financial_write_enabled']=True
    if change=='request_pending':state['requests']['0']['posting']['phase']='publishing'
    if change=='record':k['record']['plan_digest']='f'*64
    pw=k['parent'].writes;nw=k['native'].transport.writes
    with pytest.raises(StateError):r.reconcile(**k)
    assert k['parent'].writes==pw and k['native'].transport.writes==nw


@pytest.mark.parametrize('fault',['native_before','native_after','parent_before','parent_after','guard_after_archive','evidence_after_archive'])
def test_uncertain_delivery_retains_archive_stops_and_never_replays(monkeypatch,fault):
    k,_=fixture(monkeypatch);transport=k['native'].transport;pw=k['parent'].writes
    if fault.startswith('native_'):setattr(transport,'fail_'+fault.split('_')[1],True)
    if fault.startswith('parent_'):setattr(k['parent'],'fail_'+fault.split('_')[1],True)
    if fault=='guard_after_archive':k['guard'].side_effect=[None,None,StateError('synthetic_stop')]
    if fault=='evidence_after_archive':k['observe'].side_effect=[k['observe'].return_value,k['observe'].return_value,{}]
    if fault=='native_after':assert r.reconcile(**k)['mode']=='reconciled_stop'
    else:
        with pytest.raises((StateError,OSError)):r.reconcile(**k)
    assert transport.writes==1 and k['parent'].writes<=pw+1
    if fault!='native_before':
        assert digest(k['record']) in k['native'].value[r.HISTORY]
        nw=transport.writes;pw=k['parent'].writes;k['guard'].side_effect=None;k['observe'].side_effect=None
        with pytest.raises(StateError):r.reconcile(**k)
        assert transport.writes==nw and k['parent'].writes==pw


def test_scheduled_failed_run_requires_explicit_operator_event_binding(monkeypatch):
    k,_=fixture(monkeypatch);env=operator_environment();github=github_fixture(env);old=github.get.side_effect
    def get(path):
        result=old(path)
        if path=='actions/runs/123':result['event']='schedule'
        return result
    github.get.side_effect=get
    with pytest.raises(StateError):existing.execution_guard(env,k['record'],github)
    existing.execution_guard(env,k['record'],github,failed_event='schedule')


def test_operator_router_uses_existing_scope_without_entering_old_receipt_recovery(monkeypatch):
    k,_=fixture(monkeypatch);env=dict(GOOGLE_RECEIPT_OWNER_TOKEN_JSON=__import__('json').dumps(dict(receipt_parent_reconciliation=k['record'])))
    called=Mock(return_value=dict(success=True));monkeypatch.setattr(r,'run_from_environment',called)
    assert existing._run_from_environment(env,apply=False)==dict(success=True)
    called.assert_called_once_with(env,apply=False)


def test_real_posted_native_is_validated_and_a_partial_pair_is_held(monkeypatch):
    from test_receipt_manual_posting import rig
    from app import receipt_manual_posting as posting
    from app.receipt_hosted import ReceiptOwner
    _,native,plan,args,_,_,_,_,_,_=rig(monkeypatch)
    posting.post(native,plan,**args)
    state=ReceiptOwner(native).read();assert all(v['state']=='posted' for v in state['records'].values())
    record=dict(schema=r.SCHEMA,failed_run=123,failed_sha='a'*40,parent_sha256='a'*64,parent_attempt='c'*32,
        native_sha256=sha256(native.payload).hexdigest(),manifest_digest=digest(native.value['manifest']),
        plan_digest=state['review_only_plan']['digest'],legacy_rows=2,initial_parent_exact_b64=base64.b64encode(b'{}').decode(),
        failure_evidence_sha256='e'*64,**{key:'d'*64 for key in r.OBSERVATIONS})
    record['evidence_reference']=digest(record)
    with pytest.raises(StateError,match='completed_receipts_required'):r.preflight(native,record)


def test_actual_operator_entry_preserves_existing_auth_and_never_constructs_preview_writer(monkeypatch):
    import json
    from types import SimpleNamespace
    from app import receipt_confirmation_production,google_clients,drive_run_state,aupay_card_window_preview
    from app import receipt_hosted_review as review
    from app.receipt_reimport_production import digest as manifest_digest
    import google.auth.transport.requests as auth
    k,state=fixture(monkeypatch);native=k['native'];value=deepcopy(native.value)
    value['manifest']['owner_email']='owner@synthetic.invalid';value['receipt_hosted_v1']=state
    native.expected_digest=manifest_digest(value['manifest']);native.save(value)
    record=k['record'];record.update(native_sha256=sha256(native.payload).hexdigest(),manifest_digest=digest(value['manifest']))
    record['evidence_reference']=digest({key:v for key,v in record.items() if key!='evidence_reference'})
    info=dict(type='authorized_user',token_uri='https://oauth2.googleapis.com/token',scopes=list(review.SCOPES),
        refresh_token='SYNTHETIC',client_id='SYNTHETIC',client_secret='SYNTHETIC',
        receipt_parent_reconciliation=record,review_only_plan=state['review_only_plan'])
    config=dict(script_id='synthetic-script-id',deployment_id='synthetic-deployment-id',owner_email='owner@synthetic.invalid',
        spreadsheet_id='synthetic-review-book',folder_id='synthetic-folder')
    env=operator_environment();env.update(MANUAL_SCOPE='receipt_confirmation',MANUAL_MODE='preview',
        KAKEIBO_STATE_FOLDER_ID='synthetic-folder',KAKEIBO_RUN_LEDGER_FILE_ID='synthetic-parent',
        GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(info),RECEIPT_HOSTED_REVIEW_BINDING=json.dumps(config))
    gh=github_fixture(env);old=gh.get.side_effect
    def get(path):
        result=old(path)
        if path=='actions/runs/123':result['event']='schedule'
        return result
    gh.get.side_effect=get;monkeypatch.setattr(aupay_card_window_preview,'GitHub',lambda _:gh)
    settings=SimpleNamespace(spreadsheet_id='synthetic-sheet',receipt_drive_folder_id='synthetic-current-inbox')
    monkeypatch.setattr(receipt_confirmation_production,'open_context',lambda *a:(settings,native,None,None))
    monkeypatch.setattr(google_clients,'read_only_drive_service',lambda:object())
    monkeypatch.setattr(google_clients,'read_only_sheets_service',lambda:object())
    monkeypatch.setattr(google_clients,'drive_service',lambda:pytest.fail('preview created Google writer'))
    monkeypatch.setattr(drive_run_state,'DriveStateTransport',lambda *a:k['parent'])
    monkeypatch.setattr(r,'observe',lambda *a:k['observe']())
    session=Mock();factory=Mock(return_value=session);monkeypatch.setattr(auth,'AuthorizedSession',factory)
    pw=k['parent'].writes;nw=native.transport.writes
    assert existing._run_from_environment(env,apply=False)['mode']=='preview'
    assert k['parent'].writes==pw and native.transport.writes==nw
    assert factory.call_count==2 and all(c.kwargs['max_refresh_attempts']==0 for c in factory.call_args_list)
    assert session.get.call_count==session.post.call_count==0
    # The historical folder is not a new ordinary inbox authorization.
    with pytest.raises(StateError,match='binding_required'):
        review.open_review(env,native.value['manifest'],settings.spreadsheet_id,settings.receipt_drive_folder_id)


def test_unrelated_schedule_completion_requires_new_exact_approval_and_preserves_initial_failed_attempt(monkeypatch):
    k,_=fixture(monkeypatch);initial=k['parent'].read();ledger=ProductionLedger(k['parent'],k['binding'])
    ledger.begin('bank','d'*32);ledger.complete('bank',dict(written=0),0.1)
    writes=k['parent'].writes
    # Normal scheduled state movement never silently refreshes the old record.
    with pytest.raises(StateError,match='parent_changed'):r.reconcile(**dict(k,apply=False))
    assert k['parent'].writes==writes and k['native'].transport.writes==0
    k['record']['parent_sha256']=sha256(k['parent'].read()).hexdigest()
    k['record']['evidence_reference']=digest({key:v for key,v in k['record'].items() if key!='evidence_reference'})
    assert r.reconcile(**dict(k,apply=False))['mode']=='preview'
    assert base64.b64decode(k['record']['initial_parent_exact_b64'])==initial
    # Even a self-consistent replacement record cannot substitute a new failed
    # attempt for the initial attempt that the operator is meant to reconcile.
    wrong=__import__('json').loads(initial);wrong['sources']['review_apply']['attempt']='e'*32
    k['record']['initial_parent_exact_b64']=base64.b64encode(encoded(wrong)).decode()
    k['record']['evidence_reference']=digest({key:v for key,v in k['record'].items() if key!='evidence_reference'})
    with pytest.raises(StateError,match='initial_attempt_changed'):r.reconcile(**dict(k,apply=False))
    assert k['parent'].writes==writes and k['native'].transport.writes==0
