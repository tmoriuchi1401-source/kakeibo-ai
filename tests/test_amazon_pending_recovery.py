from workflow_log_view import business_run
"""Synthetic memory transports only; production network is denied by conftest."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import base64
import json
import os
import zlib
import zipfile
import io
from pathlib import Path

import pytest

from app import amazon_pending_recovery as recovery
from app.aupay_card_recurring import SqliteRecurringRunState
from app.drive_run_state import StateBinding, StateError, envelope, snapshot
from app.production_ledger import initial_ledger


class Transport:
    def __init__(self, raw): self.raw, self.writes, self.failure = raw, 0, ''
    def read(self): return self.raw
    def write(self, raw):
        self.writes += 1
        if self.failure == 'before': raise TimeoutError('private body')
        self.raw = raw
        if self.failure == 'after': raise TimeoutError('private body')
        if self.failure == 'corrupt': self.raw = b'corrupt'


@pytest.fixture
def case(tmp_path,monkeypatch):
    bindings = {s:StateBinding(s,'synthetic-sheet','synthetic-folder','synthetic-'+str(i)+'-file') for i,s in enumerate(recovery.SOURCES)}
    directory = tmp_path/'state'
    state = SqliteRecurringRunState(directory/'recurring.sqlite3',repo_root=tmp_path/'repo')
    state.record(dict(run_id='seed',status='complete',source_window_start='2026-11-13T01:40:06+09:00',
                      source_window_end=recovery.CHECKPOINT),advance_checkpoint=True)
    native = envelope(bindings['amazon_gmail'],snapshot(directory,bindings['amazon_gmail']),generation=159,phase='pending',attempt='a'*32)
    parent = json.loads(initial_ledger(bindings['production_run']));parent['generation']=1447
    parent['sources']['amazon'].update(phase='pending',attempt='b'*32,error='source_execution_failed',counts={'found':7,'catch_up_pending':1})
    transports = {'amazon_gmail':Transport(native),'production_run':Transport(recovery.encode(parent))}
    controls = dict(changed=False, observations=0, mutate_at=None)
    def observe():
        controls['observations'] += 1
        if controls['mutate_at'] == controls['observations']:controls['changed']=True
        raws = {s:t.read() for s,t in transports.items()}
        proofs = {s:dict(sha256=recovery.sha(raw),metadata_digest=recovery.digest([s,transports[s].writes])) for s,raw in raws.items()}
        for s in recovery.SOURCES[2:]:proofs[s]=controls.get('peer_proofs',{}).get(s,dict(sha256=recovery.digest(s),metadata_digest=recovery.digest([s,'meta'])))
        protection={k:recovery.digest([k,controls['changed']]) for k in recovery.PROTECTION}
        protection.update(controls.get('protection_overrides',{}))
        protection['peers']=recovery.digest({s:proofs[s]['sha256'] for s in recovery.SOURCES[2:]})
        return dict(raws=raws,proofs=proofs,protection=protection)
    initial = observe()
    record=dict(schema=1,failed_run=recovery.FAILED_RUN,checkpoint=recovery.CHECKPOINT,
        bindings={s:dict(spreadsheet_id=b.spreadsheet_id,folder_id=b.folder_id,file_id=b.file_id) for s,b in bindings.items()},
        projection_folder_id='synthetic-projection',before={s:recovery.sha(t.read()) for s,t in transports.items()},
        proofs=initial['proofs'],protection=initial['protection'])
    # Synthetic authority only; the production module pins the private audited record.
    monkeypatch.setattr(recovery,'AUDITED_RECORD_SHA256',recovery.digest(record))
    monkeypatch.setattr(recovery,'AMAZON_NATIVE_SHA256',recovery.sha(native))
    monkeypatch.setattr(recovery,'AMAZON_PARENT_SHA256',recovery.digest(parent['sources']['amazon']))
    anchor=deepcopy(record);record.update(schema=2,anchor=anchor,audits=[],scheduled_observations=[])
    factories=[]
    def writer(source):factories.append(source);return transports[source]
    return record,bindings,transports,observe,writer,factories,controls


def normal_delta(case,source,run_id):
    record,_,transports,observe,_,_,controls=case
    before=recovery.fingerprint(deepcopy(record['anchor']));current=json.loads(transports['production_run'].raw)
    pb=deepcopy(record['audits'][0]['parent_before']) if record['audits'] else current
    pa=deepcopy(current);pa['generation']+=2
    pa['sources'][source].update(counts={'found':1,'written':1,'failure':0},last_success='2026-11-29T01:00:00+00:00')
    transports['production_run'].raw=recovery.encode(pa);transports['production_run'].writes+=2
    native=recovery.NORMAL[source][0]
    controls.setdefault('peer_proofs',{})[native]=dict(sha256=recovery.digest([source,run_id,'native']),metadata_digest=recovery.digest([run_id,'metadata']))
    controls['protection_overrides']={k:recovery.digest([source,run_id,k]) for k in ('financial','documents')}
    snap=observe();after=dict(before={s:recovery.sha(snap['raws'][s]) for s in recovery.TARGETS},proofs=snap['proofs'],protection=snap['protection'])
    audit=dict(source=source,run_id=run_id,job_id=run_id+1000,before=before,after=after,parent_before=pb,parent_after=pa,
        independent_readback=True,business_delta_verified=True,protected_history_preserved=True,unexplained_changes=False,
        evidence_sha256=recovery.digest([run_id,'independently verified business delta']))
    record['audits'].append(audit);record.update(after)
    for item in record['audits']:
        item['after']=deepcopy(after);item['parent_after']=deepcopy(pa)
    return audit


def test_normal_card_bank_updates_accept_latest_signed_baseline_and_preserve_parent(case):
    normal_delta(case,'aupay_card',501);normal_delta(case,'bank',502)
    before=json.loads(case[2]['production_run'].read());assert before['generation']==1451
    result=invoke(case,'release');after=json.loads(case[2]['production_run'].read())
    expected=deepcopy(before);expected['generation']+=1;expected['sources']['amazon'].update(phase='ready',attempt='',error='')
    assert result['success'] and after==expected and after['generation']==1452
    assert all(after['sources'][s]==before['sources'][s] for s in before['sources'] if s!='amazon')


def test_multiple_unattended_runs_need_only_anchor_and_latest_independent_snapshots(case):
    for source,rid in [('aupay_card',501),('bank',502),('aupay_card',503)]:normal_delta(case,source,rid)
    assert len({recovery.digest(a['before']) for a in case[0]['audits']})==1
    assert len({recovery.digest(a['after']) for a in case[0]['audits']})==1
    assert invoke(case)['success'] and not case[5]
    case[0]['audits'].pop() # An unexplained normal-looking parent generation cannot pass.
    with pytest.raises(StateError):invoke(case)


@pytest.mark.parametrize('change',['gap','unknown_source','amazon','other_parent','rules','acl','unexplained','unaudited'])
def test_unknown_changes_cannot_be_excused_by_a_normal_run(case,change):
    audit=normal_delta(case,'aupay_card',501)
    if change=='gap':audit['before']['before']['production_run']='f'*64
    elif change=='unknown_source':audit['source']='auto_expense'
    elif change=='amazon':audit['parent_after']['sources']['amazon']['counts']['found']+=1
    elif change=='other_parent':audit['parent_after']['sources']['bank']['counts']['found']=999
    elif change in ('rules','acl'):audit['after']['protection'][change]='f'*64
    elif change=='unexplained':audit['unexplained_changes']=True
    else:case[0]['audits']=[]
    with pytest.raises(StateError):invoke(case,'release')
    assert not case[5]


def test_arbitrary_new_record_is_rejected_even_with_same_failed_run_and_generation(case):
    record=deepcopy(case[0]);record['protection']['financial']='e'*64
    with pytest.raises(StateError):recovery.validate_record(record)


def invoke(case,mode='preview',guard=lambda:None,report=None):
    record,bindings,transports,observe,writer,_,_=case
    return recovery.recover(record,bindings,transports,observe,guard,mode=mode,writer_factory=writer,report=report)


def test_preview_derives_existing_api_result_with_zero_writer_allocation(case):
    old={s:t.read() for s,t in case[2].items()}
    result=invoke(case)
    assert result['success'] and result['state_write_requests']==0
    assert not case[5] and all(t.writes==0 for t in case[2].values())
    assert old=={s:t.read() for s,t in case[2].items()}


def test_release_only_clears_two_pending_markers_preserving_all_content(case):
    before={s:json.loads(t.read()) for s,t in case[2].items()}
    result=invoke(case,'release')
    after={s:json.loads(t.read()) for s,t in case[2].items()}
    expected_native=deepcopy(before['amazon_gmail']);expected_native.update(generation=160,phase='ready',attempt='')
    expected_parent=deepcopy(before['production_run']);expected_parent['generation']=1448
    expected_parent['sources']['amazon'].update(phase='ready',attempt='',error='')
    assert after==dict(amazon_gmail=expected_native,production_run=expected_parent)
    assert result['state_write_requests']==2 and result['financial_write_calls']==0
    assert case[5]==list(recovery.TARGETS) and all(t.writes==1 for t in case[2].values())
    with pytest.raises(StateError):invoke(case,'release')
    assert all(t.writes==1 for t in case[2].values())


@pytest.mark.parametrize('source',['amazon_gmail','production_run'])
@pytest.mark.parametrize('failure',['before','after','corrupt'])
def test_unknown_write_stops_without_retry_or_rollback(case,source,failure):
    case[2][source].failure=failure;report={}
    with pytest.raises((StateError,TimeoutError)):invoke(case,'release',report=report)
    assert report[source]=='attempted_unknown' and case[2][source].writes==1
    assert case[5]==(['amazon_gmail'] if source=='amazon_gmail' else list(recovery.TARGETS))
    assert report['automatic_retry'] is report['rollback'] is False


@pytest.mark.parametrize('mutation',['financial','metadata','binding','checkpoint','generation','peer_pending'])
def test_changed_evidence_never_allocates_writer(case,mutation):
    record,bindings,transports,_,_,_,controls=case
    if mutation=='financial':controls['changed']=True
    elif mutation=='metadata':record['proofs']['amazon_gmail']['metadata_digest']='f'*64
    elif mutation=='binding':record['bindings']['amazon_gmail']['file_id']='other-fixed-file'
    elif mutation=='checkpoint':record['checkpoint']='2026-11-17T01:40:06+09:00'
    else:
        parent=json.loads(transports['production_run'].raw)
        if mutation=='generation':parent['generation']+=1
        else:parent['sources']['bank'].update(phase='pending',attempt='c'*32)
        transports['production_run'].raw=recovery.encode(parent)
    with pytest.raises(StateError):invoke(case,'release')
    assert not case[5] and all(t.writes==0 for t in transports.values())


def test_financial_drift_after_first_release_preserves_parent_barrier(case):
    # Initial fixture observation=1; recover preflight=2, recheck=3,
    # native prewrite=4 and independent postwrite observation=5.
    case[6]['mutate_at']=5
    with pytest.raises(StateError):invoke(case,'release')
    assert case[2]['amazon_gmail'].writes==1 and case[2]['production_run'].writes==0
    assert json.loads(case[2]['production_run'].read())['sources']['amazon']['phase']=='pending'


def test_competing_run_between_writes_stops_second_target(case):
    calls=[]
    def guard():
        calls.append(1)
        if len(calls)==4:raise StateError('competing_run')
    with pytest.raises(StateError):invoke(case,'release',guard)
    assert case[5]==['amazon_gmail'] and case[2]['production_run'].writes==0


def environment(mode,record_hash):
    head='d'*40
    env=dict(recovery.FLAGS,GITHUB_ACTIONS='true',RUNNER_ENVIRONMENT='github-hosted',RUNNER_OS='Linux',
        GITHUB_REPOSITORY=recovery.REPO,GITHUB_EVENT_NAME='workflow_dispatch',GITHUB_REF='refs/heads/main',
        GITHUB_ACTOR=recovery.REPO.split('/')[0],GITHUB_TRIGGERING_ACTOR=recovery.REPO.split('/')[0],
        GITHUB_RUN_ATTEMPT='1',EXPECTED_SHA=head,GITHUB_SHA=head,GITHUB_WORKFLOW_SHA=head,KAKEIBO_VALIDATED_MAIN_SHA=head,
        GITHUB_WORKFLOW_REF=f'{recovery.REPO}/{recovery.WORKFLOW}@refs/heads/main',KAKEIBO_CORE_SCHEDULE_ENABLED='false',
        KAKEIBO_CARD_SCHEDULE_ENABLED='true',GITHUB_RUN_ID='100',RECORD_SHA256=record_hash,
        CONFIRM=recovery.CONFIRM if mode=='release' else '')
    return env,head


class GitHub:
    def __init__(self,env,mode):
        self.env,self.mode,self.previous_release,self.competing=env,mode,False,False
    def run(self,rid,mode):
        return dict(id=rid,head_sha=self.env['GITHUB_SHA'],head_branch='main',run_attempt=1,event='workflow_dispatch',
            status='in_progress' if rid==100 else 'completed',conclusion=None if rid==100 else 'success',
            path=recovery.WORKFLOW,display_title=recovery.title(mode,self.env['RECORD_SHA256']),
            actor={'login':self.env['GITHUB_ACTOR']},triggering_actor={'login':self.env['GITHUB_ACTOR']})
    def get(self,path):
        if path=='git/ref/heads/main':return {'object':{'sha':self.env['GITHUB_SHA']}}
        if path==f'actions/runs/{recovery.FAILED_RUN}':
            return dict(id=recovery.FAILED_RUN,status='completed',conclusion='failure',run_attempt=1,head_sha=recovery.FAILED_HEAD,
                        head_branch='main',event='workflow_dispatch',path='.github/workflows/kakeibo-production.yml')
        if path.startswith('actions/runs?status='):
            runs=[self.run(100,self.mode)] if 'status=in_progress&' in path else []
            if self.competing:runs.append(self.run(200,'release'))
            return dict(total_count=len(runs),workflow_runs=runs)
        if path.startswith('actions/workflows/'):
            runs=[self.run(100,self.mode),self.run(99,'preview')]
            if self.previous_release:runs.append(self.run(98,'release'))
            return dict(total_count=len(runs),workflow_runs=runs)
        if '/jobs?' in path:
            rid=int(path.split('/')[2])
            job=dict(id=990,name='reconcile',status='completed',conclusion='success',runner_group_name='GitHub Actions',labels=['ubuntu-latest'],
                steps=[dict(name=n,status='completed',conclusion='success') for n in (recovery.PROCESS_STEP,recovery.RECEIPT_STEP)])
            return dict(total_count=1,jobs=[job])
        if '/artifacts?' in path:
            return dict(total_count=1,artifacts=[dict(id=991,name='amazon-preview-99',expired=False,size_in_bytes=len(self.archive),
                workflow_run=dict(id=99,head_sha=self.env['GITHUB_SHA']))])
        if path.startswith('actions/runs/'):
            rid=int(path.rsplit('/',1)[1]);return self.run(rid,self.mode if rid==100 else 'preview')
        raise AssertionError(path)
    def artifact_bytes(self,artifact_id):return self.archive


def preview_receipt(record,env):
    return dict(schema=1,case_run_id=recovery.FAILED_RUN,run_id=99,head_sha=env['GITHUB_SHA'],record_sha256=recovery.digest(record),
        success=True,stage='complete',mode='preview',state_write_requests=0,financial_write_calls=0,independent_readback=True,
        before_snapshot_sha256=recovery.digest(recovery.fingerprint(record)),after_snapshot_sha256=recovery.digest(recovery.fingerprint(record)),
        amazon_gmail='not_attempted',production_run='not_attempted')


def preview_proof(record,env,github,att,receipt=None):
    receipt=preview_receipt(record,env) if receipt is None else receipt
    data=io.BytesIO()
    with zipfile.ZipFile(data,'w') as archive:archive.writestr('preview-receipt.json',recovery.encode(receipt))
    github.archive=data.getvalue()
    att.update(preview_job_id=990,preview_artifact_sha256=recovery.sha(github.archive),preview_receipt_sha256=recovery.digest(receipt),
        preview_independent_readback=True,preview_independent_snapshot_sha256=recovery.digest(recovery.fingerprint(record)))


@pytest.mark.parametrize('failure',['job_skip','step_skip','step_missing','artifact_skip','write','readback','snapshot','independent','bool_count','numeric_success'])
def test_workflow_success_alone_is_not_preview_evidence(case,failure):
    record=case[0];env,_=environment('release',recovery.digest(record));github=GitHub(env,'release')
    now=datetime.now(timezone.utc);att=dict(observed_at=now.isoformat(),approval={'expires_at':(now+timedelta(minutes=5)).isoformat()},
        main_sha=env['GITHUB_SHA'],operation='release',financial_write_authority=False,state_release_authorized=True,
        record_sha256=recovery.digest(record),preview_run_id=99)
    receipt=preview_receipt(record,env)
    if failure=='write':receipt['state_write_requests']=1
    elif failure=='bool_count':receipt['state_write_requests']=False
    elif failure=='numeric_success':receipt['success']=1
    elif failure=='readback':receipt['independent_readback']=False
    elif failure=='snapshot':receipt['after_snapshot_sha256']='f'*64
    preview_proof(record,env,github,att,receipt)
    if failure=='independent':att['preview_independent_readback']=False
    original=github.get
    def get(path):
        value=original(path)
        if '/jobs?' in path:
            job=value['jobs'][0]
            if failure=='job_skip':job['conclusion']='skipped'
            elif failure=='step_skip':job['steps'][0]['conclusion']='skipped'
            elif failure=='step_missing':job['steps']=job['steps'][1:]
            elif failure=='artifact_skip':job['steps'][1]['conclusion']='skipped'
        return value
    github.get=get
    with pytest.raises(StateError):recovery.approval(att,record,env,'release',now,github)


def test_many_failed_previews_do_not_consume_release_but_old_release_on_later_page_does():
    env,head=environment('release','a'*64);github=GitHub(env,'release')
    rows=[github.run(100,'release')]+[dict(github.run(i,'preview'),conclusion='failure',run_attempt=2) for i in range(200,330)]
    original=github.get
    def get(path):
        if path.startswith('actions/workflows/'):
            page=int(path.rsplit('page=',1)[1]);return dict(total_count=len(rows),workflow_runs=rows[(page-1)*100:page*100])
        return original(path)
    github.get=get
    recovery.boundary(env,head,github,'release',env['RECORD_SHA256'])
    rows.append(github.run(99,'release'))
    with pytest.raises(StateError):recovery.boundary(env,head,github,'release',env['RECORD_SHA256'])


def test_late_target_change_is_rejected_by_existing_compare_before_write(case):
    target=case[2]['amazon_gmail'];original=target.read;calls=[]
    def writer(source):
        if source=='amazon_gmail':
            def read():
                calls.append(1)
                if len(calls)==2:target.raw=target.raw+b' '
                return original()
            target.read=read
        return target
    record,bindings,transports,observe,_,_,_=case
    with pytest.raises(StateError):
        recovery.recover(record,bindings,transports,observe,lambda:None,mode='release',writer_factory=writer)
    assert target.writes==0 and case[2]['production_run'].writes==0


@pytest.mark.parametrize('change',[None,'skip','wrong_step','manual','wrong_path','unrelated_head'])
def test_normal_delta_requires_actual_scheduled_job_step_and_main_lineage(case,change):
    normal_delta(case,'aupay_card',501)
    env,head=environment('preview',recovery.digest(case[0]));github=GitHub(env,'preview')
    def get(path):
        if path=='actions/runs/501':
            run=github.run(501,'preview');run.update(event='schedule',path=recovery.NORMAL['aupay_card'][1])
            if change=='manual':run['event']='workflow_dispatch'
            if change=='wrong_path':run['path']='unknown.yml'
            if change=='unrelated_head':run['head_sha']='f'*40
            return run
        if '/jobs?' in path:
            job=dict(id=1501,name='apply',status='completed',conclusion='success',runner_group_name='GitHub Actions',labels=['ubuntu-24.04'],
                steps=[dict(name=recovery.NORMAL['aupay_card'][3],status='completed',conclusion='skipped' if change=='skip' else 'success')])
            if change=='wrong_step':job['steps'][0]['name']='Checkout only'
            return dict(total_count=1,jobs=[job])
        if path.startswith('compare/'):return dict(status='diverged',merge_base_commit={'sha':'a'*40})
        raise AssertionError(path)
    if change is None:recovery.scheduled_evidence(case[0],type('Reader',(),{'get':staticmethod(get)})(),head)
    else:
        with pytest.raises(StateError):recovery.scheduled_evidence(case[0],type('Reader',(),{'get':staticmethod(get)})(),head)


def test_failed_scheduled_zero_effect_is_observation_not_delta_authority(case):
    record=case[0];audit=dict(source='aupay_card',run_id=501,job_id=1501,snapshot=recovery.fingerprint(deepcopy(record)),
        independent_readback=True,write_zero_verified=True,evidence_sha256=recovery.digest('zero-effect audit'))
    record['scheduled_observations'].append(audit)
    recovery.validate_record(record)
    env,head=environment('preview',recovery.digest(record));github=GitHub(env,'preview')
    def get(path):
        if path=='actions/runs/501':
            run=github.run(501,'preview');run.update(event='schedule',path=recovery.NORMAL['aupay_card'][1],conclusion='failure');return run
        if '/jobs?' in path:return dict(total_count=1,jobs=[dict(id=1501,name='apply',status='completed',conclusion='failure')])
        raise AssertionError(path)
    recovery.scheduled_evidence(record,type('Reader',(),{'get':staticmethod(get)})(),head)
    record['protection']['financial']='e'*64
    with pytest.raises(StateError):recovery.validate_record(record)


def test_artifact_download_does_not_forward_github_token_to_signed_url(monkeypatch):
    class Response:
        def __init__(self,status,location=None):self.status_code=status;self.headers={'Location':location} if location else {}
        def close(self):pass
        def iter_content(self,size):yield b'zip-bytes'
    calls=[]
    def get(url,**kwargs):
        calls.append((url,kwargs));return Response(302,'https://example.invalid/signed') if len(calls)==1 else Response(200)
    monkeypatch.setattr('requests.get',get)
    reader=recovery.ArtifactGitHub({'GH_TOKEN':'synthetic-token'})
    assert reader.artifact_bytes(10)==b'zip-bytes'
    assert calls[0][1]['headers']['Authorization']=='Bearer synthetic-token' and 'headers' not in calls[1][1]


@pytest.mark.parametrize('mode',['preview','release'])
def test_owner_hosted_boundary_and_consumed_dispatch(mode):
    env,head=environment(mode,'a'*64);github=GitHub(env,mode)
    recovery.boundary(env,head,github,mode,env['RECORD_SHA256'])
    if mode=='release':
        github.previous_release=True
        with pytest.raises(StateError):recovery.boundary(env,head,github,mode,env['RECORD_SHA256'])
    github.previous_release=False;github.competing=True
    with pytest.raises(StateError):recovery.boundary(env,head,github,mode,env['RECORD_SHA256'])


@pytest.mark.parametrize('key,value',[('GITHUB_RUN_ATTEMPT','2'),('GITHUB_EVENT_NAME','schedule'),('GITHUB_ACTOR','other'),
    ('RUNNER_ENVIRONMENT','self-hosted'),('KAKEIBO_CORE_SCHEDULE_ENABLED','true'),('KAKEIBO_CARD_SCHEDULE_ENABLED','false'),
    ('KAKEIBO_VALIDATED_MAIN_SHA','e'*40),('CONFIRM','APPLY'),('ACTIONS_STEP_DEBUG','true')])
def test_boundary_denies_wrong_authority(key,value):
    env,head=environment('release','a'*64);github=GitHub(env,'release');env[key]=value
    with pytest.raises(StateError):recovery.boundary(env,head,github,'release',env['RECORD_SHA256'])


def test_preview_approval_cannot_release_and_expired_or_future_evidence_denied(case):
    record=case[0];env,_=environment('release',recovery.digest(record));github=GitHub(env,'release')
    now=datetime.now(timezone.utc)
    att=dict(observed_at=now.isoformat(),approval={'expires_at':(now+timedelta(minutes=5)).isoformat()},
        main_sha=env['GITHUB_SHA'],operation='release',financial_write_authority=False,state_release_authorized=True,
        record_sha256=recovery.digest(record),preview_run_id=99)
    preview_proof(record,env,github,att)
    recovery.approval(att,record,env,'release',now,github)
    for patch in [dict(state_release_authorized=False),dict(operation='preview'),dict(financial_write_authority=True),
                  dict(observed_at=(now+timedelta(seconds=1)).isoformat()),dict(observed_at=(now-timedelta(seconds=901)).isoformat()),
                  dict(approval={'expires_at':now.isoformat()})]:
        with pytest.raises(StateError):recovery.approval(dict(att,**patch),record,env,'release',now,github)


def test_expiry_does_not_cancel_started_bounded_completion_but_live_checks_continue():
    report={s:'not_attempted' for s in recovery.TARGETS};calls=[];expired=[False]
    def permission():
        if expired[0]:raise StateError('expired')
        calls.append('approval')
    guard=recovery.authorization_guard(lambda:calls.append('live'),permission,report)
    guard();expired[0]=True
    with pytest.raises(StateError):guard()
    report['amazon_gmail']='attempted_unknown';guard()
    assert calls==['live','approval','live','live']


def test_workflow_is_manual_main_only_and_has_shared_lock_no_financial_secrets():
    text=(Path(__file__).resolve().parents[1]/recovery.WORKFLOW).read_text()
    assert 'schedule:' not in text and 'workflow_dispatch:' in text and 'default: preview' in text
    assert 'group: kakeibo-production' in text and 'cancel-in-progress: false' in text and 'queue: max' in text
    assert 'GEMINI_API_KEY' not in text
    # Gmail auth is isolated to the explicitly selected, state-free diagnostic.
    import yaml
    workflow=yaml.safe_load(text)
    steps=workflow['jobs']['reconcile']['steps']
    state=next(s for s in steps if business_run(s)=='python -B -m app.amazon_pending_recovery')
    assert 'GOOGLE_GMAIL_TOKEN_JSON' not in state['env']
    assert state['if']=="${{ inputs.mode != 'auth' }}"
    assert 'github.run_attempt == 1' in text and "github.ref == 'refs/heads/main'" in text


def test_public_failure_diagnostic_has_no_exception_text(monkeypatch,capsys):
    monkeypatch.setattr(recovery,'run',lambda *a:(_ for _ in ()).throw(ValueError('private@example.invalid SECRET HTTP BODY')))
    with pytest.raises(SystemExit):recovery.main()
    text=capsys.readouterr().out;report=json.loads(text)
    assert not report['success'] and not report['partial_or_unknown']
    assert 'SECRET' not in text and 'private@' not in text and report['financial_write_calls']==0


def capsule(record,att,key):
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    b64=lambda v:base64.b64encode(v).decode()
    signature=key.sign(recovery.encode(att),padding.PSS(mgf=padding.MGF1(hashes.SHA256()),salt_length=padding.PSS.MAX_LENGTH),hashes.SHA256())
    value=dict(record=b64(recovery.encode(record)),attestation=att,signature=b64(signature))
    aes=AESGCM.generate_key(bit_length=256);nonce=os.urandom(12)
    sealed=dict(key=b64(key.public_key().encrypt(aes,padding.OAEP(mgf=padding.MGF1(hashes.SHA256()),algorithm=hashes.SHA256(),label=recovery.LABEL))),
        nonce=b64(nonce),data=b64(AESGCM(aes).encrypt(nonce,zlib.compress(recovery.encode(value)),recovery.LABEL)))
    return b64(recovery.encode(sealed))


def signed(case,mode):
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.hazmat.primitives import serialization
    key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
    record=case[0];env,head=environment(mode,recovery.digest(record));now=datetime.now(timezone.utc)
    tree='e'*40
    att=dict(owner_approved=True,scope='amazon_pending_state_'+mode,code_tree_sha256=tree,
        observed_at=now.isoformat(),approval={'expires_at':(now+timedelta(minutes=5)).isoformat()},
        main_sha=head,operation=mode,financial_write_authority=False,state_release_authorized=mode=='release',
        record_sha256=recovery.digest(record),preview_run_id=99)
    private=key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()).decode()
    env.update(MODE=mode,GOOGLE_SERVICE_ACCOUNT_JSON=json.dumps({'private_key':private}),
        SPREADSHEET_ID=case[1]['amazon_gmail'].spreadsheet_id)
    return env,head,tree,key,att


@pytest.mark.parametrize('mode',['preview','release'])
def test_real_entry_capsule_and_existing_api_with_memory_google_transports(case,monkeypatch,tmp_path,mode):
    from app.private_state_bindings import wrap
    env,head,tree,key,att=signed(case,mode)
    github=GitHub(env,mode);preview_proof(case[0],env,github,att)
    env.update(RUNNER_TEMP=str(tmp_path),PREVIEW_RECEIPT_PATH=str(tmp_path/'preview-receipt.json'))
    env['RECOVERY_CAPSULE']=capsule(case[0],att,key)
    env['KAKEIBO_PROJECTION_FOLDER_ID']=wrap('KAKEIBO_PROJECTION_FOLDER_ID',case[0]['projection_folder_id'],json.loads(env['GOOGLE_SERVICE_ACCOUNT_JSON'])['private_key'])
    decoded=dict(env,KAKEIBO_STATE_FOLDER_ID=case[1]['amazon_gmail'].folder_id)
    for source,name in [('amazon_gmail','AMAZON_STATE_FILE_ID'),('production_run','KAKEIBO_RUN_LEDGER_FILE_ID'),
                        ('au_pay_card_gmail','AUPAY_CARD_STATE_FILE_ID'),('bank_pdf_drive','BANK_STATE_FILE_ID')]:
        decoded[name]=case[1][source].file_id
    monkeypatch.setattr(recovery.subprocess,'check_output',lambda command,**kw:(tree if 'HEAD^{tree}' in command else head)+'\n')
    monkeypatch.setattr(recovery,'ArtifactGitHub',lambda environment:github)
    monkeypatch.setattr('app.private_state_bindings.decode_environment',lambda environment:(decoded,''))
    monkeypatch.setattr('app.google_clients.read_only_drive_service',lambda:object())
    monkeypatch.setattr('app.google_clients.read_only_sheets_service',lambda:object())
    scopes=[];builds=[]
    monkeypatch.setattr('app.google_clients.credentials',lambda value:scopes.append(value) or object())
    monkeypatch.setattr('googleapiclient.discovery.build',lambda *args,**kw:builds.append(args) or object())
    monkeypatch.setattr(recovery,'DriveStateTransport',lambda service,binding:case[2].get(binding.source))
    monkeypatch.setattr(recovery,'observation',lambda *args:case[3]())
    report={s:'not_attempted' for s in recovery.TARGETS}
    recovery.run(env,report)
    assert report['success'] and report['financial_write_calls']==0
    if mode=='preview':
        assert not scopes and not builds and all(t.writes==0 for t in case[2].values())
    else:
        assert scopes==[['https://www.googleapis.com/auth/drive']]*2
        assert builds==[('drive','v3')]*2 and all(t.writes==1 for t in case[2].values())


@pytest.mark.parametrize('change',['scope','approval','tree','record','expiry','key'])
def test_shared_capsule_rejects_substitution_for_this_recovery(case,change):
    env,head,tree,key,att=signed(case,'preview');record=deepcopy(case[0]);decode_key=key
    if change=='scope':att['scope']='amazon_pending_state_release'
    elif change=='approval':att['owner_approved']=False
    elif change=='tree':att['code_tree_sha256']='f'*40
    elif change=='record':record['failed_run']+=1;att['record_sha256']=recovery.digest(record)
    elif change=='expiry':att['approval']['expires_at']=(datetime.now(timezone.utc)-timedelta(seconds=1)).isoformat()
    else:
        from cryptography.hazmat.primitives.asymmetric import rsa
        decode_key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
    sealed=capsule(record,att,key)
    with pytest.raises(Exception):
        recovery.decode_capsule(sealed,decode_key,tree,datetime.now(timezone.utc),label=recovery.LABEL,
            scope='amazon_pending_state_preview',max_ttl=900,record_validator=recovery.validate_record)
    assert not case[5] and all(t.writes==0 for t in case[2].values())
