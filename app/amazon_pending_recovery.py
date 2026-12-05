"""State-only recovery for two pinned Amazon failures. No financial writer."""
from copy import deepcopy
from datetime import datetime, timezone
import base64
import hashlib
import io
import json
import logging
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import time
import zipfile
from contextlib import redirect_stdout, redirect_stderr

from .drive_run_state import DurableState, DriveStateTransport, StateBinding, StateError, validate
from .production_ledger import ProductionLedger, validate_ledger
from .bank_pending_recovery import ReleaseOnlyTransport
from .aupay_card_reconciliation_entry import decode_capsule, encode
from .aupay_card_window_preview import GitHub, FLAGS
from .aupay_card_reconciliation_diagnostics import exception_summary
from .amazon_recovery_diagnostics import require,checked,failure_summary,protection_match,proofs_match,payloads_match

REPO = 'tmoriuchi1401-source/kakeibo-ai'
WORKFLOW = '.github/workflows/amazon-pending-recovery.yml'
FAILED_RUN = 46166522669
FAILED_HEAD = 'ecd6995d7b8f58cce54573726e3678ac41bf7db6'
CHECKPOINT = '2026-11-16T01:40:06+09:00'
AUDITED_RECORD_SHA256 = '9ea4bcbbfe1e499026cceb654d75a4483e33ed5cd5589715217153521a7709d2'
AMAZON_NATIVE_SHA256 = '49daedd441029297668198e7217f2c09e70a54c4f40031a0b50211ba25ee0614'
AMAZON_PARENT_SHA256 = '337a4387290da642f58d31cf24b55d1902eaac1c3438ab95ff1f15e2e83e2ae7'
LABEL = b'kakeibo-amazon-pending-state-v1'
CONFIRM = 'RELEASE_AMAZON_PENDING_46166522669'
SOURCES = ('amazon_gmail', 'production_run', 'au_pay_card_gmail', 'bank_pdf_drive')
TARGETS = SOURCES[:2]
DOCUMENTS = ('money', 'money-reviews', 'money-migration', 'money-notices', 'journal')
PROTECTION = {'financial', 'documents', 'rules', 'acl', 'peers'}
PROCESS_STEP = 'Preview or release only the two bound Amazon pending markers'
RECEIPT_STEP = 'Upload safe Preview receipt'
NORMAL = {'aupay_card':('au_pay_card_gmail','.github/workflows/aupay-card-incremental-apply.yml','apply',
                       'One checkpoint Apply with protected reviews and exact readback'),
          'bank':('bank_pdf_drive','.github/workflows/kakeibo-production.yml','production',
                  'Execute sources and dependent accounting serially')}

# A second, independently audited case; these are not caller-supplied pins.
CURRENT_FAILED_RUN = 47197420784
CURRENT_FAILED_HEAD = '591517a1b98c4562a73ff6dfe6b6d9f9ee064380'
CURRENT_CHECKPOINT = '2026-12-03T01:14:36+09:00'
CURRENT_ANCHOR_SHA256 = '5784bb4bbb599858b4b9471b56f87e4f9709820fbb8b0cd6078a979b1b10043d'
# The same pending bytes after the separately approved two keepForever updates.
# Independent proof: only native355->356 / parent2891->2892 metadata versions.
# This additional full-snapshot pin is not a generic metadata-drift exception.
CURRENT_RETAINED_ANCHOR_SHA256 = 'eecc6c86d6dab7e698cf533325170c1bcf80ab7804242b68225e7d71e9e066b0'
CURRENT_NATIVE_SHA256 = '5266449c5b29a8da5d42c6a4f8c6742aed048fb2196cf452ed5ab717168055eb'
CURRENT_PARENT_SHA256 = 'e4a0cd276e5b65a0bf97388c4d3883eb9809d459ada9be1b6ca20384b14a473b'
AUTH_RUN = 47325721091
AUTH_JOB = 145016282448
AUTH_HEAD = '33460ac76830c1fde3279e592c05e62e5dc4a3fc'
AUTH_SOURCE_BLOB = '77185e6c63a959ba234072e38fb37158caf6b08f'


def case_pins(failed_run=None):
    """Closed cases only. Default preserves the original operator contract."""
    failed_run = FAILED_RUN if failed_run is None else failed_run
    require(type(failed_run) is int and failed_run in {FAILED_RUN,CURRENT_FAILED_RUN}, code='AR_CASE_001')
    if failed_run == CURRENT_FAILED_RUN:
        return dict(run=failed_run,head=CURRENT_FAILED_HEAD,event='schedule',checkpoint=CURRENT_CHECKPOINT,
            anchor=CURRENT_ANCHOR_SHA256,native=CURRENT_NATIVE_SHA256,parent=CURRENT_PARENT_SHA256,
            generation=175,parent_min=1504,core_flag='true',confirm=f'RELEASE_AMAZON_PENDING_{failed_run}')
    return dict(run=FAILED_RUN,head=FAILED_HEAD,event='workflow_dispatch',checkpoint=CHECKPOINT,
        anchor=AUDITED_RECORD_SHA256,native=AMAZON_NATIVE_SHA256,parent=AMAZON_PARENT_SHA256,
        generation=159,parent_min=1447,core_flag='false',confirm=CONFIRM)


