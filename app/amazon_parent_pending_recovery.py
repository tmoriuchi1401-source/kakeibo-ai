"""One separately approved parent-only repair; native160 has no write path."""
from copy import deepcopy
from datetime import datetime,timezone
from pathlib import Path
from contextlib import redirect_stdout,redirect_stderr
import io,json,logging,os,re,subprocess,time,zipfile
from . import amazon_pending_recovery as base
from .amazon_recovery_diagnostics import require,checked,failure_summary,protection_match,proofs_match,payloads_match
from .drive_run_state import StateBinding,DriveStateTransport,validate
from .production_ledger import ProductionLedger,validate_ledger
from .bank_pending_recovery import ReleaseOnlyTransport

WORKFLOW='.github/workflows/amazon-parent-pending-recovery.yml'
CASE_RUN=46215359352
CASE_HEAD='24f432e1714eb3d622906213941c867fd795e250'
PARTIAL_ANCHOR_SHA256='3d7eac66ecf5cdbb3870ae861670d643de57885e444ddd46a1f9d1bf2c937bcf'
NATIVE160_SHA256='e9ce095a6dca7fa551ce1365799efe2b54fe1304963168a1d23d7e52f0842ebd'
OLD_RECORD_SHA256='416fe6cdc72873c3a2bf34df2b17b7d5af0b2587f6b009e7c9ea3a9e1a6ec5a5'
LABEL=b'kakeibo-amazon-parent-pending-v1'
CONFIRM='RELEASE_AMAZON_PARENT_PENDING_46215359352'
PROCESS_STEP='Preview or release only the bound Amazon parent pending marker'
RECEIPT_STEP=base.RECEIPT_STEP

def title(mode,record_hash):return f'amazon-parent-pending-{CASE_RUN}-{mode}-{record_hash}'

def validate_record(record):
    keys={'schema','case_run_id','checkpoint','bindings','projection_folder_id','before','proofs','protection'}
    require(type(record) is dict and set(record)==keys|{'anchor','audits','scheduled_observations'}, code='AP_VALIDATE_RECORD_001')
    anchor=record['anchor']
    require(type(anchor) is dict and set(anchor)==keys and base.digest(anchor)==PARTIAL_ANCHOR_SHA256, code='AP_VALIDATE_RECORD_002')
    require(type(record['schema']) is int and record['schema']==anchor['schema']==1
        and type(record['case_run_id']) is int and record['case_run_id']==anchor['case_run_id']==CASE_RUN
        and record['checkpoint']==anchor['checkpoint']==base.CHECKPOINT
        and record['bindings']==anchor['bindings'] and record['projection_folder_id']==anchor['projection_folder_id']
        and record['before']['amazon_gmail']==anchor['before']['amazon_gmail']==NATIVE160_SHA256, code='AP_VALIDATE_RECORD_003')
    base.validate_snapshot(record);base.validate_snapshot(anchor)
    bindings=record['bindings'];require(set(bindings)==set(base.SOURCES), code='AP_VALIDATE_RECORD_004')
    for value in bindings.values():
        require(type(value) is dict and set(value)=={'spreadsheet_id','folder_id','file_id'}
            and all(type(v) is str and re.fullmatch('[A-Za-z0-9_-]{10,150}',v) for v in value.values()), code='AP_VALIDATE_RECORD_005')
    require(len({v['spreadsheet_id'] for v in bindings.values()})==len({v['folder_id'] for v in bindings.values()})==1
        and len({v['file_id'] for v in bindings.values()})==4
        and not ({v['file_id'] for v in bindings.values()} & {bindings['production_run']['folder_id'],bindings['production_run']['spreadsheet_id']})
        and type(record['projection_folder_id']) is str and re.fullmatch('[A-Za-z0-9_-]{10,150}',record['projection_folder_id']), code='AP_VALIDATE_RECORD_006')
    base.validate_audits(record,anchor)

