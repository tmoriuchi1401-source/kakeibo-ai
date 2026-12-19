from workflow_log_view import business_run
"""The actual current-case entry, capsule, guards and release APIs in memory."""
from copy import deepcopy
from datetime import datetime,timedelta,timezone
from pathlib import Path
import base64,json
import pytest
from app import amazon_pending_recovery as recovery
from app.aupay_card_recurring import SqliteRecurringRunState
from app.drive_run_state import StateBinding,StateError,envelope,snapshot
from app.production_ledger import initial_ledger
from test_amazon_pending_recovery import Transport,GitHub as LegacyGitHub,environment,normal_delta,signed,capsule,preview_proof,preview_receipt


@pytest.fixture
def current_case(tmp_path,monkeypatch):
    bindings={s:StateBinding(s,'synthetic-sheet','synthetic-folder','synthetic-'+str(i)+'-file') for i,s in enumerate(recovery.SOURCES)}
    directory=tmp_path/'state';state=SqliteRecurringRunState(directory/'recurring.sqlite3',repo_root=tmp_path/'repo')
    state.record(dict(run_id='seed',status='complete',source_window_start='2026-12-01T01:14:36+09:00',
        source_window_end=recovery.CURRENT_CHECKPOINT),advance_checkpoint=True)
    native=envelope(bindings['amazon_gmail'],snapshot(directory,bindings['amazon_gmail']),generation=175,phase='pending',attempt='a'*32)
    parent=json.loads(initial_ledger(bindings['production_run']));parent['generation']=1504
    parent['sources']['amazon'].update(phase='pending',attempt='b'*32,error='source_execution_failed',counts={'failure':1})
    transports={'amazon_gmail':Transport(native),'production_run':Transport(recovery.encode(parent))}
    controls=dict(changed=False,observations=0,mutate_at=None)
    def observe():
        controls['observations']+=1
        if controls['mutate_at']==controls['observations']:controls['changed']=True
        raws={s:t.read() for s,t in transports.items()}
        proofs={s:dict(sha256=recovery.sha(raw),metadata_digest=recovery.digest([s,transports[s].writes])) for s,raw in raws.items()}
        for s in recovery.SOURCES[2:]:proofs[s]=controls.get('peer_proofs',{}).get(s,dict(sha256=recovery.digest(s),metadata_digest=recovery.digest([s,'meta'])))
        protection={k:recovery.digest([k,controls['changed']]) for k in recovery.PROTECTION}
        protection.update(controls.get('protection_overrides',{}));protection['peers']=recovery.digest({s:proofs[s]['sha256'] for s in recovery.SOURCES[2:]})
        return dict(raws=raws,proofs=proofs,protection=protection)
    snap=observe()
    anchor=dict(schema=1,failed_run=recovery.CURRENT_FAILED_RUN,checkpoint=recovery.CURRENT_CHECKPOINT,
        bindings={s:dict(spreadsheet_id=b.spreadsheet_id,folder_id=b.folder_id,file_id=b.file_id) for s,b in bindings.items()},
        projection_folder_id='synthetic-projection',before={s:recovery.sha(t.read()) for s,t in transports.items()},proofs=snap['proofs'],protection=snap['protection'])
    monkeypatch.setattr(recovery,'CURRENT_ANCHOR_SHA256',recovery.digest(anchor))
    monkeypatch.setattr(recovery,'CURRENT_NATIVE_SHA256',recovery.sha(native))
    monkeypatch.setattr(recovery,'CURRENT_PARENT_SHA256',recovery.digest(parent['sources']['amazon']))
    record=dict(deepcopy(anchor),schema=2,anchor=deepcopy(anchor),audits=[],scheduled_observations=[])
    allocated=[]
    def writer(source):allocated.append(source);return transports[source]
    return record,bindings,transports,observe,writer,allocated,controls


def current_env(mode,record_hash):
    env,head=environment(mode,record_hash)
    env.update(CASE_RUN=str(recovery.CURRENT_FAILED_RUN),KAKEIBO_CORE_SCHEDULE_ENABLED='true',
        CONFIRM=recovery.case_pins(recovery.CURRENT_FAILED_RUN)['confirm'] if mode=='release' else '')
    return env,head