def selected_case(env):
    value=env.get('CASE_RUN',str(FAILED_RUN))
    require(value in {str(FAILED_RUN),str(CURRENT_FAILED_RUN)}, code='AR_CASE_002')
    return case_pins(int(value))


def sha(raw): return hashlib.sha256(raw).hexdigest()
def digest(value): return sha(encode(value))
def fingerprint(record):
    return {key:record[key] for key in ('before','proofs','protection')}


def validate_snapshot(record):
    require(set(record['before']) == set(TARGETS) and set(record['proofs']) == set(SOURCES)
            and set(record['protection']) == PROTECTION, code='AR_VALIDATE_SNAPSHOT_001')
    for value in [*record['before'].values(), *record['protection'].values()]:
        require(type(value) is str and re.fullmatch('[0-9a-f]{64}', value), code='AR_VALIDATE_SNAPSHOT_002')
    for source, proof in record['proofs'].items():
        require(type(proof) is dict and set(proof) == {'sha256','metadata_digest'}
                and all(type(v) is str and re.fullmatch('[0-9a-f]{64}',v) for v in proof.values()), code='AR_VALIDATE_SNAPSHOT_003')
        if source in TARGETS: require(proof['sha256'] == record['before'][source], code='AR_VALIDATE_SNAPSHOT_004')
    require(record['protection']['peers'] == digest({s:record['proofs'][s]['sha256'] for s in SOURCES[2:]}), code='AR_VALIDATE_SNAPSHOT_005')


def validate_record(record):
    require(type(record) is dict and set(record) == {'schema', 'failed_run', 'checkpoint', 'bindings',
            'projection_folder_id', 'before', 'proofs', 'protection', 'anchor', 'audits', 'scheduled_observations'}, code='AR_VALIDATE_RECORD_001')
    pins=case_pins(record['failed_run'])
    require(type(record['schema']) is int and record['schema'] == 2
            and record['checkpoint'] == pins['checkpoint'], code='AR_VALIDATE_RECORD_002')
    anchor = record['anchor']
    require(type(anchor) is dict and set(anchor) == {'schema', 'failed_run', 'checkpoint', 'bindings',
            'projection_folder_id', 'before', 'proofs', 'protection'}, code='AR_VALIDATE_RECORD_003')
    approved_anchor = digest(anchor) == pins['anchor'] or (
        pins['run'] == CURRENT_FAILED_RUN and digest(anchor) == CURRENT_RETAINED_ANCHOR_SHA256)
    require(approved_anchor and anchor['schema'] == 1
            and record['bindings'] == anchor['bindings'] and record['projection_folder_id'] == anchor['projection_folder_id']
            and anchor['failed_run'] == pins['run'] and anchor['checkpoint'] == pins['checkpoint']
            and record['before']['amazon_gmail'] == anchor['before']['amazon_gmail'] == pins['native']
            and set(record['bindings']) == set(SOURCES), code='AR_VALIDATE_RECORD_004')
    validate_snapshot(record); validate_snapshot(anchor)
    bindings = record['bindings']
    for value in bindings.values():
        require(type(value) is dict and set(value) == {'spreadsheet_id', 'folder_id', 'file_id'}
                and all(type(v) is str and re.fullmatch('[A-Za-z0-9_-]{10,150}', v) for v in value.values()), code='AR_VALIDATE_RECORD_005')
    require(len({v['spreadsheet_id'] for v in bindings.values()}) == len({v['folder_id'] for v in bindings.values()}) == 1
            and len({v['file_id'] for v in bindings.values()}) == 4
            and not ({v['file_id'] for v in bindings.values()} & {bindings[TARGETS[0]]['folder_id'], bindings[TARGETS[0]]['spreadsheet_id']})
            and type(record['projection_folder_id']) is str
            and re.fullmatch('[A-Za-z0-9_-]{10,150}', record['projection_folder_id']), code='AR_VALIDATE_RECORD_006')
    validate_audits(record,anchor)


