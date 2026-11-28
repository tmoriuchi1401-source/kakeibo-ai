"""Bound state-only recovery for one Amazon failure. No ingestion/financial writer."""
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
from contextlib import redirect_stdout, redirect_stderr

from .drive_run_state import DurableState, DriveStateTransport, StateBinding, StateError, validate
from .production_ledger import ProductionLedger, validate_ledger
from .bank_pending_recovery import ReleaseOnlyTransport
from .aupay_card_reconciliation_entry import decode_capsule, encode
from .aupay_card_window_preview import GitHub, FLAGS
from .aupay_card_reconciliation_diagnostics import exception_summary

REPO = 'tmoriuchi1401-source/kakeibo-ai'
WORKFLOW = '.github/workflows/amazon-pending-recovery.yml'
FAILED_RUN = 46166522669
FAILED_HEAD = 'ecd6995d7b8f58cce54573726e3678ac41bf7db6'
CHECKPOINT = '2026-11-16T01:40:06+09:00'
AUDITED_RECORD_SHA256 = '9ea4bcbbfe1e499026cceb654d75a4483e33ed5cd5589715217153521a7709d2'
LABEL = b'kakeibo-amazon-pending-state-v1'
CONFIRM = 'RELEASE_AMAZON_PENDING_46166522669'
SOURCES = ('amazon_gmail', 'production_run', 'au_pay_card_gmail', 'bank_pdf_drive')
TARGETS = SOURCES[:2]
DOCUMENTS = ('money', 'money-reviews', 'money-migration', 'money-notices', 'journal')
PROTECTION = {'financial', 'documents', 'rules', 'acl', 'peers'}


def sha(raw): return hashlib.sha256(raw).hexdigest()
def digest(value): return sha(encode(value))
def require(ok):
    if not ok: raise StateError('amazon_pending_recovery_guard_failed')


def validate_record(record):
    require(type(record) is dict and set(record) == {'schema', 'failed_run', 'checkpoint', 'bindings',
            'projection_folder_id', 'before', 'proofs', 'protection'})
    require(digest(record) == AUDITED_RECORD_SHA256 and type(record['schema']) is int and record['schema'] == 1
            and type(record['failed_run']) is int and record['failed_run'] == FAILED_RUN
            and record['checkpoint'] == CHECKPOINT and set(record['bindings']) == set(SOURCES)
            and set(record['before']) == set(TARGETS) and set(record['proofs']) == set(SOURCES)
            and set(record['protection']) == PROTECTION)
    for value in [*record['before'].values(), *record['protection'].values()]:
        require(type(value) is str and re.fullmatch('[0-9a-f]{64}', value))
    for source, proof in record['proofs'].items():
        require(type(proof) is dict and set(proof) == {'sha256','metadata_digest'}
                and all(type(v) is str and re.fullmatch('[0-9a-f]{64}',v) for v in proof.values()))
        if source in TARGETS: require(proof['sha256'] == record['before'][source])
    bindings = record['bindings']
    for value in bindings.values():
        require(type(value) is dict and set(value) == {'spreadsheet_id', 'folder_id', 'file_id'}
                and all(type(v) is str and re.fullmatch('[A-Za-z0-9_-]{10,150}', v) for v in value.values()))
    require(len({v['spreadsheet_id'] for v in bindings.values()}) == len({v['folder_id'] for v in bindings.values()}) == 1
            and len({v['file_id'] for v in bindings.values()}) == 4
            and not ({v['file_id'] for v in bindings.values()} & {bindings[TARGETS[0]]['folder_id'], bindings[TARGETS[0]]['spreadsheet_id']})
            and type(record['projection_folder_id']) is str
            and re.fullmatch('[A-Za-z0-9_-]{10,150}', record['projection_folder_id']))


def title(mode, record_hash): return f'amazon-pending-{FAILED_RUN}-{mode}-{record_hash}'