class GitHub(LegacyGitHub):
    def __init__(self,env,mode):super().__init__(env,mode);self.auth_change=None
    def run(self,rid,mode):
        value=super().run(rid,mode);value['display_title']=recovery.title(mode,self.env['RECORD_SHA256'],recovery.CURRENT_FAILED_RUN);return value
    def get(self,path):
        if path==f'actions/runs/{recovery.CURRENT_FAILED_RUN}':
            return dict(id=recovery.CURRENT_FAILED_RUN,status='completed',conclusion='failure',run_attempt=1,
                head_sha=recovery.CURRENT_FAILED_HEAD,head_branch='main',event='schedule',path='.github/workflows/kakeibo-production.yml')
        if path==f'actions/runs/{recovery.AUTH_RUN}':
            value=dict(self.run(recovery.AUTH_RUN,'auth'),head_sha=recovery.AUTH_HEAD,display_title='amazon-auth-readonly-'+recovery.AUTH_HEAD)
            if self.auth_change=='failed':value['conclusion']='failure'
            if self.auth_change=='other_actor':value['actor']={'login':'other'}
            return value
        if path.startswith('compare/'):
            return dict(status='diverged' if self.auth_change=='lineage' else 'ahead',merge_base_commit={'sha':recovery.AUTH_HEAD})
        if path.startswith('contents/app/amazon_auth_diagnostic.py?ref='):
            return dict(sha='f'*40 if self.auth_change=='source' else recovery.AUTH_SOURCE_BLOB)
        if path==f'actions/runs/{recovery.AUTH_RUN}/jobs?per_page=100':
            steps=[dict(name='Diagnose existing Gmail OAuth without mail or state access',status='completed',conclusion='success'),
                dict(name=recovery.PROCESS_STEP,status='completed',conclusion='skipped')]
            if self.auth_change=='state_executed':steps[1]['conclusion']='success'
            return dict(total_count=1,jobs=[dict(id=recovery.AUTH_JOB,name='reconcile',status='completed',conclusion='success',
                runner_group_name='GitHub Actions',labels=['ubuntu-latest'],steps=steps)])
        if path.startswith('actions/workflows/'):
            value=super().get(path)
            # Historical release is a different, hash-pinned case, not a retry.
            old=LegacyGitHub(self.env,self.mode).run(17,'release')
            value['workflow_runs'] += [old,self.get(f'actions/runs/{recovery.AUTH_RUN}')]
            value['total_count']=len(value['workflow_runs']);return value
        return super().get(path)


@pytest.mark.parametrize('mode',['preview','release'])
def test_current_case_preserves_core_on_and_has_separate_one_attempt_boundary(mode):
    env,head=current_env(mode,'a'*64);github=GitHub(env,mode)
    recovery.boundary(env,head,github,mode,env['RECORD_SHA256'])
    github.previous_release=True
    if mode=='release':
        with pytest.raises(StateError):recovery.boundary(env,head,github,mode,env['RECORD_SHA256'])
    github.previous_release=False;github.competing=True
    with pytest.raises(StateError):recovery.boundary(env,head,github,mode,env['RECORD_SHA256'])


@pytest.mark.parametrize('change',['failed','other_actor','lineage','source','state_executed'])
def test_current_recovery_needs_the_actual_auth_only_success(change):
    env,head=current_env('preview','a'*64);github=GitHub(env,'preview');github.auth_change=change
    with pytest.raises(StateError):recovery.boundary(env,head,github,'preview',env['RECORD_SHA256'])


@pytest.mark.parametrize('key,value',[('CASE_RUN','47197420785'),('CASE_RUN','0'),('CASE_RUN','46166522669'),
    ('KAKEIBO_CORE_SCHEDULE_ENABLED','false'),('KAKEIBO_CARD_SCHEDULE_ENABLED','false'),
    ('CONFIRM',recovery.CONFIRM),('GITHUB_RUN_ATTEMPT','2'),('GOOGLE_GMAIL_TOKEN_JSON','synthetic-sensitive'),
    ('GITHUB_EVENT_NAME','schedule')])
def test_closed_case_cannot_adopt_another_case_or_authority(key,value):
    env,head=current_env('release','a'*64);github=GitHub(env,'release');env[key]=value
    with pytest.raises(StateError):recovery.boundary(env,head,github,'release',env['RECORD_SHA256'])