def validate_audits(record,anchor):
    """Existing bounded normal-run audit checks, shared with the fixed parent case."""
    pins=case_pins(record.get('failed_run',FAILED_RUN))
    require(type(record['audits']) is list and type(record['scheduled_observations']) is list, code='AR_VALIDATE_AUDITS_001')
    used = set(); changed_sources = set()
    for audit in record['audits']:
        require(type(audit) is dict and set(audit) == {'source','run_id','job_id','before','after','parent_before',
                'parent_after','independent_readback','business_delta_verified','protected_history_preserved',
                'unexplained_changes','evidence_sha256'}, code='AR_VALIDATE_AUDITS_002')
        require(audit['source'] in NORMAL and type(audit['run_id']) is int and audit['run_id'] not in used
            and type(audit['job_id']) is int and audit['independent_readback'] is True
            and audit['business_delta_verified'] is True and audit['protected_history_preserved'] is True
            and audit['unexplained_changes'] is False and re.fullmatch('[0-9a-f]{64}',audit['evidence_sha256']), code='AR_VALIDATE_AUDITS_003')
        used.add(audit['run_id']); changed_sources.add(audit['source'])
        require(audit['before'] == fingerprint(anchor) and audit['after'] == fingerprint(record), code='AR_VALIDATE_AUDITS_004')
    if record['audits']:
        # Audit the bounded set of real scheduled runs against the known anchor
        # and latest independently read snapshot. Do not require unavailable
        # intermediate Drive payloads/metadata for each unattended normal run.
        pb=record['audits'][0]['parent_before'];pa=record['audits'][0]['parent_after']
        require(all(a['parent_before']==pb and a['parent_after']==pa for a in record['audits']), code='AR_VALIDATE_AUDITS_005')
        native_sources={NORMAL[s][0] for s in changed_sources}
        for source in SOURCES:
            if source not in native_sources | {'production_run'}:
                require(anchor['proofs'][source] == record['proofs'][source], code='AR_VALIDATE_AUDITS_006')
        for key in ('rules','acl'):require(anchor['protection'][key] == record['protection'][key], code='AR_VALIDATE_AUDITS_007')
        binding = StateBinding('production_run',**record['bindings']['production_run'])
        validate_ledger(encode(pb),binding);validate_ledger(encode(pa),binding)
        require(digest(pb) == anchor['before']['production_run']
            and digest(pa) == record['before']['production_run']
            and digest(pb['sources']['amazon']) == digest(pa['sources']['amazon']) == pins['parent']
            and pa['generation'] == pb['generation']+2*len(record['audits'])
            and all(pa[k] == pb[k] for k in ('schema','binding'))
            and all(pa['sources'][s] == pb['sources'][s] for s in pb['sources'] if s not in changed_sources), code='AR_VALIDATE_AUDITS_008')
        for parent in (pb,pa):
            for source in changed_sources:
                state = parent['sources'][source]
                require(state['phase']=='ready' and not state['attempt'] and not state['error'] and not state['counts'].get('failure',0), code='AR_VALIDATE_AUDITS_009')
    else:require(fingerprint(anchor) == fingerprint(record), code='AR_VALIDATE_AUDITS_010')
    for audit in record['scheduled_observations']:
        require(set(audit) == {'source','run_id','job_id','snapshot','independent_readback','write_zero_verified','evidence_sha256'}
            and audit['source'] in NORMAL and type(audit['run_id']) is int and type(audit['job_id']) is int
            and audit['run_id'] not in used and audit['snapshot'] == fingerprint(record)
            and audit['independent_readback'] is True and audit['write_zero_verified'] is True
            and re.fullmatch('[0-9a-f]{64}',audit['evidence_sha256']), code='AR_VALIDATE_AUDITS_011')
        used.add(audit['run_id'])


def title(mode, record_hash, failed_run=None): return f"amazon-pending-{case_pins(failed_run)['run']}-{mode}-{record_hash}"


def history(github,workflow='amazon-pending-recovery.yml'):
    result=[];page=1;total=None
    while total is None or len(result)<total:
        data=github.get(f'actions/workflows/{workflow}/runs?per_page=100&page={page}')
        if total is None:total=data['total_count']
        require(type(total) is int and 0<=total<=10000 and data['total_count']==total, code='AR_HISTORY_001')
        rows=data['workflow_runs'];require(rows or len(result)==total, code='AR_HISTORY_002')
        result.extend(rows);require(len(result)<=total and len({r['id'] for r in result})==len(result), code='AR_HISTORY_003');page+=1
    return result


def successful_job(github,run_id,job_id,name,steps):
    data=github.get(f'actions/runs/{run_id}/jobs?per_page=100')
    require(data['total_count']==len(data['jobs'])<=100, code='AR_SUCCESSFUL_JOB_001')
    selected=[j for j in data['jobs'] if j['id']==job_id and j['name']==name]
    require(len(selected)==1, code='AR_SUCCESSFUL_JOB_002');job=selected[0]
    require(job['status']=='completed' and job['conclusion']=='success' and job['runner_group_name']=='GitHub Actions'
        and job['labels'] in (['ubuntu-latest'],['ubuntu-24.04']), code='AR_SUCCESSFUL_JOB_003')
    for name in steps:
        found=[s for s in job['steps'] if s['name']==name]
        require(len(found)==1 and found[0]['status']=='completed' and found[0]['conclusion']=='success', code='AR_SUCCESSFUL_JOB_004')
    return job


