"""Exact archive/release contract, with synthetic snapshots and injected faults."""
import base64
import json
from copy import deepcopy
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.drive_run_state import StateBinding,StateError
from app.production_ledger import ProductionLedger,initial_ledger
from app import receipt_parent_recovery as recovery
from app.receipt_reimport_production import ReimportStore,encoded,digest
from test_receipt_reimport_production import fixtures,MemoryTransport


def fixture():
    native,transport,kwargs=fixtures();value=deepcopy(native.value)
    value['manifest']['owner_email']='owner@synthetic.invalid'
    for item in value['records'].values():item.update(phase='complete',parsed=kwargs['pipeline'].reanalyze_bytes.return_value['parsed'])
    transport.payload=encoded(value)
    native=ReimportStore(transport,digest(value['manifest']),native.spreadsheet_id)
    binding=StateBinding('production_run','synthetic-sheet','synthetic-folder','synthetic-parent')
    parent=MemoryTransport(initial_ledger(binding));ledger=ProductionLedger(parent,binding)
    ledger.begin('receipts','c'*32);ledger.fail('receipts')
    sources=[dict(id='synthetic-source-'+str(i),version='1',sha256Checksum=str(i+1)*64,
        mimeType='image/png',size='100',parents=['synthetic-folder'],owners=[{'emailAddress':'owner@synthetic.invalid'}],trashed=False) for i in range(2)]
    record=dict(schema=recovery.SCHEMA,failed_run=123,failed_sha='a'*40,parent_sha256=sha256(parent.read()).hexdigest(),
        parent_attempt='c'*32,native_sha256=sha256(native.payload).hexdigest(),manifest_digest=digest(native.value['manifest']),
        financial_sha256='d'*64,financial_metadata_sha256='e'*64,ui_sha256='f'*64,sources=sources,
        plan_digest='b'*64,confirmed_no_business_effects=True)
    record['evidence_reference']=digest(record)
    observe=Mock(return_value={k:record[k] for k in ('financial_sha256','financial_metadata_sha256','ui_sha256','sources')})
    return dict(record=record,parent=parent,binding=binding,native=native,observe=observe,guard=Mock(),
        apply=True,operator=dict(run_id=456,sha='b'*40,attempt=1))


def test_preview_is_read_only_and_archive_preserves_exact_old_attempt_before_release():
    k=fixture();old_parent=k['parent'].read();old_native=deepcopy(k['native'].value)
    parent_writes=k['parent'].writes
    assert recovery.reconcile(**{**k,'apply':False})['mode']=='preview'
    assert k['parent'].writes==parent_writes and k['native'].transport.writes==0
    result=recovery.reconcile(**k)
    assert result['old_attempt_archived'] and result['financial_write_requests']==0 and result['automatic_resume'] is False
    after=ProductionLedger(k['parent'],k['binding']).value
    before=ProductionLedger(MemoryTransport(old_parent),k['binding']).value
    expected=deepcopy(before);expected['generation']+=1;expected['sources']['receipts'].update(phase='ready',attempt='',error='')
    assert after==expected and k['parent'].writes==parent_writes+1
    whole=k['native'].value;archive=whole[recovery.HISTORY][digest(k['record'])]
    assert base64.b64decode(archive['original_parent_exact_b64'])==old_parent
    assert {key:whole[key] for key in old_native}==old_native
    assert archive['expected_parent_after_sha256']==sha256(k['parent'].read()).hexdigest()
    with pytest.raises(StateError):recovery.reconcile(**k) # Never resend an archived attempt.


@pytest.mark.parametrize('change',['finance','ui','source','parent','native','native_pending','other_pending','decision','record_hash'])
def test_changed_or_unknown_evidence_denies_both_writes(change):
    k=fixture()
    if change in {'finance','ui','source'}:
        value=deepcopy(k['observe'].return_value)
        value[{'finance':'financial_sha256','ui':'ui_sha256','source':'sources'}[change]]='changed'
        k['observe'].return_value=value
    if change=='parent':k['parent'].payload+=b' '
    if change=='native':k['native'].payload+=b' '
    if change=='native_pending':k['native'].value['records']['synthetic-0']['phase']='requested'
    if change=='other_pending':ProductionLedger(k['parent'],k['binding']).begin('bank','d'*32)
    if change=='decision':k['record']['confirmed_no_business_effects']=False
    if change=='record_hash':k['record']['plan_digest']='a'*64
    before=k['parent'].read();writes=k['parent'].writes;native_writes=k['native'].transport.writes
    with pytest.raises(StateError):recovery.reconcile(**k)
    assert k['parent'].read()==before and k['parent'].writes==writes
    assert k['native'].transport.writes==native_writes


