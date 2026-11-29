"""Synthetic partial-state recovery through real ledger/capsule/entry boundaries."""
from copy import deepcopy
from datetime import datetime,timedelta,timezone
from pathlib import Path
import base64,io,json,os,zipfile,zlib
import pytest
from app import amazon_parent_pending_recovery as parent
from app import amazon_pending_recovery as base
from app import amazon_recovery_diagnostics as diag
from app.drive_run_state import StateError
from app.aupay_card_window_preview import Stop
from test_amazon_pending_recovery import case,normal_delta,environment

@pytest.fixture
def partial(case,monkeypatch):
    record,bindings,transports,observe,_,_,controls=case
    after=base.proposed(record,{s:t.read() for s,t in transports.items()},bindings)
    transports['amazon_gmail'].raw=after['amazon_gmail']
    snap=observe()
    anchor=dict(schema=1,case_run_id=parent.CASE_RUN,checkpoint=base.CHECKPOINT,bindings=record['bindings'],
        projection_folder_id=record['projection_folder_id'],before={s:base.sha(snap['raws'][s]) for s in base.TARGETS},
        proofs=snap['proofs'],protection=snap['protection'])
    monkeypatch.setattr(parent,'PARTIAL_ANCHOR_SHA256',base.digest(anchor))
    monkeypatch.setattr(parent,'NATIVE160_SHA256',base.sha(after['amazon_gmail']))
    record=dict(anchor,anchor=deepcopy(anchor),audits=[],scheduled_observations=[])
    allocated=[]
    def writer():allocated.append('production_run');return transports['production_run']
    def forbidden(payload):pytest.fail('native160 writer entered')
    transports['amazon_gmail'].write=forbidden
    return record,bindings,transports,observe,writer,allocated,controls

def invoke(partial,mode='preview',guard=lambda:None,report=None):
    record,bindings,_,observe,writer,_,_=partial
    return parent.recover(record,bindings,observe,guard,mode=mode,writer_factory=writer,report=report)

def test_partial_state_preview_allocates_no_writer_and_changes_nothing(partial):
    before={s:t.read() for s,t in partial[2].items()}
    report=invoke(partial)
    assert report['success'] and report['state_write_requests']==report['native_write_requests']==report['financial_write_calls']==0
    assert not partial[5] and before=={s:t.read() for s,t in partial[2].items()}

def test_parent_only_real_api_matches_exact_deepcopy_and_no_native_write(partial):
    native=partial[2]['amazon_gmail'].read();before=json.loads(partial[2]['production_run'].read())
    expected=deepcopy(before);expected['generation']+=1;expected['sources']['amazon'].update(phase='ready',attempt='',error='')
    report=invoke(partial,'release')
    assert partial[2]['production_run'].read()==base.encode(expected)
    assert partial[2]['amazon_gmail'].read()==native and partial[2]['amazon_gmail'].writes==0
    assert partial[5]==['production_run'] and report['state_write_requests']==1 and report['native_write_requests']==0
    with pytest.raises(StateError):invoke(partial,'release')
    assert partial[2]['production_run'].writes==1 and partial[5]==['production_run']

def test_normal_card_bank_runs_rebase_from_partial_anchor_and_keep_every_other_field(partial):
    normal_delta(partial,'bank',501);normal_delta(partial,'aupay_card',502)
    before=json.loads(partial[2]['production_run'].read());native=partial[2]['amazon_gmail'].read()
    assert before['generation']==1451
    report=invoke(partial,'release');after=json.loads(partial[2]['production_run'].read())
    expected=deepcopy(before);expected['generation']+=1;expected['sources']['amazon'].update(phase='ready',attempt='',error='')
    assert report['success'] and after==expected and partial[2]['amazon_gmail'].read()==native

@pytest.mark.parametrize('category',['financial','documents','rules','acl','peers'])
def test_each_protection_fingerprint_refuses_before_writer_with_fixed_code(partial,category):
    observe=partial[3]
    def changed():
        snap=observe();snap['protection'][category]='f'*64;return snap
    with pytest.raises(StateError) as caught:
        parent.recover(partial[0],partial[1],changed,lambda:None,mode='release',writer_factory=partial[4])
    assert diag.failure_summary(caught.value)['guard_code']=='AP_PRE_PROTECTION_'+category.upper()
    assert not partial[5]