def scheduled_evidence(record,github,head):
    for audit in [*record['audits'],*record['scheduled_observations']]:
        native,path,job_name,step=NORMAL[audit['source']]
        run=github.get(f"actions/runs/{audit['run_id']}")
        require(run['id']==audit['run_id'] and run['event']=='schedule' and run['head_branch']=='main'
            and run['path']==path and run['run_attempt']==1 and run['status']=='completed'
            and run['actor']['login']==run['triggering_actor']['login']==REPO.split('/')[0], code='AR_SCHEDULED_EVIDENCE_001')
        if run['head_sha']!=head:
            ancestry=github.get(f"compare/{run['head_sha']}...{head}")
            require(ancestry['status'] in {'ahead','identical'} and ancestry['merge_base_commit']['sha']==run['head_sha'], code='AR_SCHEDULED_EVIDENCE_002')
        if audit in record['audits']:
            require(run['conclusion']=='success', code='AR_SCHEDULED_EVIDENCE_003')
            successful_job(github,audit['run_id'],audit['job_id'],job_name,[step])
        else:
            # A failed/skipped scheduled run is observation only, never authority
            # to explain a changed snapshot or to label it normal.
            require(run['conclusion'] in {'failure','skipped','cancelled'}, code='AR_SCHEDULED_EVIDENCE_004')
            jobs=github.get(f"actions/runs/{audit['run_id']}/jobs?per_page=100")
            require(jobs['total_count']==len(jobs['jobs'])<=100
                and any(j['id']==audit['job_id'] and j['name']==job_name and j['status']=='completed' for j in jobs['jobs']), code='AR_SCHEDULED_EVIDENCE_005')


class ArtifactGitHub(GitHub):
    def artifact_bytes(self,artifact_id):
        import requests
        from urllib.parse import urlsplit
        from urllib.error import HTTPError
        url=f'https://api.github.com/repos/{REPO}/actions/artifacts/{int(artifact_id)}/zip'
        response=requests.get(url,headers={'Authorization':'Bearer '+self.token,'Accept':'application/vnd.github+json'},
                              timeout=30,allow_redirects=False,stream=True)
        if response.status_code==302:
            location=response.headers.get('Location','');response.close();parsed=urlsplit(location)
            require(parsed.scheme=='https' and parsed.hostname and not parsed.username and not parsed.password, code='AR_ARTIFACT_BYTES_001')
            # The signed download URL receives NO GitHub token/cookie.
            response=requests.get(location,timeout=30,allow_redirects=False,stream=True)
        try:
            if response.status_code!=200:raise HTTPError('https://api.github.com',response.status_code,'artifact_read_failed',None,None)
            data=bytearray()
            for block in response.iter_content(16384):
                data.extend(block);require(len(data)<=131072, code='AR_ARTIFACT_BYTES_002')
            return bytes(data)
        finally:response.close()


def preview_evidence(att,record,env,github):
    rid=int(att['preview_run_id']);previous=github.get(f'actions/runs/{rid}')
    require(previous['status']=='completed' and previous['conclusion']=='success' and previous['run_attempt']==1
        and previous['event']=='workflow_dispatch' and previous['head_sha']==env['GITHUB_SHA']
        and previous['head_branch']=='main' and previous['path']==WORKFLOW
        and previous['display_title']==title('preview',digest(record),record['failed_run'])
        and previous['actor']['login']==previous['triggering_actor']['login']==REPO.split('/')[0]
        and int(previous['id'])!=int(env['GITHUB_RUN_ID']), code='AR_PREVIEW_EVIDENCE_001')
    successful_job(github,rid,int(att['preview_job_id']),'reconcile',[PROCESS_STEP,RECEIPT_STEP])
    data=github.get(f'actions/runs/{rid}/artifacts?per_page=100')
    require(data['total_count']==len(data['artifacts'])<=100, code='AR_PREVIEW_EVIDENCE_002')
    selected=[a for a in data['artifacts'] if a['name']==f'amazon-preview-{rid}']
    require(len(selected)==1, code='AR_PREVIEW_EVIDENCE_003');artifact=selected[0]
    require(not artifact['expired'] and 0<artifact['size_in_bytes']<=65536
        and artifact['workflow_run']['id']==rid and artifact['workflow_run']['head_sha']==env['GITHUB_SHA'], code='AR_PREVIEW_EVIDENCE_004')
    raw=github.artifact_bytes(artifact['id']);require(sha(raw)==att['preview_artifact_sha256'], code='AR_PREVIEW_EVIDENCE_005')
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        require(archive.namelist()==['preview-receipt.json'] and archive.infolist()[0].file_size<=16384, code='AR_PREVIEW_EVIDENCE_006')
        payload=archive.read('preview-receipt.json');receipt=json.loads(payload);require(payload==encode(receipt), code='AR_PREVIEW_EVIDENCE_007')
    expected=dict(schema=1,case_run_id=record['failed_run'],run_id=rid,head_sha=env['GITHUB_SHA'],record_sha256=digest(record),
        success=True,stage='complete',mode='preview',state_write_requests=0,financial_write_calls=0,
        independent_readback=True,before_snapshot_sha256=digest(fingerprint(record)),
        after_snapshot_sha256=digest(fingerprint(record)),amazon_gmail='not_attempted',production_run='not_attempted')
    require(encode(receipt)==encode(expected) and digest(receipt)==att['preview_receipt_sha256']
        and att['preview_independent_readback'] is True
        and att['preview_independent_snapshot_sha256']==digest(fingerprint(record)), code='AR_PREVIEW_EVIDENCE_008')