@pytest.mark.parametrize('fault',['native_before','native_after','parent_before','parent_after','guard_after_archive','observation_after_archive'])
def test_unknown_archive_or_parent_delivery_is_never_retried_or_overwritten(fault):
    k=fixture();parent_writes=k['parent'].writes;transport=k['native'].transport
    if fault.startswith('native_'):setattr(transport,'fail_'+fault.split('_')[1],True)
    if fault.startswith('parent_'):setattr(k['parent'],'fail_'+fault.split('_')[1],True)
    if fault=='guard_after_archive':k['guard'].side_effect=[None,None,StateError('synthetic_stop')]
    if fault=='observation_after_archive':
        before=k['observe'].return_value;k['observe'].side_effect=[before,before,{'changed':True}]
    if fault=='native_after':
        # Existing store GET reconciliation accepts an exact committed payload;
        # it never repeats the uncertain update.
        assert recovery.reconcile(**k)['mode']=='reconciled_stop'
    else:
        with pytest.raises((StateError,OSError)):recovery.reconcile(**k)
    assert transport.writes==1 and k['parent'].writes<=parent_writes+1
    if fault!='native_before':
        assert digest(k['record']) in k['native'].value[recovery.HISTORY]
        calls=transport.writes;pw=k['parent'].writes
        k['guard'].side_effect=None;k['observe'].side_effect=None
        with pytest.raises(StateError):recovery.reconcile(**k)
        assert transport.writes==calls and k['parent'].writes==pw


@pytest.mark.parametrize('invalid',[None,[],{},True])
def test_untyped_source_metadata_never_reaches_original_get(invalid):
    k=fixture();k['record']['sources'][0]=invalid
    with pytest.raises(StateError):recovery.validate_record(k['record'])


def operator_environment():
    repo='tmoriuchi1401-source/kakeibo-ai';path='.github/workflows/kakeibo-production.yml'
    return dict(GITHUB_ACTIONS='true',GITHUB_REF='refs/heads/main',GITHUB_REPOSITORY=repo,
        KAKEIBO_PRODUCTION_ENABLED='true',KAKEIBO_VALIDATED_MAIN_SHA='b'*40,GITHUB_SHA='b'*40,
        WORKFLOW_SHA='b'*40,WORKFLOW_REF=repo+'/'+path+'@refs/heads/main',GITHUB_RUN_ID='456',
        RUNNER_ENVIRONMENT='github-hosted',RUNNER_OS='Linux',GITHUB_EVENT_NAME='workflow_dispatch',
        GITHUB_RUN_ATTEMPT='1',GITHUB_ACTOR='tmoriuchi1401-source',GITHUB_TRIGGERING_ACTOR='tmoriuchi1401-source',
        KAKEIBO_LEGACY_DISABLED='true')


def github_fixture(env):
    def get(path):
        if path=='git/ref/heads/main':return {'object':{'sha':env['GITHUB_SHA']}}
        if path.startswith('actions/runs?'):return {'total_count':1,'workflow_runs':[{'id':456}]}
        failed=path=='actions/runs/123'
        return dict(head_sha='a'*40 if failed else env['GITHUB_SHA'],path='.github/workflows/kakeibo-production.yml',
            run_attempt=1,event='workflow_dispatch',status='completed' if failed else 'in_progress',
            conclusion='failure' if failed else None,actor={'login':'tmoriuchi1401-source'},triggering_actor={'login':'tmoriuchi1401-source'})
    return Mock(get=Mock(side_effect=get))


@pytest.mark.parametrize('change',[None,'stale_sha','wrong_owner','rerun','self_hosted','wrong_workflow','competing','failed_run_sha'])
def test_operator_reconciliation_requires_fresh_existing_execution_and_exclusive_lock(change):
    env=operator_environment();github=github_fixture(env);record=fixture()['record']
    if change=='stale_sha':env['KAKEIBO_VALIDATED_MAIN_SHA']='a'*40
    if change=='wrong_owner':env['GITHUB_TRIGGERING_ACTOR']='another-owner'
    if change=='rerun':env['GITHUB_RUN_ATTEMPT']='2'
    if change=='self_hosted':env['RUNNER_ENVIRONMENT']='self-hosted'
    if change=='wrong_workflow':env['WORKFLOW_REF']='another-workflow'
    original=github.get.side_effect
    if change=='competing':github.get.side_effect=lambda p: {'total_count':1,'workflow_runs':[dict(id=999,path='some-writer.yml')]} if '?' in p else original(p)
    if change=='failed_run_sha':record['failed_sha']='c'*40
    if change is None:recovery.execution_guard(env,record,github)
    else:
        with pytest.raises(StateError):recovery.execution_guard(env,record,github)