def proposed(record,raws,bindings):
    validate_record(record)
    require(all(bindings[s]==StateBinding(s,**record['bindings'][s]) for s in base.SOURCES), code='AP_PROPOSED_001')
    native=validate(raws['amazon_gmail'],bindings['amazon_gmail'])
    require(base.sha(raws['amazon_gmail'])==NATIVE160_SHA256 and native['generation']==160
        and native['phase']=='ready' and not native['attempt'], code='AP_PROPOSED_002')
    parent=validate_ledger(raws['production_run'],bindings['production_run'])
    require(base.sha(raws['production_run'])==record['before']['production_run'] and parent['generation']>=1447, code='AP_PROPOSED_003')
    require(base.digest(parent['sources']['amazon'])==base.AMAZON_PARENT_SHA256
        and parent['sources']['amazon']['phase']=='pending' and parent['sources']['amazon']['attempt']
        and parent['sources']['amazon']['error']=='source_execution_failed', code='AP_PROPOSED_004')
    require(all(v['phase']=='ready' and not v['attempt'] and not v['error'] for s,v in parent['sources'].items() if s!='amazon'), code='AP_PROPOSED_005')
    memory=base.Memory(raws['production_run'])
    ProductionLedger(memory,bindings['production_run']).release_after_reconciliation('amazon',
        observed_digest=base.sha(raws['production_run']),evidence_reference=base.digest(record))
    expected=deepcopy(parent);expected['generation']+=1
    expected['sources']['amazon'].update(phase='ready',attempt='',error='')
    require(memory.raw==base.encode(expected), code='AP_PROPOSED_006')
    return memory.raw

def boundary(env,head,github,mode,record_hash):
    require(mode in {'preview','release'} and re.fullmatch('[0-9a-f]{40}',head) and re.fullmatch('[0-9a-f]{64}',record_hash), code='AP_BOUNDARY_001')
    require(env.get('GITHUB_ACTIONS')=='true' and env.get('RUNNER_ENVIRONMENT')=='github-hosted' and env.get('RUNNER_OS')=='Linux'
        and env.get('GITHUB_REPOSITORY')==base.REPO and env.get('GITHUB_EVENT_NAME')=='workflow_dispatch'
        and env.get('GITHUB_REF')=='refs/heads/main' and env.get('GITHUB_ACTOR')==env.get('GITHUB_TRIGGERING_ACTOR')==base.REPO.split('/')[0]
        and env.get('GITHUB_RUN_ATTEMPT')=='1', code='AP_BOUNDARY_002')
    require(head==env.get('EXPECTED_SHA')==env.get('GITHUB_SHA')==env.get('GITHUB_WORKFLOW_SHA')==env.get('KAKEIBO_VALIDATED_MAIN_SHA')
        and env.get('GITHUB_WORKFLOW_REF')==f'{base.REPO}/{WORKFLOW}@refs/heads/main', code='AP_BOUNDARY_003')
    require(env.get('RUNNER_DEBUG','0')!='1' and not env.get('ACTIONS_STEP_DEBUG') and not env.get('ACTIONS_RUNNER_DEBUG')
        and not env.get('GEMINI_API_KEY') and not env.get('GOOGLE_GMAIL_TOKEN_JSON'), code='AP_BOUNDARY_004')
    require(all(env.get(k)==v for k,v in base.FLAGS.items()) and env.get('KAKEIBO_CORE_SCHEDULE_ENABLED')=='false'
        and env.get('KAKEIBO_CARD_SCHEDULE_ENABLED')=='true' and env.get('CONFIRM','')==(CONFIRM if mode=='release' else ''), code='AP_BOUNDARY_005')
    require(github.get('git/ref/heads/main')['object']['sha']==head, code='AP_BOUNDARY_006')
    rid=int(env['GITHUB_RUN_ID']);run=github.get(f'actions/runs/{rid}')
    require(run['id']==rid and run['head_sha']==head and run['head_branch']=='main' and run['run_attempt']==1
        and run['event']=='workflow_dispatch' and run['status']=='in_progress' and run['path']==WORKFLOW
        and run['display_title']==title(mode,record_hash)
        and run['actor']['login']==run['triggering_actor']['login']==base.REPO.split('/')[0], code='AP_BOUNDARY_007')
    old=github.get(f'actions/runs/{CASE_RUN}')
    require(old['id']==CASE_RUN and old['head_sha']==CASE_HEAD and old['head_branch']=='main' and old['run_attempt']==1
        and old['event']=='workflow_dispatch' and old['status']=='completed' and old['conclusion']=='failure'
        and old['path']==base.WORKFLOW and old['display_title']==base.title('release',OLD_RECORD_SHA256), code='AP_BOUNDARY_008')
    original=github.get(f'actions/runs/{base.FAILED_RUN}')
    require(original['id']==base.FAILED_RUN and original['head_sha']==base.FAILED_HEAD and original['run_attempt']==1
        and original['status']=='completed' and original['conclusion']=='failure' and original['path']=='.github/workflows/kakeibo-production.yml', code='AP_BOUNDARY_009')
    old_history=base.history(github)
    require({46209758499,CASE_RUN}<={r['id'] for r in old_history}
        and all(r['id']==CASE_RUN or r['display_title'].startswith(f'amazon-pending-{base.FAILED_RUN}-preview-') for r in old_history), code='AP_BOUNDARY_010')
    for status in ('in_progress','queued','waiting','pending','requested'):
        runs=github.get(f'actions/runs?status={status}&per_page=100')
        require(runs['total_count']==len(runs['workflow_runs'])<=100, code='AP_BOUNDARY_011')
        require(all(r['id']==rid for r in runs['workflow_runs']), code='AP_BOUNDARY_012')
    if mode=='release':
        history=base.history(github,WORKFLOW.rsplit('/',1)[1])
        require(any(r['id']==rid for r in history), code='AP_BOUNDARY_013')
        require(all(r['id']==rid or r['display_title'].startswith(f'amazon-parent-pending-{CASE_RUN}-preview-') for r in history), code='AP_BOUNDARY_014')