@pytest.mark.parametrize('mode',['preview','release'])
def test_current_two_marker_engine_preserves_files_checkpoint_and_peer_progress(current_case,mode):
    normal_delta(current_case,'bank',501)
    record,bindings,transports,observe,writer,allocated,_=current_case
    before={s:json.loads(t.raw) for s,t in transports.items()}
    result=recovery.recover(record,bindings,transports,observe,lambda:None,mode=mode,writer_factory=writer)
    assert result['success'] and result['financial_write_calls']==0
    if mode=='preview':assert not allocated and all(t.writes==(2 if s=='production_run' else 0) for s,t in transports.items())
    else:
        after={s:json.loads(t.raw) for s,t in transports.items()}
        native=deepcopy(before['amazon_gmail']);native.update(generation=176,phase='ready',attempt='')
        parent=deepcopy(before['production_run']);parent['generation']+=1;parent['sources']['amazon'].update(phase='ready',attempt='',error='')
        assert after==dict(amazon_gmail=native,production_run=parent) and allocated==list(recovery.TARGETS)
        with pytest.raises(StateError):recovery.recover(record,bindings,transports,observe,lambda:None,mode=mode,writer_factory=writer)


@pytest.mark.parametrize('source',recovery.TARGETS)
@pytest.mark.parametrize('failure',['before','after','corrupt'])
def test_current_partial_unknown_never_retries_or_rolls_back(current_case,source,failure):
    record,bindings,transports,observe,writer,allocated,_=current_case;transports[source].failure=failure;result={}
    with pytest.raises((StateError,TimeoutError)):
        recovery.recover(record,bindings,transports,observe,lambda:None,mode='release',writer_factory=writer,report=result)
    assert result[source]=='attempted_unknown' and transports[source].writes==1
    assert allocated==(['amazon_gmail'] if source=='amazon_gmail' else list(recovery.TARGETS))
    assert result['automatic_retry'] is result['rollback'] is False


def test_current_financial_drift_after_native_release_keeps_parent_barrier(current_case):
    current_case[6]['mutate_at']=5;result={}
    with pytest.raises(StateError):
        recovery.recover(current_case[0],current_case[1],current_case[2],current_case[3],lambda:None,
            mode='release',writer_factory=current_case[4],report=result)
    assert current_case[2]['amazon_gmail'].writes==1 and current_case[2]['production_run'].writes==0


def test_current_binding_swap_is_rejected_before_allocating_either_writer(current_case):
    record,bindings,transports,observe,writer,allocated,_=current_case
    swapped=dict(bindings,amazon_gmail=bindings['production_run'],production_run=bindings['amazon_gmail'])
    with pytest.raises(StateError):recovery.recover(record,swapped,transports,observe,lambda:None,mode='release',writer_factory=writer)
    assert not allocated and all(t.writes==0 for t in transports.values())


def test_current_auth_success_does_not_grant_state_release(current_case):
    record=current_case[0];env,head=current_env('release',recovery.digest(record));github=GitHub(env,'release')
    recovery.boundary(env,head,github,'release',env['RECORD_SHA256'])
    now=datetime.now(timezone.utc)
    att=dict(observed_at=now.isoformat(),approval={'expires_at':(now+timedelta(minutes=5)).isoformat()},
        main_sha=head,operation='release',financial_write_authority=False,state_release_authorized=False,record_sha256=recovery.digest(record))
    with pytest.raises(StateError):recovery.approval(att,record,env,'release',now,github)
    assert not current_case[5]


@pytest.mark.parametrize('change',['case','anchor','checkpoint','native','parent','financial'])
def test_changed_current_fixed_evidence_never_allocates_writer(current_case,change):
    record,bindings,transports,observe,writer,allocated,_=current_case
    if change=='case':record['failed_run']=recovery.FAILED_RUN
    elif change=='anchor':record['anchor']['checkpoint']='2026-12-02T01:14:36+09:00'
    elif change=='checkpoint':record['checkpoint']='2026-12-02T01:14:36+09:00'
    elif change=='financial':current_case[6]['changed']=True
    else:transports['amazon_gmail' if change=='native' else 'production_run'].raw+=b' '
    with pytest.raises(StateError):recovery.recover(record,bindings,transports,observe,lambda:None,mode='release',writer_factory=writer)
    assert not allocated