def test_operator_record_cannot_substitute_originals_from_another_review_plan(monkeypatch):
    import json
    from app import receipt_purpose_owner
    record=fixture()['record'];env={'GOOGLE_RECEIPT_OWNER_TOKEN_JSON':json.dumps({'receipt_parent_reconciliation':record})}
    plan=dict(digest=record['plan_digest'],entries=[dict(source=dict(source_id='wrong-synthetic-source',sha256='a'*64,version='1',mime_type='image/png'))])
    monkeypatch.setattr(receipt_purpose_owner,'review_only_configuration',lambda _:plan)
    with pytest.raises(StateError,match='original_plan_changed'):recovery._run_from_environment(env,apply=True)


def test_operator_failure_keeps_safe_phase_site_and_failure_exit_without_private_error(monkeypatch,capsys):
    import json
    def fail(*a,**kw):
        recovery.mark('parent')
        raise TimeoutError('SYNTHETIC_PRIVATE_ORIGINAL_TOKEN')
    monkeypatch.setattr(recovery,'_run_from_environment',fail)
    with pytest.raises(SystemExit) as stopped:recovery.run_from_environment({},apply=True)
    output=capsys.readouterr().out;report=json.loads(output)
    assert stopped.value.code==1 and report['success'] is False and report['automatic_retry'] is False
    assert report['partial_or_unknown'] is True and report['financial_write_requests']==0
    assert report['receipt_diagnostic']['phase']=='parent'
    assert report['receipt_diagnostic']['exception_class']=='TimeoutError'
    assert report['receipt_diagnostic']['site'].startswith('receipt_parent_recovery.py:')
    assert 'SYNTHETIC_PRIVATE' not in output


@pytest.mark.parametrize('change',[None,'source_parent','source_owner','manifest_folder','ui_binding_folder'])
def test_operator_preview_uses_bound_historical_originals_without_loosening_live_intake(monkeypatch,change):
    from app import receipt_confirmation_production as preflight,receipt_hosted_review as review,receipt_purpose_owner as purposes
    from app import google_clients,drive_run_state,aupay_card_window_preview
    import google.auth.transport.requests as auth
    k=fixture();env=operator_environment();env.update(KAKEIBO_STATE_FOLDER_ID='synthetic-folder',KAKEIBO_RUN_LEDGER_FILE_ID='synthetic-parent')
    config=dict(script_id='synthetic-script-id',deployment_id='synthetic-deployment-id',owner_email='owner@synthetic.invalid',
        spreadsheet_id='synthetic-review-book',folder_id='synthetic-folder')
    if change=='source_parent':k['record']['sources'][0]['parents']=['synthetic-other-folder']
    if change=='source_owner':k['record']['sources'][0]['owners']=[{'emailAddress':'other@synthetic.invalid'}]
    if change=='manifest_folder':k['native'].value['manifest']['folder_id']='synthetic-other-folder'
    if change=='ui_binding_folder':config['folder_id']='synthetic-current-inbox'
    k['record']['evidence_reference']=digest({key:v for key,v in k['record'].items() if key!='evidence_reference'})
    info=dict(type='authorized_user',token_uri='https://oauth2.googleapis.com/token',scopes=list(review.SCOPES),
        refresh_token='SYNTHETIC',client_id='SYNTHETIC',client_secret='SYNTHETIC',receipt_parent_reconciliation=k['record'])
    env.update(GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(info),RECEIPT_HOSTED_REVIEW_BINDING=json.dumps(config))
    settings=SimpleNamespace(spreadsheet_id='synthetic-sheet',receipt_drive_folder_id='synthetic-current-inbox')
    plan=dict(digest=k['record']['plan_digest'],entries=[dict(source=dict(source_id=s['id'],sha256=s['sha256Checksum'],
        version=s['version'],mime_type=s['mimeType'])) for s in k['record']['sources']])
    monkeypatch.setattr(purposes,'review_only_configuration',lambda _:plan)
    monkeypatch.setattr(aupay_card_window_preview,'GitHub',lambda _:github_fixture(env))
    monkeypatch.setattr(preflight,'open_context',lambda *a:(settings,k['native'],None,None))
    monkeypatch.setattr(google_clients,'read_only_drive_service',lambda:object())
    monkeypatch.setattr(google_clients,'read_only_sheets_service',lambda:object())
    monkeypatch.setattr(drive_run_state,'DriveStateTransport',lambda *a:k['parent'])
    monkeypatch.setattr(google_clients,'drive_service',lambda:pytest.fail('preview created a write client'))
    monkeypatch.setattr(recovery,'observation',lambda *a:k['observe']())
    session=Mock();factory=Mock(return_value=session);monkeypatch.setattr(auth,'AuthorizedSession',factory)
    parent_before=k['parent'].read();native_before=k['native'].transport.read();writes=k['parent'].writes
    if change is None:
        result=recovery._run_from_environment(env,apply=False)
        assert result['success'] and result['parent_write_requests']==result['native_archive_write_requests']==0
        # Normal intake still requires its own live inbox. The observer's
        # historical folder is not a replacement authority for that path.
        with pytest.raises(StateError,match='binding_required'):
            review.open_review(env,k['native'].value['manifest'],settings.spreadsheet_id,settings.receipt_drive_folder_id)
    else:
        with pytest.raises(StateError):recovery._run_from_environment(env,apply=False)
    assert k['parent'].read()==parent_before and k['parent'].writes==writes
    assert k['native'].transport.read()==native_before and k['native'].transport.writes==0
    assert session.post.call_count==session.get.call_count==0