def boundary(env, head, github, mode, record_hash):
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
        and env.get('KAKEIBO_CORE_SCHEDULE_ENABLED') == 'false' and env.get('KAKEIBO_CARD_SCHEDULE_ENABLED') == 'true'
        and env.get('CONFIRM', '') == (CONFIRM if mode == 'release' else ''))
    require(github.get('git/ref/heads/main')['object']['sha'] == head)
    rid = int(env['GITHUB_RUN_ID']); run = github.get(f'actions/runs/{rid}')
    require(run['id'] == rid and run['head_sha'] == head and run['head_branch'] == 'main' and run['run_attempt'] == 1
        and run['event'] == 'workflow_dispatch' and run['status'] == 'in_progress'
        and run['path'] == WORKFLOW and run['display_title'] == title(mode, record_hash)
        and run['actor']['login'] == run['triggering_actor']['login'] == REPO.split('/')[0])
    old = github.get(f'actions/runs/{FAILED_RUN}')
    require(old['id'] == FAILED_RUN and old['conclusion'] == 'failure' and old['status'] == 'completed' and old['run_attempt'] == 1
            and old['head_sha'] == FAILED_HEAD and old['head_branch'] == 'main' and old['event'] == 'workflow_dispatch'
            and old['path'] == '.github/workflows/kakeibo-production.yml')
    for status in ('in_progress', 'queued', 'waiting', 'pending', 'requested'):
        runs = github.get(f'actions/runs?status={status}&per_page=100')
        require(runs['total_count'] == len(runs['workflow_runs']) <= 100
                and all(r['id'] == rid for r in runs['workflow_runs']))
    if mode == 'release':
        runs = github.get('actions/workflows/amazon-pending-recovery.yml/runs?per_page=100')
        require(runs['total_count'] == len(runs['workflow_runs']) <= 100 and any(r['id'] == rid for r in runs['workflow_runs']))
        # Any previous release/unknown dispatch consumes this fixed case, even if it crashed before writing.
        require(all(r['id'] == rid or (r['display_title'].startswith(f'amazon-pending-{FAILED_RUN}-preview-')
                    and r['status'] == 'completed' and r['conclusion'] == 'success' and r['run_attempt'] == 1
                    and r['head_branch'] == 'main') for r in runs['workflow_runs']))


def approval(att, record, env, mode, now, github):
    age = (now - datetime.fromisoformat(att['observed_at'])).total_seconds()
    expires = datetime.fromisoformat(att['approval']['expires_at'])
    require(0 <= age <= 900 and now < expires and (expires - datetime.fromisoformat(att['observed_at'])).total_seconds() <= 900
        and att['main_sha'] == env['GITHUB_SHA'] and att['operation'] == mode
        and att['financial_write_authority'] is False and att['state_release_authorized'] is (mode == 'release')
        and att['record_sha256'] == env['RECORD_SHA256'] == digest(record))
    if mode == 'release':
        previous = github.get(f"actions/runs/{int(att['preview_run_id'])}")
        require(previous['status'] == 'completed' and previous['conclusion'] == 'success' and previous['run_attempt'] == 1
            and previous['event'] == 'workflow_dispatch' and previous['head_sha'] == env['GITHUB_SHA']
            and previous['head_branch'] == 'main' and previous['path'] == WORKFLOW
            and previous['display_title'] == title('preview', digest(record))
            and previous['actor']['login'] == previous['triggering_actor']['login'] == REPO.split('/')[0]
            and int(previous['id']) != int(env['GITHUB_RUN_ID']))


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
    native = validate(raws['amazon_gmail'], bindings['amazon_gmail'])
    parent = validate_ledger(raws['production_run'], bindings['production_run'])
    require(native['generation'] == 159 and native['phase'] == 'pending' and bool(native['attempt'])
        and parent['generation'] == 1447 and parent['sources']['amazon']['phase'] == 'pending'
        and bool(parent['sources']['amazon']['attempt']) and parent['sources']['amazon']['error'] == 'source_execution_failed'
        and all(v['phase'] == 'ready' and not v['attempt'] and not v['error'] for k,v in parent['sources'].items() if k != 'amazon'))
    with sqlite3.connect(':memory:') as db:
        db.deserialize(base64.b64decode(native['files']['recurring.sqlite3']['data'], validate=True))
        db.execute('PRAGMA trusted_schema=OFF'); db.execute('PRAGMA query_only=ON')
        require(db.execute('PRAGMA integrity_check').fetchall() == [('ok',)])
        cp = db.execute('SELECT successful_window_end,run_id FROM recurring_checkpoint').fetchall()
        require(len(cp) == 1 and cp[0][0] == CHECKPOINT)
        last = db.execute('SELECT status,window_end FROM recurring_runs WHERE run_id=?', (cp[0][1],)).fetchone()
        require(last is not None and last[0] in {'complete','noop'} and last[1] == CHECKPOINT)
    result = {}
    for source in TARGETS:
        require(sha(raws[source]) == record['before'][source])
        memory = Memory(raws[source]); arguments = dict(observed_digest=sha(raws[source]), evidence_reference=digest(record))
        if source == 'amazon_gmail': DurableState(memory, bindings[source]).release_after_reconciliation(**arguments)
        else: ProductionLedger(memory, bindings[source]).release_after_reconciliation('amazon', **arguments)
        result[source] = memory.raw
    expected_native = deepcopy(native); expected_native.update(generation=160, phase='ready', attempt='')
    expected_parent = deepcopy(parent); expected_parent['generation'] = 1448
    expected_parent['sources']['amazon'].update(phase='ready', attempt='', error='')
    require(json.loads(result['amazon_gmail']) == expected_native and json.loads(result['production_run']) == expected_parent)
    return result