def current_auth_evidence(github,head):
    """Pinned auth-only success is evidence, never permission to release state."""
    auth=github.get(f'actions/runs/{AUTH_RUN}')
    require(auth['id']==AUTH_RUN and auth['head_sha']==AUTH_HEAD and auth['head_branch']=='main'
        and auth['event']=='workflow_dispatch' and auth['path']==WORKFLOW and auth['run_attempt']==1
        and auth['status']=='completed' and auth['conclusion']=='success'
        and auth['display_title']=='amazon-auth-readonly-'+AUTH_HEAD
        and auth['actor']['login']==auth['triggering_actor']['login']==REPO.split('/')[0], code='AR_AUTH_001')
    ancestry=github.get(f'compare/{AUTH_HEAD}...{head}')
    require(ancestry['status'] in {'ahead','identical'} and ancestry['merge_base_commit']['sha']==AUTH_HEAD, code='AR_AUTH_002')
    require(github.get('contents/app/amazon_auth_diagnostic.py?ref='+head)['sha']==AUTH_SOURCE_BLOB, code='AR_AUTH_003')
    job=successful_job(github,AUTH_RUN,AUTH_JOB,'reconcile',['Diagnose existing Gmail OAuth without mail or state access'])
    skipped=[s for s in job['steps'] if s['name']==PROCESS_STEP]
    require(len(skipped)==1 and skipped[0]['conclusion']=='skipped', code='AR_AUTH_004')


def boundary(env, head, github, mode, record_hash):
    pins=selected_case(env)
    require(mode in {'preview', 'release'} and re.fullmatch('[0-9a-f]{40}', head)
        and re.fullmatch('[0-9a-f]{64}', record_hash)
        and env.get('GITHUB_ACTIONS') == 'true' and env.get('RUNNER_ENVIRONMENT') == 'github-hosted'
        and env.get('RUNNER_OS') == 'Linux' and env.get('GITHUB_REPOSITORY') == REPO
        and env.get('GITHUB_EVENT_NAME') == 'workflow_dispatch' and env.get('GITHUB_REF') == 'refs/heads/main'
        and env.get('GITHUB_ACTOR') == env.get('GITHUB_TRIGGERING_ACTOR') == REPO.split('/')[0]
        and env.get('GITHUB_RUN_ATTEMPT') == '1'
        and head == env.get('EXPECTED_SHA') == env.get('GITHUB_SHA') == env.get('GITHUB_WORKFLOW_SHA') == env.get('KAKEIBO_VALIDATED_MAIN_SHA')
        and env.get('GITHUB_WORKFLOW_REF') == f'{REPO}/{WORKFLOW}@refs/heads/main'
        and env.get('RUNNER_DEBUG', '0') != '1' and not env.get('ACTIONS_STEP_DEBUG') and not env.get('ACTIONS_RUNNER_DEBUG')
        and not env.get('GEMINI_API_KEY') and not env.get('GOOGLE_GMAIL_TOKEN_JSON')
        and all(env.get(k) == v for k, v in FLAGS.items())
        and env.get('KAKEIBO_CORE_SCHEDULE_ENABLED') == pins['core_flag'] and env.get('KAKEIBO_CARD_SCHEDULE_ENABLED') == 'true'
        and env.get('CONFIRM', '') == (pins['confirm'] if mode == 'release' else ''), code='AR_BOUNDARY_001')
    require(github.get('git/ref/heads/main')['object']['sha'] == head, code='AR_BOUNDARY_002')
    rid = int(env['GITHUB_RUN_ID']); run = github.get(f'actions/runs/{rid}')
    require(run['id'] == rid and run['head_sha'] == head and run['head_branch'] == 'main' and run['run_attempt'] == 1
        and run['event'] == 'workflow_dispatch' and run['status'] == 'in_progress'
        and run['path'] == WORKFLOW and run['display_title'] == title(mode, record_hash,pins['run'])
        and run['actor']['login'] == run['triggering_actor']['login'] == REPO.split('/')[0], code='AR_BOUNDARY_003')
    old = github.get(f"actions/runs/{pins['run']}")
    require(old['id'] == pins['run'] and old['conclusion'] == 'failure' and old['status'] == 'completed' and old['run_attempt'] == 1
            and old['head_sha'] == pins['head'] and old['head_branch'] == 'main' and old['event'] == pins['event']
            and old['path'] == '.github/workflows/kakeibo-production.yml', code='AR_BOUNDARY_004')
    if pins['run']==CURRENT_FAILED_RUN:current_auth_evidence(github,head)
    for status in ('in_progress', 'queued', 'waiting', 'pending', 'requested'):
        runs = github.get(f'actions/runs?status={status}&per_page=100')
        require(runs['total_count'] == len(runs['workflow_runs']) <= 100
                and all(r['id'] == rid for r in runs['workflow_runs']), code='AR_BOUNDARY_005')
    if mode == 'release':
        runs = history(github)
        require(any(r['id'] == rid for r in runs), code='AR_BOUNDARY_006')
        # Any previous release/unknown dispatch consumes this fixed case, even if it crashed before writing.
        if pins['run']==CURRENT_FAILED_RUN:
            # Other fixed cases/auth-only diagnostics have disjoint pinned
            # target hashes. They cannot consume or authorize this new case.
            runs=[r for r in runs if r['id']==rid or r['display_title'].startswith(f"amazon-pending-{pins['run']}-")]
        require(all(r['id'] == rid or r['display_title'].startswith(f"amazon-pending-{pins['run']}-preview-") for r in runs), code='AR_BOUNDARY_007')