def preview_evidence(att,record,env,github):
    rid=int(att['preview_run_id']);run=github.get(f'actions/runs/{rid}')
    require(run['status']=='completed' and run['conclusion']=='success' and run['run_attempt']==1 and run['event']=='workflow_dispatch'
        and run['head_sha']==env['GITHUB_SHA'] and run['head_branch']=='main' and run['path']==WORKFLOW
        and run['display_title']==title('preview',base.digest(record)) and int(run['id'])!=int(env['GITHUB_RUN_ID'])
        and run['actor']['login']==run['triggering_actor']['login']==base.REPO.split('/')[0], code='AP_PREVIEW_EVIDENCE_001')
    base.successful_job(github,rid,int(att['preview_job_id']),'reconcile',[PROCESS_STEP,RECEIPT_STEP])
    data=github.get(f'actions/runs/{rid}/artifacts?per_page=100');require(data['total_count']==len(data['artifacts'])<=100, code='AP_PREVIEW_EVIDENCE_002')
    selected=[a for a in data['artifacts'] if a['name']==f'amazon-parent-preview-{rid}'];require(len(selected)==1, code='AP_PREVIEW_EVIDENCE_003')
    artifact=selected[0]
    require(not artifact['expired'] and 0<artifact['size_in_bytes']<=65536 and artifact['workflow_run']['id']==rid
        and artifact['workflow_run']['head_sha']==env['GITHUB_SHA'], code='AP_PREVIEW_EVIDENCE_004')
    raw=github.artifact_bytes(artifact['id']);require(base.sha(raw)==att['preview_artifact_sha256'], code='AP_PREVIEW_EVIDENCE_005')
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        require(archive.namelist()==['preview-receipt.json'] and archive.infolist()[0].file_size<=16384, code='AP_PREVIEW_EVIDENCE_006')
        payload=archive.read('preview-receipt.json');receipt=json.loads(payload);require(payload==base.encode(receipt), code='AP_PREVIEW_EVIDENCE_007')
    expected=receipt_value(record,rid,env['GITHUB_SHA'])
    require(base.encode(receipt)==base.encode(expected) and base.digest(receipt)==att['preview_receipt_sha256'], code='AP_PREVIEW_EVIDENCE_008')
    require(att['preview_independent_readback'] is True and att['preview_independent_snapshot_sha256']==base.digest(base.fingerprint(record)), code='AP_PREVIEW_EVIDENCE_009')