def recover(record, bindings, readonly, observe, guard, *, mode='preview', writer_factory=None, report=None):
    report = {} if report is None else report
    report.update(success=False, stage='preflight', amazon_gmail='not_attempted', production_run='not_attempted',
                  financial_write_calls=0, automatic_retry=False, rollback=False)
    validate_record(record); require(mode in {'preview','release'})
    guard(); current = observe()
    require(current['protection'] == record['protection'] and current['proofs'] == record['proofs'])
    for source in SOURCES:
        require(bindings[source] == StateBinding(source, **record['bindings'][source]))
    expected = {s: readonly[s].read() for s in TARGETS}
    require(all(current['raws'][s] == expected[s] for s in TARGETS))
    after = proposed(record, expected, bindings)
    proofs = deepcopy(record['proofs'])
    def recheck(changed=None):
        snap = observe(); require(snap['protection'] == record['protection'])
        require(all(snap['raws'][s] == expected[s] for s in TARGETS))
        require(all(snap['proofs'][s] == proofs[s] for s in SOURCES if s != changed))
        if changed: proofs[changed] = snap['proofs'][changed]
    guard(); recheck()
    if mode == 'release':
        require(writer_factory is not None)
        for source in TARGETS:
            guard(); recheck(); report['stage'] = source + '_release'
            # Allocate only this exact state target after all independent checks.
            transport = writer_factory(source)
            wrapped = ReleaseOnlyTransport(transport, sha(after[source]))
            arguments = dict(observed_digest=sha(expected[source]), evidence_reference=digest(record))
            report[source] = 'attempted_unknown'
            if source == 'amazon_gmail': DurableState(wrapped, bindings[source]).release_after_reconciliation(**arguments)
            else: ProductionLedger(wrapped, bindings[source]).release_after_reconciliation('amazon', **arguments)
            report['stage'] = source + '_independent_readback'
            require(readonly[source].read() == after[source])
            expected[source] = after[source]; recheck(changed=source)
            report[source] = 'ready_verified'
    guard(); recheck()
    report.update(success=True, stage='complete', mode=mode, checkpoint_unchanged=True,
                  protected_content_unchanged=True, state_write_requests=2 if mode == 'release' else 0)
    return report