@pytest.mark.parametrize('source',['amazon_gmail','production_run'])
def test_state_payload_and_metadata_drift_are_distinct_and_never_ignored(partial,source):
    observe=partial[3]
    def changed():
        snap=observe();snap['proofs'][source]['metadata_digest']='f'*64;return snap
    with pytest.raises(StateError) as caught:
        parent.recover(partial[0],partial[1],changed,lambda:None,mode='release',writer_factory=partial[4])
    assert diag.failure_summary(caught.value)['guard_code']=='AP_PRE_PROOF_'+source.upper()+'_METADATA_DIGEST'
    assert not partial[5]

@pytest.mark.parametrize('failure',['before','after','corrupt'])
def test_lost_or_corrupt_parent_response_stops_once_and_never_touches_native(partial,failure):
    partial[2]['production_run'].failure=failure;report={}
    with pytest.raises((StateError,TimeoutError)):
        invoke(partial,'release',report=report)
    assert report['production_run']=='attempted_unknown' and partial[2]['production_run'].writes==1
    assert report['native_write_requests']==0 and partial[2]['amazon_gmail'].writes==0
    assert partial[5]==['production_run'] and report['automatic_retry'] is report['rollback'] is False

def test_compare_before_write_rejects_last_moment_parent_change(partial):
    target=partial[2]['production_run'];read=target.read;count=[]
    def writer():
        def racing():
            count.append(1)
            if len(count)==2:target.raw+=b' '
            return read()
        target.read=racing;return target
    with pytest.raises(StateError):
        parent.recover(partial[0],partial[1],partial[3],lambda:None,mode='release',writer_factory=writer)
    assert target.writes==0 and partial[2]['amazon_gmail'].writes==0

@pytest.mark.parametrize('at',[1,3,4])
def test_competing_run_stops_before_write_or_during_final_verification_without_retry(partial,at):
    calls=[];report={}
    def guard():
        calls.append(1)
        if len(calls)==at:raise StateError('competing_run')
    with pytest.raises(StateError):invoke(partial,'release',guard,report)
    assert partial[2]['production_run'].writes==int(at==4) and partial[2]['amazon_gmail'].writes==0
    assert not report['automatic_retry'] and not report['rollback']

def test_expiry_denies_start_but_live_guard_still_applies_after_started_write():
    report={'production_run':'not_attempted'};calls=[];expired=[False]
    def check():
        if expired[0]:raise StateError('expired')
        calls.append('approval')
    guard=parent.authorization_guard(lambda:calls.append('live'),check,report)
    guard();expired[0]=True
    with pytest.raises(StateError):guard()
    report['production_run']='attempted_unknown';guard()
    assert calls==['live','approval','live','live']