def receipt_value(record,rid,head):
    return dict(schema=1,case_run_id=CASE_RUN,kind='amazon_parent',run_id=rid,head_sha=head,record_sha256=base.digest(record),
        success=True,stage='complete',mode='preview',state_write_requests=0,native_write_requests=0,financial_write_calls=0,
        independent_readback=True,before_snapshot_sha256=base.digest(base.fingerprint(record)),
        after_snapshot_sha256=base.digest(base.fingerprint(record)),amazon_gmail='preserved_verified',production_run='not_attempted')

def approval(att,record,env,mode,now,github):
    observed=datetime.fromisoformat(att['observed_at']);expires=datetime.fromisoformat(att['approval']['expires_at'])
    require(0<=(now-observed).total_seconds()<=900 and now<expires and 0<(expires-observed).total_seconds()<=900, code='AP_APPROVAL_001')
    require(att['main_sha']==env['GITHUB_SHA'] and att['operation']==mode and att['financial_write_authority'] is False
        and att['state_release_authorized'] is (mode=='release') and att['native_write_authority'] is False
        and att['record_sha256']==env['RECORD_SHA256']==base.digest(record), code='AP_APPROVAL_002')
    if mode=='release':preview_evidence(att,record,env,github)

def authorization_guard(live,approval_check,report):
    def guard():
        live()
        if report.get('production_run')=='not_attempted':approval_check()
    return guard

def recover(record,bindings,observe,guard,*,mode='preview',writer_factory=None,report=None):
    report={} if report is None else report
    report.update(success=False,stage='preflight',amazon_gmail='not_checked',production_run='not_attempted',
        native_write_requests=0,financial_write_calls=0,automatic_retry=False,rollback=False)
    validate_record(record);require(mode in {'preview','release'}, code='AP_RECOVER_001')
    checked('live_boundary',guard);snap=observe()
    protection_match(snap['protection'],record['protection'],'AP_PRE');proofs_match(snap['proofs'],record['proofs'],'AP_PRE')
    expected=deepcopy(snap['raws']);after=proposed(record,expected,bindings);proofs=deepcopy(record['proofs'])
    report['amazon_gmail']='preserved_verified'
    def recheck(changed=False):
        snap=observe();protection_match(snap['protection'],record['protection'],'AP_RECHECK')
        payloads_match(snap['raws'],expected,'AP_RECHECK')
        proofs_match(snap['proofs'],proofs,'AP_RECHECK',ignored=('production_run',) if changed else ())
        if changed:proofs['production_run']=snap['proofs']['production_run']
        return base.digest(dict(before={s:base.sha(snap['raws'][s]) for s in base.TARGETS},proofs=snap['proofs'],protection=snap['protection']))
    checked('live_boundary',guard);recheck()
    if mode=='release':
        report['stage']='parent_prewrite_guard';checked('live_boundary',guard);recheck();require(writer_factory is not None, code='AP_RECOVER_002')
        transport=writer_factory() # Parent binding only; no source-selector/native writer exists.
        wrapped=ReleaseOnlyTransport(transport,base.sha(after))
        report.update(stage='parent_release',production_run='attempted_unknown')
        ProductionLedger(wrapped,bindings['production_run']).release_after_reconciliation('amazon',
            observed_digest=base.sha(expected['production_run']),evidence_reference=base.digest(record))
        report['stage']='parent_independent_readback';expected['production_run']=after;recheck(changed=True)
        report['production_run']='ready_verified'
    report['stage']='final_guard';checked('live_boundary',guard);final=recheck()
    report.update(success=True,stage='complete',mode=mode,state_write_requests=int(mode=='release'),
        independent_readback=True,before_snapshot_sha256=base.digest(base.fingerprint(record)),after_snapshot_sha256=final,
        checkpoint_unchanged=True,protected_content_unchanged=True)
    return report