def observation(drive, sheets, bindings, projection_folder):
    from .aupay_card_window_preview import ReadOnlyState
    from .aupay_card_first_window_apply import financial_data
    from .projection_store import DriveProjectionStore
    from .projection_cache import RollingProjectionStore
    from .amazon_money import validate_book
    from .amazon_money_runtime import _require_closed_money
    raws, proofs = {}, {}
    for source in SOURCES: raws[source], proofs[source] = ReadOnlyState(drive, bindings[source]).observe()
    for source in SOURCES[2:]:
        state = validate(raws[source], bindings[source]); require(state['phase'] == 'ready' and not state['attempt'])
    sid = bindings['amazon_gmail'].spreadsheet_id
    financial = financial_data(sheets, sid, include_controls=True)
    store = RollingProjectionStore(DriveProjectionStore(drive, projection_folder, sid, precreated=True))
    documents = {key:store.read(key) for key in DOCUMENTS}
    validate_book(documents['money']); _require_closed_money(documents['money'])
    rules = {render:sheets.spreadsheets().values().get(spreadsheetId=sid, range="'カテゴリ自動分類ルール'!A:R",
             valueRenderOption=render).execute(num_retries=0).get('values', []) for render in ('UNFORMATTED_VALUE','FORMULA')}
    ids = sorted({sid, projection_folder, bindings['amazon_gmail'].folder_id, *(b.file_id for b in bindings.values())})
    acl = {fid:drive.files().get(fileId=fid, supportsAllDrives=True,
           fields='id,mimeType,trashed,permissions(id,type,role,emailAddress)').execute(num_retries=0) for fid in ids}
    for source in SOURCES:
        raw, proof = ReadOnlyState(drive, bindings[source]).observe(); require(raw == raws[source] and proof == proofs[source])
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
    github = GitHub(env); guard = lambda: boundary(env, head, github, mode, record_hash)
    report['stage'] = 'execution_boundary'; guard()
    info = json.loads(env['GOOGLE_SERVICE_ACCOUNT_JSON'])
    key = serialization.load_pem_private_key(info['private_key'].encode(), password=None)
    now = datetime.now(timezone.utc); report['stage'] = 'signed_evidence'
    record, att = decode_capsule(env['RECOVERY_CAPSULE'], key, tree, now, label=LABEL,
        scope='amazon_pending_state_'+mode, max_ttl=900, record_validator=validate_record)
    approval(att, record, env, mode, now, github)
    signed_guard = authorization_guard(guard,
        lambda: approval(att, record, env, mode, datetime.now(timezone.utc), github), report)
    decoded, _ = decode_environment(env)
    bindings = {s:StateBinding(s, decoded['SPREADSHEET_ID'], decoded['KAKEIBO_STATE_FOLDER_ID'], decoded[v])
        for s,v in [('amazon_gmail','AMAZON_STATE_FILE_ID'),('production_run','KAKEIBO_RUN_LEDGER_FILE_ID'),
                    ('au_pay_card_gmail','AUPAY_CARD_STATE_FILE_ID'),('bank_pdf_drive','BANK_STATE_FILE_ID')]}
    projection = unwrap('KAKEIBO_PROJECTION_FOLDER_ID', env['KAKEIBO_PROJECTION_FOLDER_ID'], info['private_key'])
    require(projection == record['projection_folder_id'])
    deadline = time.monotonic()+600
    drive, sheets = GetOnly(read_only_drive_service(), deadline), GetOnly(read_only_sheets_service(), deadline)
    readonly = {s:DriveStateTransport(drive,b) for s,b in bindings.items()}
    observe = lambda: observation(drive,sheets,bindings,projection)
    def writer(source):
        require(mode == 'release' and source in TARGETS)
        # Drive-only scope; no Sheets mutation client, original movement or other target.
        service = build('drive','v3',credentials=credentials(['https://www.googleapis.com/auth/drive']),cache_discovery=False)
        return DriveStateTransport(service,bindings[source])
    recover(record,bindings,readonly,observe,signed_guard,mode=mode,writer_factory=writer,report=report)


def main():
    report = dict(success=False, stage='entry', amazon_gmail='not_attempted', production_run='not_attempted',
                  financial_write_calls=0, automatic_retry=False, rollback=False)
    previous_logging = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    try:
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()): run(dict(os.environ), report)
    except Exception as error:
        safe = exception_summary(error)
        report.update(success=False, error='amazon_pending_recovery_stopped',
            exception_class=safe['exception_class'], http_status=safe['http_status'],
            partial_or_unknown=any(report.get(s) != 'not_attempted' for s in TARGETS))
    finally:
        logging.disable(previous_logging)
    print(json.dumps(report,sort_keys=True))
    if not report['success']: raise SystemExit(1)


if __name__ == '__main__': main()