def approval(att, record, env, mode, now, github):
    age = (now - datetime.fromisoformat(att['observed_at'])).total_seconds()
    expires = datetime.fromisoformat(att['approval']['expires_at'])
    require(0 <= age <= 900 and now < expires and (expires - datetime.fromisoformat(att['observed_at'])).total_seconds() <= 900
        and att['main_sha'] == env['GITHUB_SHA'] and att['operation'] == mode
        and att['financial_write_authority'] is False and att['state_release_authorized'] is (mode == 'release')
        and att['record_sha256'] == env['RECORD_SHA256'] == digest(record), code='AR_APPROVAL_001')
    if mode == 'release':
        preview_evidence(att,record,env,github)


class Memory:
    def __init__(self, raw): self.raw = raw
    def read(self): return self.raw
    def write(self, raw): self.raw = raw


def authorization_guard(live_check, approval_check, report):
    def check():
        live_check()
        # Expiry denies starting effects, not completion of the exact two-state
        # operation already started. Live execution/state checks still apply.
        if all(report.get(s) == 'not_attempted' for s in TARGETS): approval_check()
    return check


def proposed(record, raws, bindings):
    validate_record(record)
    pins=case_pins(record['failed_run'])
    native = validate(raws['amazon_gmail'], bindings['amazon_gmail'])
    parent = validate_ledger(raws['production_run'], bindings['production_run'])
    require(sha(raws['amazon_gmail']) == pins['native']
        and native['generation'] == pins['generation'] and native['phase'] == 'pending' and bool(native['attempt'])
        and parent['generation'] >= pins['parent_min'] and digest(parent['sources']['amazon']) == pins['parent']
        and parent['sources']['amazon']['phase'] == 'pending'
        and bool(parent['sources']['amazon']['attempt']) and parent['sources']['amazon']['error'] == 'source_execution_failed'
        and all(v['phase'] == 'ready' and not v['attempt'] and not v['error'] for k,v in parent['sources'].items() if k != 'amazon'), code='AR_PROPOSED_001')
    with sqlite3.connect(':memory:') as db:
        db.deserialize(base64.b64decode(native['files']['recurring.sqlite3']['data'], validate=True))
        db.execute('PRAGMA trusted_schema=OFF'); db.execute('PRAGMA query_only=ON')
        require(db.execute('PRAGMA integrity_check').fetchall() == [('ok',)], code='AR_PROPOSED_002')
        cp = db.execute('SELECT successful_window_end,run_id FROM recurring_checkpoint').fetchall()
        require(len(cp) == 1 and cp[0][0] == pins['checkpoint'], code='AR_PROPOSED_003')
        last = db.execute('SELECT status,window_end FROM recurring_runs WHERE run_id=?', (cp[0][1],)).fetchone()
        require(last is not None and last[0] in {'complete','noop'} and last[1] == pins['checkpoint'], code='AR_PROPOSED_004')
    result = {}
    for source in TARGETS:
        require(sha(raws[source]) == record['before'][source], code='AR_PROPOSED_005')
        memory = Memory(raws[source]); arguments = dict(observed_digest=sha(raws[source]), evidence_reference=digest(record))
        if source == 'amazon_gmail': DurableState(memory, bindings[source]).release_after_reconciliation(**arguments)
        else: ProductionLedger(memory, bindings[source]).release_after_reconciliation('amazon', **arguments)
        result[source] = memory.raw
    expected_native = deepcopy(native); expected_native.update(generation=pins['generation']+1, phase='ready', attempt='')
    expected_parent = deepcopy(parent); expected_parent['generation'] += 1
    expected_parent['sources']['amazon'].update(phase='ready', attempt='', error='')
    require(json.loads(result['amazon_gmail']) == expected_native and json.loads(result['production_run']) == expected_parent, code='AR_PROPOSED_006')
    return result