def run(env,report):
    from cryptography.hazmat.primitives import serialization
    from .private_state_bindings import decode_environment,unwrap
    from .google_clients import read_only_drive_service,read_only_sheets_service,credentials
    from .aupay_card_window_evidence import GetOnly
    from googleapiclient.discovery import build
    root=Path(__file__).resolve().parents[1]
    head=subprocess.check_output(['git','rev-parse','HEAD'],cwd=root,text=True).strip()
    tree=subprocess.check_output(['git','rev-parse','HEAD^{tree}'],cwd=root,text=True).strip()
    mode=env.get('MODE','preview');record_hash=env.get('RECORD_SHA256','');github=base.ArtifactGitHub(env)
    live=lambda:boundary(env,head,github,mode,record_hash)
    report['stage']='execution_boundary';live()
    key=serialization.load_pem_private_key(json.loads(env['GOOGLE_SERVICE_ACCOUNT_JSON'])['private_key'].encode(),password=None)
    report['stage']='signed_evidence'
    record,att=base.decode_capsule(env['RECOVERY_CAPSULE'],key,tree,datetime.now(timezone.utc),label=LABEL,
        scope='amazon_parent_pending_state_'+mode,max_ttl=900,record_validator=validate_record)
    approval(att,record,env,mode,datetime.now(timezone.utc),github);base.scheduled_evidence(record,github,head)
    guard=authorization_guard(live,lambda:approval(att,record,env,mode,datetime.now(timezone.utc),github),report)
    decoded,_=decode_environment(env)
    bindings={s:StateBinding(s,decoded['SPREADSHEET_ID'],decoded['KAKEIBO_STATE_FOLDER_ID'],decoded[v]) for s,v in (
        ('amazon_gmail','AMAZON_STATE_FILE_ID'),('production_run','KAKEIBO_RUN_LEDGER_FILE_ID'),
        ('au_pay_card_gmail','AUPAY_CARD_STATE_FILE_ID'),('bank_pdf_drive','BANK_STATE_FILE_ID'))}
    projection=unwrap('KAKEIBO_PROJECTION_FOLDER_ID',env['KAKEIBO_PROJECTION_FOLDER_ID'],json.loads(env['GOOGLE_SERVICE_ACCOUNT_JSON'])['private_key'])
    require(projection==record['projection_folder_id'], code='AP_RUN_001')
    deadline=time.monotonic()+600
    drive,sheets=GetOnly(read_only_drive_service(),deadline),GetOnly(read_only_sheets_service(),deadline)
    observe=lambda:base.observation(drive,sheets,bindings,projection)
    def writer():
        require(mode=='release', code='AP_RUN_WRITER_001')
        service=build('drive','v3',credentials=credentials(['https://www.googleapis.com/auth/drive']),cache_discovery=False)
        return DriveStateTransport(service,bindings['production_run'])
    recover(record,bindings,observe,guard,mode=mode,writer_factory=writer,report=report)
    if mode=='preview':
        require(report['before_snapshot_sha256']==report['after_snapshot_sha256'], code='AP_RUN_002')
        path=Path(env['PREVIEW_RECEIPT_PATH']).resolve()
        require(path.parent==Path(env['RUNNER_TEMP']).resolve() and path.name=='preview-receipt.json', code='AP_RUN_003')
        with path.open('xb') as output:output.write(base.encode(receipt_value(record,int(env['GITHUB_RUN_ID']),head)))

def main():
    report=dict(success=False,stage='entry',amazon_gmail='not_checked',production_run='not_attempted',
        native_write_requests=0,financial_write_calls=0,automatic_retry=False,rollback=False)
    previous=logging.root.manager.disable;logging.disable(logging.CRITICAL)
    try:
        with redirect_stdout(io.StringIO()),redirect_stderr(io.StringIO()):run(dict(os.environ),report)
    except Exception as error:
        report.update(success=False,error='amazon_parent_pending_recovery_stopped',**failure_summary(error),
            partial_or_unknown=report.get('production_run')!='not_attempted')
    finally:logging.disable(previous)
    print(json.dumps(report,sort_keys=True))
    if not report['success']:raise SystemExit(1)

if __name__=='__main__':main()