@pytest.mark.parametrize('persistent',[False,True])
def test_incomplete_inventory_gets_one_readonly_reobservation_then_remains_strict(persistent):
    env=operator_environment();github=github_fixture(env);original=github.get.side_effect;seen=[]
    def get(path):
        if path.startswith('actions/runs?status=in_progress&'):
            seen.append(path)
            if persistent or len(seen)==1:return dict(total_count=1,workflow_runs=[])
        return original(path)
    github.get.side_effect=get
    if persistent:
        with pytest.raises(StateError,match='receipt_reconciliation_inventory_incomplete'):
            recovery.execution_guard(env,fixture()['record'],github)
    else:recovery.execution_guard(env,fixture()['record'],github)
    assert len(seen)==2


@pytest.mark.parametrize('incomplete',[False,True])
def test_visible_competitor_is_never_read_again_until_it_disappears(incomplete):
    env=operator_environment();github=github_fixture(env);original=github.get.side_effect;seen=[]
    def get(path):
        if path.startswith('actions/runs?'):
            seen.append(path)
            return dict(total_count=2 if incomplete else 1,workflow_runs=[dict(id=999,path='existing-writer.yml')]) if len(seen)==1 else dict(total_count=0,workflow_runs=[])
        return original(path)
    github.get.side_effect=get
    with pytest.raises(StateError,match='receipt_reconciliation_competing_run'):
        recovery.execution_guard(env,fixture()['record'],github)
    assert len(seen)==1


@pytest.mark.parametrize('response',[None,{},dict(total_count=-1,workflow_runs=[]),dict(total_count=True,workflow_runs=[{}]),dict(total_count=0,workflow_runs={})])
def test_malformed_inventory_stops_without_another_read(response):
    env=operator_environment();github=github_fixture(env);original=github.get.side_effect;seen=[]
    def get(path):
        if path.startswith('actions/runs?'):
            seen.append(path);return response
        return original(path)
    github.get.side_effect=get
    with pytest.raises(StateError,match='receipt_reconciliation_inventory_incomplete'):
        recovery.execution_guard(env,fixture()['record'],github)
    assert len(seen)==1


def test_boundary_failure_reports_existing_caller_site_without_exception_text():
    from app.receipt_execution_diagnostics import failure,child_failure
    env=operator_environment();env['GITHUB_TRIGGERING_ACTOR']='SYNTHETIC_PRIVATE_IDENTITY'
    with pytest.raises(StateError)as raised:
        recovery.execution_guard(env,fixture()['record'],github_fixture(env))
    diagnostic=failure(raised.value,phase='context')
    assert diagnostic['site'].startswith('receipt_parent_recovery.py:')
    assert diagnostic['site']!='receipt_parent_recovery.py:'+str(recovery.require.__code__.co_firstlineno+1)
    assert 'SYNTHETIC_PRIVATE'not in json.dumps(diagnostic)
    assert child_failure(json.dumps(dict(failure=1,receipt_diagnostic=diagnostic)),'',default_phase='owner')==diagnostic


def test_inventory_http_failure_is_not_replayed():
    env=operator_environment();github=github_fixture(env);original=github.get.side_effect;seen=[]
    def get(path):
        if path.startswith('actions/runs?'):
            seen.append(path);raise ConnectionError('SYNTHETIC_PRIVATE_HTTP_DETAIL')
        return original(path)
    github.get.side_effect=get
    with pytest.raises(ConnectionError):recovery.execution_guard(env,fixture()['record'],github)
    assert len(seen)==1