class GitHub:
    def __init__(self,env,mode):self.env,self.mode=env,mode;self.consumed=False;self.competing=False;self.step_skip=False;self.old_extra=None
    def run(self,rid,mode,**patch):
        return dict(id=rid,head_sha=self.env['GITHUB_SHA'],head_branch='main',run_attempt=1,event='workflow_dispatch',
            status='in_progress' if rid==100 else 'completed',conclusion=None if rid==100 else 'success',path=parent.WORKFLOW,
            display_title=parent.title(mode,self.env['RECORD_SHA256']),actor={'login':base.REPO.split('/')[0]},triggering_actor={'login':base.REPO.split('/')[0]},**patch)
    def get(self,path):
        if path=='git/ref/heads/main':return {'object':{'sha':self.env['GITHUB_SHA']}}
        if path==f'actions/runs/{parent.CASE_RUN}':
            row=self.run(parent.CASE_RUN,'release');row.update(head_sha=parent.CASE_HEAD,status='completed',conclusion='failure',path=base.WORKFLOW,display_title=base.title('release',parent.OLD_RECORD_SHA256));return row
        if path==f'actions/runs/{base.FAILED_RUN}':return dict(id=base.FAILED_RUN,head_sha=base.FAILED_HEAD,run_attempt=1,status='completed',conclusion='failure',path='.github/workflows/kakeibo-production.yml')
        if path.startswith('actions/runs?status='):
            rows=[self.run(100,self.mode)] if 'status=in_progress' in path else []
            if self.competing:rows.append(self.run(200,'preview'))
            return dict(total_count=len(rows),workflow_runs=rows)
        if path.startswith('actions/workflows/amazon-pending-recovery.yml/'):
            rows=[{'id':parent.CASE_RUN},{'id':46209758499,'display_title':base.title('preview',parent.OLD_RECORD_SHA256)}]
            if self.old_extra:rows.append(self.old_extra)
            return dict(total_count=len(rows),workflow_runs=rows)
        if path.startswith('actions/workflows/amazon-parent-pending-recovery.yml/'):
            rows=[self.run(100,self.mode),self.run(99,'preview')]
            if self.consumed:rows.append(self.run(98,'release'))
            return dict(total_count=len(rows),workflow_runs=rows)
        if '/jobs?' in path:
            return dict(total_count=1,jobs=[dict(id=990,name='reconcile',status='completed',conclusion='success',runner_group_name='GitHub Actions',labels=['ubuntu-latest'],
                steps=[dict(name=parent.PROCESS_STEP,status='completed',conclusion='skipped' if self.step_skip else 'success'),dict(name=parent.RECEIPT_STEP,status='completed',conclusion='success')])])
        if '/artifacts?' in path:return dict(total_count=1,artifacts=[dict(id=991,name='amazon-parent-preview-99',expired=False,size_in_bytes=len(self.archive),workflow_run={'id':99,'head_sha':self.env['GITHUB_SHA']})])
        if path.startswith('actions/runs/'):return self.run(int(path.rsplit('/',1)[1]),self.mode if path.endswith('/100') else 'preview')
        raise AssertionError(path)
    def artifact_bytes(self,artifact_id):assert artifact_id==991;return self.archive

def env_for(mode,record):
    env,head=environment(mode,base.digest(record))
    env.update(GITHUB_WORKFLOW_REF=f'{base.REPO}/{parent.WORKFLOW}@refs/heads/main',CONFIRM=parent.CONFIRM if mode=='release' else '')
    return env,head

def preview_proof(record,env,github,att,patch=None):
    receipt=parent.receipt_value(record,99,env['GITHUB_SHA']);receipt.update(patch or {})
    data=io.BytesIO()
    with zipfile.ZipFile(data,'w') as archive:archive.writestr('preview-receipt.json',base.encode(receipt))
    github.archive=data.getvalue()
    att.update(preview_run_id=99,preview_job_id=990,preview_artifact_sha256=base.sha(github.archive),preview_receipt_sha256=base.digest(receipt),
        preview_independent_readback=True,preview_independent_snapshot_sha256=base.digest(base.fingerprint(record)))

@pytest.mark.parametrize('mode',['preview','release'])
def test_new_boundary_does_not_reuse_old_release_authority(partial,mode):
    env,head=env_for(mode,partial[0]);github=GitHub(env,mode)
    parent.boundary(env,head,github,mode,env['RECORD_SHA256'])
    github.competing=True
    with pytest.raises(StateError):parent.boundary(env,head,github,mode,env['RECORD_SHA256'])
    github.competing=False;github.consumed=True
    if mode=='release':
        with pytest.raises(StateError):parent.boundary(env,head,github,mode,env['RECORD_SHA256'])
    with pytest.raises(StateError):base.boundary(env,head,github,mode,env['RECORD_SHA256'])

@pytest.mark.parametrize('old_mode',['preview','release'])
def test_old_failed_previews_do_not_block_parent_case_but_old_release_replay_does(partial,old_mode):
    env,head=env_for('release',partial[0]);github=GitHub(env,'release')
    github.old_extra=dict(id=999,display_title=base.title(old_mode,parent.OLD_RECORD_SHA256),status='completed',conclusion='failure')
    if old_mode=='preview':parent.boundary(env,head,github,'release',env['RECORD_SHA256'])
    else:
        with pytest.raises(StateError):parent.boundary(env,head,github,'release',env['RECORD_SHA256'])

@pytest.mark.parametrize('key,value',[('GITHUB_RUN_ATTEMPT','2'),('GITHUB_ACTOR','other'),('GITHUB_EVENT_NAME','schedule'),
    ('KAKEIBO_CORE_SCHEDULE_ENABLED','true'),('KAKEIBO_CARD_SCHEDULE_ENABLED','false'),('KAKEIBO_BANK_SCHEDULE_ENABLED','false'),
    ('RUNNER_ENVIRONMENT','self-hosted'),('KAKEIBO_VALIDATED_MAIN_SHA','f'*40),('CONFIRM',base.CONFIRM)])