@pytest.mark.parametrize('mode',['preview','release'])
def test_current_actual_signed_entry_uses_existing_transport_and_no_financial_client(current_case,monkeypatch,tmp_path,mode):
    from app.private_state_bindings import wrap
    env,head,tree,key,att=signed(current_case,mode)
    env.update(CASE_RUN=str(recovery.CURRENT_FAILED_RUN),KAKEIBO_CORE_SCHEDULE_ENABLED='true',
        CONFIRM=recovery.case_pins(recovery.CURRENT_FAILED_RUN)['confirm'] if mode=='release' else '')
    github=GitHub(env,mode);receipt=dict(preview_receipt(current_case[0],env),case_run_id=recovery.CURRENT_FAILED_RUN)
    preview_proof(current_case[0],env,github,att,receipt)
    env.update(RUNNER_TEMP=str(tmp_path),PREVIEW_RECEIPT_PATH=str(tmp_path/'preview-receipt.json'),RECOVERY_CAPSULE=capsule(current_case[0],att,key))
    env['KAKEIBO_PROJECTION_FOLDER_ID']=wrap('KAKEIBO_PROJECTION_FOLDER_ID',current_case[0]['projection_folder_id'],json.loads(env['GOOGLE_SERVICE_ACCOUNT_JSON'])['private_key'])
    decoded=dict(env,KAKEIBO_STATE_FOLDER_ID=current_case[1]['amazon_gmail'].folder_id)
    for source,name in [('amazon_gmail','AMAZON_STATE_FILE_ID'),('production_run','KAKEIBO_RUN_LEDGER_FILE_ID'),('au_pay_card_gmail','AUPAY_CARD_STATE_FILE_ID'),('bank_pdf_drive','BANK_STATE_FILE_ID')]:decoded[name]=current_case[1][source].file_id
    monkeypatch.setattr(recovery.subprocess,'check_output',lambda command,**kw:(tree if 'HEAD^{tree}' in command else head)+'\n')
    monkeypatch.setattr(recovery,'ArtifactGitHub',lambda environment:github)
    monkeypatch.setattr('app.private_state_bindings.decode_environment',lambda environment:(decoded,''))
    monkeypatch.setattr('app.google_clients.read_only_drive_service',lambda:object())
    monkeypatch.setattr('app.google_clients.read_only_sheets_service',lambda:object())
    scopes=[];builds=[]
    monkeypatch.setattr('app.google_clients.credentials',lambda value:scopes.append(value) or object())
    monkeypatch.setattr('googleapiclient.discovery.build',lambda *args,**kw:builds.append(args) or object())
    monkeypatch.setattr(recovery,'DriveStateTransport',lambda service,binding:current_case[2].get(binding.source))
    monkeypatch.setattr(recovery,'observation',lambda *args:current_case[3]())
    result={};recovery.run(env,result)
    assert result['success'] and result['financial_write_calls']==0
    if mode=='preview':assert not scopes and not builds
    else:assert scopes==[['https://www.googleapis.com/auth/drive']]*2 and builds==[('drive','v3')]*2


def test_signed_current_record_cannot_cross_the_legacy_entry(current_case,monkeypatch):
    env,head,tree,key,att=signed(current_case,'preview')
    github=LegacyGitHub(env,'preview');env['RECOVERY_CAPSULE']=capsule(current_case[0],att,key)
    monkeypatch.setattr(recovery.subprocess,'check_output',lambda command,**kw:(tree if 'HEAD^{tree}' in command else head)+'\n')
    monkeypatch.setattr(recovery,'ArtifactGitHub',lambda environment:github)
    monkeypatch.setattr('app.google_clients.read_only_drive_service',lambda:pytest.fail('Google port before case binding'))
    with pytest.raises(StateError):recovery.run(env,{})


def test_existing_workflow_passes_closed_case_only_to_state_step():
    import yaml
    value=yaml.safe_load((Path(__file__).parents[1]/recovery.WORKFLOW).read_text(encoding='utf-8'))
    inputs=value.get('on',value.get(True))['workflow_dispatch']['inputs']
    assert inputs['case_run']['options']==['46166522669','47197420784'] and inputs['case_run']['default']=='46166522669'
    state,auth=[next(s for s in value['jobs']['reconcile']['steps'] if business_run(s)=='python -B -m app.'+name) for name in ('amazon_pending_recovery','amazon_auth_diagnostic')]
    assert state['env']['CASE_RUN']=="${{ inputs.case_run || '46166522669' }}" and 'CASE_RUN' not in auth['env']
    assert 'GOOGLE_GMAIL_TOKEN_JSON' not in state['env'] and 'GOOGLE_SERVICE_ACCOUNT_JSON' not in auth['env']
    assert value['concurrency']['group']=='kakeibo-production' and not value['concurrency']['cancel-in-progress']