def recover(record, bindings, readonly, observe, guard, *, mode='preview', writer_factory=None, report=None):
    report = {} if report is None else report
    report.update(success=False, stage='preflight', amazon_gmail='not_attempted', production_run='not_attempted',
                  financial_write_calls=0, automatic_retry=False, rollback=False)
    validate_record(record); require(mode in {'preview','release'}, code='AR_RECOVER_001')
    checked('live_boundary',guard); current = observe()
    protection_match(current['protection'],record['protection'],'AR_PRE')
    proofs_match(current['proofs'],record['proofs'],'AR_PRE')
    for source in SOURCES:
        require(bindings[source] == StateBinding(source, **record['bindings'][source]), code='AR_RECOVER_002')
    expected = {s: readonly[s].read() for s in TARGETS}
    payloads_match(current['raws'],expected,'AR_PRE')
    after = proposed(record, expected, bindings)
    proofs = deepcopy(record['proofs'])
    def recheck(changed=None):
        snap = observe(); protection_match(snap['protection'],record['protection'],'AR_RECHECK')
        payloads_match(snap['raws'],expected,'AR_RECHECK')
        proofs_match(snap['proofs'],proofs,'AR_RECHECK',ignored=(changed,) if changed else ())
        if changed: proofs[changed] = snap['proofs'][changed]
        return digest(dict(before={s:sha(snap['raws'][s]) for s in TARGETS},proofs=snap['proofs'],protection=snap['protection']))
    checked('live_boundary',guard); recheck()
    if mode == 'release':
        require(writer_factory is not None, code='AR_RECOVER_003')
        for source in TARGETS:
            report['stage'] = source + '_prewrite_guard'
            checked('live_boundary',guard); recheck(); report['stage'] = source + '_release'
            # Allocate only this exact state target after all independent checks.
            transport = writer_factory(source)
            wrapped = ReleaseOnlyTransport(transport, sha(after[source]))
            arguments = dict(observed_digest=sha(expected[source]), evidence_reference=digest(record))
            report[source] = 'attempted_unknown'
            if source == 'amazon_gmail': DurableState(wrapped, bindings[source]).release_after_reconciliation(**arguments)
            else: ProductionLedger(wrapped, bindings[source]).release_after_reconciliation('amazon', **arguments)
            report['stage'] = source + '_independent_readback'
            require(checked(source+'_direct_readback',readonly[source].read) == after[source], code='AR_RECOVER_004')
            expected[source] = after[source]; recheck(changed=source)
            report[source] = 'ready_verified'
    report['stage']='final_guard'
    checked('live_boundary',guard); final_fingerprint = recheck()
    report.update(success=True, stage='complete', mode=mode, checkpoint_unchanged=True,
                  protected_content_unchanged=True, state_write_requests=2 if mode == 'release' else 0,
                  independent_readback=True,before_snapshot_sha256=digest(fingerprint(record)),after_snapshot_sha256=final_fingerprint)
    return report


def observation(drive, sheets, bindings, projection_folder):
    from .aupay_card_window_preview import ReadOnlyState
    from .aupay_card_first_window_apply import financial_data
    from .projection_store import DriveProjectionStore
    from .projection_cache import RollingProjectionStore
    from .amazon_money import validate_book
    from .amazon_money_runtime import _require_closed_money
    raws, proofs = {}, {}
    for source in SOURCES:
        raws[source], proofs[source] = checked('observe_initial_'+source,ReadOnlyState(drive, bindings[source]).observe)
    for source in SOURCES[2:]:
        state = validate(raws[source], bindings[source]); require(state['phase'] == 'ready' and not state['attempt'], code='AR_OBSERVATION_001')
    sid = bindings['amazon_gmail'].spreadsheet_id
    financial = checked('financial',lambda:financial_data(sheets, sid, include_controls=True))
    store = RollingProjectionStore(DriveProjectionStore(drive, projection_folder, sid, precreated=True))
    documents = {key:checked('document_'+key,lambda:store.read(key)) for key in DOCUMENTS}
    checked('money_book',lambda:validate_book(documents['money']))
    checked('money_book',lambda:_require_closed_money(documents['money']))
    rules = {render:checked('rules',lambda:sheets.spreadsheets().values().get(spreadsheetId=sid, range="'カテゴリ自動分類ルール'!A:R",
             valueRenderOption=render).execute(num_retries=0).get('values', [])) for render in ('UNFORMATTED_VALUE','FORMULA')}
    ids = sorted({sid, projection_folder, bindings['amazon_gmail'].folder_id, *(b.file_id for b in bindings.values())})
    acl = {fid:checked('acl',lambda:drive.files().get(fileId=fid, supportsAllDrives=True,
           fields='id,mimeType,trashed,permissions(id,type,role,emailAddress)').execute(num_retries=0)) for fid in ids}
    for source in SOURCES:
        raw, proof = checked('observe_repeat_'+source,ReadOnlyState(drive, bindings[source]).observe)
        require(raw == raws[source] and proof == proofs[source], code='AR_OBSERVATION_002')
    return dict(raws=raws, proofs=proofs, protection=dict(
        financial=digest({t+'|'+v:rows for (t,v),rows in financial.items()}), documents=digest(documents),
        rules=digest(rules), acl=digest(acl), peers=digest({s:sha(raws[s]) for s in SOURCES[2:]})))