def test_boundary_forbids_wrong_owner_runner_flags_sha_replay_and_old_confirmation(partial,key,value):
    env,head=env_for('release',partial[0]);env[key]=value
    with pytest.raises(StateError):parent.boundary(env,head,GitHub(env,'release'),'release',env['RECORD_SHA256'])

def seal(record,att,key,label=parent.LABEL):
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    b64=lambda value:base64.b64encode(value).decode()
    signature=key.sign(base.encode(att),padding.PSS(mgf=padding.MGF1(hashes.SHA256()),salt_length=padding.PSS.MAX_LENGTH),hashes.SHA256())
    value=dict(record=b64(base.encode(record)),attestation=att,signature=b64(signature))
    aes=AESGCM.generate_key(bit_length=256);nonce=os.urandom(12)
    return b64(base.encode(dict(key=b64(key.public_key().encrypt(aes,padding.OAEP(mgf=padding.MGF1(hashes.SHA256()),algorithm=hashes.SHA256(),label=label))),
        nonce=b64(nonce),data=b64(AESGCM(aes).encrypt(nonce,zlib.compress(base.encode(value)),label)))))

def signed(partial,mode):
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.hazmat.primitives import serialization
    key=rsa.generate_private_key(public_exponent=65537,key_size=2048);record=partial[0];env,head=env_for(mode,record)
    now=datetime.now(timezone.utc);tree='e'*40
    att=dict(owner_approved=True,scope='amazon_parent_pending_state_'+mode,code_tree_sha256=tree,
        observed_at=now.isoformat(),approval={'expires_at':(now+timedelta(minutes=5)).isoformat()},main_sha=head,
        operation=mode,financial_write_authority=False,native_write_authority=False,state_release_authorized=mode=='release',record_sha256=base.digest(record))
    private=key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()).decode()
    env.update(MODE=mode,GOOGLE_SERVICE_ACCOUNT_JSON=json.dumps({'private_key':private}),SPREADSHEET_ID=partial[1]['production_run'].spreadsheet_id)
    return env,head,tree,key,att

@pytest.mark.parametrize('failure',['skip','native_write','state_write','independent','record'])
def test_release_requires_executed_preview_and_zero_writes_independent_readback(partial,failure):
    env,_,_,_,att=signed(partial,'release');github=GitHub(env,'release')
    patch={}
    if failure=='native_write':patch['native_write_requests']=1
    elif failure=='state_write':patch['state_write_requests']=1
    elif failure=='record':patch['record_sha256']='f'*64
    preview_proof(partial[0],env,github,att,patch)
    if failure=='skip':github.step_skip=True
    if failure=='independent':att['preview_independent_readback']=False
    with pytest.raises(StateError):parent.approval(att,partial[0],env,'release',datetime.now(timezone.utc),github)

