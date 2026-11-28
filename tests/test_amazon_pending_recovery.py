"""Synthetic memory transports only; production network is denied by conftest."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import base64
import json
import os
import zlib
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
        for s in recovery.SOURCES[2:]:proofs[s]=dict(sha256=recovery.digest(s),metadata_digest=recovery.digest([s,'meta']))
        return dict(raws=raws,proofs=proofs,protection={k:recovery.digest([k,controls['changed']]) for k in recovery.PROTECTION})
    initial = observe()
    record=dict(schema=1,failed_run=recovery.FAILED_RUN,checkpoint=recovery.CHECKPOINT,
        bindings={s:dict(spreadsheet_id=b.spreadsheet_id,folder_id=b.folder_id,file_id=b.file_id) for s,b in bindings.items()},
        projection_folder_id='synthetic-projection',before={s:recovery.sha(t.read()) for s,t in transports.items()},
        proofs=initial['proofs'],protection=initial['protection'])
    # Synthetic authority only; the production module pins the private audited record.
    monkeypatch.setattr(recovery,'AUDITED_RECORD_SHA256',recovery.digest(record))
    factories=[]
    def writer(source):factories.append(source);return transports[source]
    return record,bindings,transports,observe,writer,factories,controls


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
        if path.startswith('actions/runs/'):
            rid=int(path.rsplit('/',1)[1]);return self.run(rid,self.mode if rid==100 else 'preview')
        raise AssertionError(path)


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
    assert 'GEMINI_API_KEY' not in text and 'GOOGLE_GMAIL_TOKEN_JSON' not in text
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
def test_real_entry_capsule_and_existing_api_with_memory_google_transports(case,monkeypatch,mode):
    from app.private_state_bindings import wrap
    env,head,tree,key,att=signed(case,mode)
    env['RECOVERY_CAPSULE']=capsule(case[0],att,key)
    env['KAKEIBO_PROJECTION_FOLDER_ID']=wrap('KAKEIBO_PROJECTION_FOLDER_ID',case[0]['projection_folder_id'],json.loads(env['GOOGLE_SERVICE_ACCOUNT_JSON'])['private_key'])
    decoded=dict(env,KAKEIBO_STATE_FOLDER_ID=case[1]['amazon_gmail'].folder_id)
    for source,name in [('amazon_gmail','AMAZON_STATE_FILE_ID'),('production_run','KAKEIBO_RUN_LEDGER_FILE_ID'),
                        ('au_pay_card_gmail','AUPAY_CARD_STATE_FILE_ID'),('bank_pdf_drive','BANK_STATE_FILE_ID')]:
        decoded[name]=case[1][source].file_id
    monkeypatch.setattr(recovery.subprocess,'check_output',lambda command,**kw:(tree if 'HEAD^{tree}' in command else head)+'\n')
    monkeypatch.setattr(recovery,'GitHub',lambda environment:GitHub(environment,mode))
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