def run(env, report):
    from cryptography.hazmat.primitives import serialization
    from .private_state_bindings import decode_environment, unwrap
    from .google_clients import read_only_drive_service, read_only_sheets_service, credentials
    from .aupay_card_window_evidence import GetOnly
    from googleapiclient.discovery import build
    root = Path(__file__).resolve().parents[1]
    head = subprocess.check_output(['git','rev-parse','HEAD'], cwd=root, text=True).strip()
    tree = subprocess.check_output(['git','rev-parse','HEAD^{tree}'], cwd=root, text=True).strip()
    mode, record_hash = env.get('MODE','preview'), env.get('RECORD_SHA256','')
    github = ArtifactGitHub(env); guard = lambda: boundary(env, head, github, mode, record_hash)
    report['stage'] = 'execution_boundary'; guard()
    info = json.loads(env['GOOGLE_SERVICE_ACCOUNT_JSON'])
    key = serialization.load_pem_private_key(info['private_key'].encode(), password=None)
    now = datetime.now(timezone.utc); report['stage'] = 'signed_evidence'
    record, att = decode_capsule(env['RECOVERY_CAPSULE'], key, tree, now, label=LABEL,
        scope='amazon_pending_state_'+mode, max_ttl=900, record_validator=validate_record)
    require(record['failed_run']==selected_case(env)['run'], code='AR_CASE_003')
    approval(att, record, env, mode, now, github)
    scheduled_evidence(record,github,head)
    signed_guard = authorization_guard(guard,
        lambda: approval(att, record, env, mode, datetime.now(timezone.utc), github), report)
    decoded, _ = decode_environment(env)
    bindings = {s:StateBinding(s, decoded['SPREADSHEET_ID'], decoded['KAKEIBO_STATE_FOLDER_ID'], decoded[v])
        for s,v in [('amazon_gmail','AMAZON_STATE_FILE_ID'),('production_run','KAKEIBO_RUN_LEDGER_FILE_ID'),
                    ('au_pay_card_gmail','AUPAY_CARD_STATE_FILE_ID'),('bank_pdf_drive','BANK_STATE_FILE_ID')]}
    projection = unwrap('KAKEIBO_PROJECTION_FOLDER_ID', env['KAKEIBO_PROJECTION_FOLDER_ID'], info['private_key'])
    require(projection == record['projection_folder_id'], code='AR_RUN_001')
    deadline = time.monotonic()+600
    drive, sheets = GetOnly(read_only_drive_service(), deadline), GetOnly(read_only_sheets_service(), deadline)
    readonly = {s:DriveStateTransport(drive,b) for s,b in bindings.items()}
    observe = lambda: observation(drive,sheets,bindings,projection)
    def writer(source):
        require(mode == 'release' and source in TARGETS, code='AR_RUN_WRITER_001')
        # Drive-only scope; no Sheets mutation client, original movement or other target.
        service = build('drive','v3',credentials=credentials(['https://www.googleapis.com/auth/drive']),cache_discovery=False)
        return DriveStateTransport(service,bindings[source])
    recover(record,bindings,readonly,observe,signed_guard,mode=mode,writer_factory=writer,report=report)
    if mode == 'preview':
        receipt=dict(schema=1,case_run_id=record['failed_run'],run_id=int(env['GITHUB_RUN_ID']),head_sha=head,
            record_sha256=digest(record),**{k:report[k] for k in ('success','stage','mode','state_write_requests',
            'financial_write_calls','independent_readback','before_snapshot_sha256','after_snapshot_sha256','amazon_gmail','production_run')})
        require(receipt['before_snapshot_sha256']==receipt['after_snapshot_sha256'], code='AR_RUN_002')
        destination=Path(env['PREVIEW_RECEIPT_PATH']).resolve()
        require(destination.parent==Path(env['RUNNER_TEMP']).resolve() and destination.name=='preview-receipt.json', code='AR_RUN_003')
        with destination.open('xb') as output:output.write(encode(receipt))


def main():
    report = dict(success=False, stage='entry', amazon_gmail='not_attempted', production_run='not_attempted',
                  financial_write_calls=0, automatic_retry=False, rollback=False)
    previous_logging = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    try:
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()): run(dict(os.environ), report)
    except Exception as error:
        safe = failure_summary(error)
        report.update(success=False, error='amazon_pending_recovery_stopped',
            **safe,
            partial_or_unknown=any(report.get(s) != 'not_attempted' for s in TARGETS))
    finally:
        logging.disable(previous_logging)
    print(json.dumps(report,sort_keys=True))
    if not report['success']: raise SystemExit(1)


if __name__ == '__main__': main()