@pytest.mark.parametrize('mode',['preview','release'])
def test_real_entry_with_signed_capsule_allocates_only_parent_writer(partial,monkeypatch,tmp_path,mode):
    from app.private_state_bindings import wrap
    env,head,tree,key,att=signed(partial,mode);github=GitHub(env,mode)
    preview_proof(partial[0],env,github,att)
    env.update(RECOVERY_CAPSULE=seal(partial[0],att,key),RUNNER_TEMP=str(tmp_path),PREVIEW_RECEIPT_PATH=str(tmp_path/'preview-receipt.json'))
    private=json.loads(env['GOOGLE_SERVICE_ACCOUNT_JSON'])['private_key']
    env['KAKEIBO_PROJECTION_FOLDER_ID']=wrap('KAKEIBO_PROJECTION_FOLDER_ID',partial[0]['projection_folder_id'],private)
    decoded=dict(env,KAKEIBO_STATE_FOLDER_ID=partial[1]['production_run'].folder_id)
    for source,name in [('amazon_gmail','AMAZON_STATE_FILE_ID'),('production_run','KAKEIBO_RUN_LEDGER_FILE_ID'),('au_pay_card_gmail','AUPAY_CARD_STATE_FILE_ID'),('bank_pdf_drive','BANK_STATE_FILE_ID')]:decoded[name]=partial[1][source].file_id
    monkeypatch.setattr(parent.subprocess,'check_output',lambda cmd,**kw:(tree if 'HEAD^{tree}' in cmd else head)+'\n')
    monkeypatch.setattr(base,'ArtifactGitHub',lambda env:github)
    monkeypatch.setattr('app.private_state_bindings.decode_environment',lambda env:(decoded,''))
    monkeypatch.setattr('app.google_clients.read_only_drive_service',lambda:object())
    monkeypatch.setattr('app.google_clients.read_only_sheets_service',lambda:object())
    scopes=[];allocated=[]
    monkeypatch.setattr('app.google_clients.credentials',lambda value:scopes.append(value) or object())
    monkeypatch.setattr('googleapiclient.discovery.build',lambda *a,**k:object())
    def transport(service,binding):allocated.append(binding.source);assert binding.source=='production_run';return partial[2]['production_run']
    monkeypatch.setattr(parent,'DriveStateTransport',transport)
    monkeypatch.setattr(base,'observation',lambda *args:partial[3]())
    report={'production_run':'not_attempted'};parent.run(env,report)
    assert report['success'] and report['native_write_requests']==0 and partial[2]['amazon_gmail'].writes==0
    assert scopes==([['https://www.googleapis.com/auth/drive']] if mode=='release' else [])
    assert allocated==(['production_run'] if mode=='release' else [])

@pytest.mark.parametrize('field,value',[('scope','amazon_pending_state_release'),('native_write_authority',True),('financial_write_authority',True),('state_release_authorized',False)])
def test_wrong_purpose_and_write_authority_are_rejected(partial,field,value):
    env,_,tree,key,att=signed(partial,'release');att[field]=value;github=GitHub(env,'release');preview_proof(partial[0],env,github,att)
    if field=='scope':
        with pytest.raises(Exception):base.decode_capsule(seal(partial[0],att,key),key,tree,datetime.now(timezone.utc),label=parent.LABEL,scope='amazon_parent_pending_state_release',max_ttl=900,record_validator=parent.validate_record)
    else:
        with pytest.raises(StateError):parent.approval(att,partial[0],env,'release',datetime.now(timezone.utc),github)
    assert not partial[5]

@pytest.mark.parametrize('change',['expired','future','stale','too_long'])
def test_fresh_parent_approval_is_required_before_any_write(partial,change):
    env,_,_,_,att=signed(partial,'preview');now=datetime.now(timezone.utc)
    if change=='expired':att['approval']['expires_at']=now.isoformat()
    elif change=='future':att['observed_at']=(now+timedelta(seconds=1)).isoformat()
    elif change=='stale':att['observed_at']=(now-timedelta(seconds=901)).isoformat()
    else:att['approval']['expires_at']=(now+timedelta(seconds=901)).isoformat()
    with pytest.raises(StateError):parent.approval(att,partial[0],env,'preview',now,GitHub(env,'preview'))
    assert not partial[5]

def test_main_failure_output_has_only_fixed_diagnostics(monkeypatch,capsys):
    def fail(*args):
        error=Stop('state_changed_during_read');error.metadata_fields=('version','modifiedTime','SECRET');raise error
    monkeypatch.setattr(parent,'run',lambda *a:diag.checked('observe_repeat_amazon_gmail',lambda:fail()))
    with pytest.raises(SystemExit):parent.main()
    text=capsys.readouterr().out;result=json.loads(text)
    assert result['guard_code']=='AR_STATE_METADATA_CHANGED_DURING_READ' and result['metadata_mismatch_fields']==['modifiedTime','version']
    assert 'SECRET' not in text and not result['partial_or_unknown'] and result['native_write_requests']==0

def test_workflow_remains_cloud_owner_manual_shared_lock_and_parent_only():
    text=(Path(__file__).resolve().parents[1]/parent.WORKFLOW).read_text()
    assert 'schedule:' not in text and 'workflow_dispatch:' in text and 'default: preview' in text
    assert 'group: kakeibo-production' in text and 'cancel-in-progress: false' in text and 'queue: max' in text
    assert 'GOOGLE_GMAIL_TOKEN_JSON' not in text and 'GEMINI_API_KEY' not in text
    assert 'github.run_attempt == 1' in text and parent.CONFIRM in text
