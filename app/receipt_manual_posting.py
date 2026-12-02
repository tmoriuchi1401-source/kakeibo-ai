"""Explicit fixed manual-posting intent in the existing receipt owner/store.

No claim, new UUID, financial flag upgrade, AI, source action or retry. Global
accounting evidence is prepared inside the existing Actions concurrency owner;
the approved target/frozen input and expected native rows remain exact.
"""
from copy import deepcopy
from hashlib import sha256
import base64
import json
import re
import time
import zlib

from .drive_run_state import StateError
from .page_receipt_model import digest
from .receipt_reimport_production import encoded
from . import receipt_review_purposes as p
from .receipt_execution_diagnostics import mark

SCHEMA = 'receipt-manual-posting-plan-v1'
INTENT = 'receipt-manual-posting-intent-v1'


def require(value):
    if not value:raise StateError('receipt_manual_posting_changed')


def configuration(env):
    try:info = json.loads(env.get('GOOGLE_RECEIPT_OWNER_TOKEN_JSON', 'null'))
    except (ValueError, TypeError):raise StateError('receipt_manual_posting_changed') from None
    value = info.get('review_manual_posting') if type(info) is dict else None
    if value is None:return None
    require(not any(info.get(k) is not None for k in ('review_draft_reconciliation', 'review_validation_reconciliation')))
    try:
        require(type(value) is dict and set(value) == {'schema', 'record_b64z', 'record_digest'}
                and value['schema'] == SCHEMA + '-config' and type(value['record_b64z']) is str
                and len(value['record_b64z']) <= 44000)
        compressed = base64.b64decode(value['record_b64z'], validate=True)
        require(len(compressed) <= 32768)
        decoder = zlib.decompressobj();raw = decoder.decompress(compressed, 180001)
        require(len(raw) <= 180000 and decoder.eof and not decoder.unconsumed_tail and not decoder.unused_data)
        record = json.loads(raw);require(digest(record) == value['record_digest'])
        return validate_plan(record)
    except (ValueError, TypeError, zlib.error):
        raise StateError('receipt_manual_posting_changed') from None


def pack_plan(plan):
    validate_plan(plan)
    return dict(schema=SCHEMA + '-config', record_digest=digest(plan),
                record_b64z=base64.b64encode(zlib.compress(encoded(plan), 9)).decode('ascii'))


def validate_plan(plan):
    from .receipt_purpose_owner import check_request
    require(type(plan) is dict and set(plan) == {'schema', 'native_file_id', 'native_sha256', 'spreadsheet_id',
            'entries', 'approval_reference', 'not_before', 'expires_at'} and plan['schema'] == SCHEMA)
    for key in ('native_file_id', 'spreadsheet_id'):
        require(type(plan[key]) is str and re.fullmatch('[A-Za-z0-9_-]{10,150}', plan[key]))
    require(type(plan['native_sha256']) is str and re.fullmatch('[a-f0-9]{64}', plan['native_sha256'])
            and type(plan['approval_reference']) is str and 1 <= len(plan['approval_reference']) <= 1000
            and type(plan['not_before']) is int and type(plan['expires_at']) is int
            and 0 < plan['not_before'] < plan['expires_at'] <= plan['not_before'] + 86400
            and type(plan['entries']) is list and 1 <= len(plan['entries']) <= 2 and len(encoded(plan)) <= 180000)
    seen = [set() for _ in range(4)]
    for item in plan['entries']:
        require(type(item) is dict and set(item) == {'entry', 'request', 'row', 'effect'})
        entry = p.check_case(item['entry']);row = item['row'];request = item['request'];effect = item['effect']
        require(entry['kind'] == 'legacy_manual' and not entry['hold_reason'] and 'posting' not in request)
        check_request(request, entry['request_id'])
        require(type(row) is list and len(row) == 10 and all(type(x) is str for x in row)
                and row[:5] == [entry['request_id'], entry['case_id'], entry['source']['source_id'],
                               entry['source']['version'], entry['source']['sha256']]
                and row[7] == '検証済み・未記帳' and json.loads(row[8]) == request['result']
                and request['state'] == 'complete' and request['result']['issues'] == []
                and request['entry_digest'] == digest(entry) and request['native_ref'] == entry['native_ref'])
        snapshot = json.loads(row[5]);p.validate_snapshot(snapshot, entry)
        require(snapshot['inputs']['kind'] == '一般（非医療）' and digest(snapshot) == row[6] == request['snapshot_digest'])
        require(type(effect) is dict and set(effect) == {'rows_digest', 'write_count', 'expense_rows', 'total', 'linked_expense_id'}
                and type(effect['rows_digest']) is str and re.fullmatch('[a-f0-9]{64}', effect['rows_digest'])
                and type(effect['write_count']) is int and 1 <= effect['write_count'] <= 12
                and type(effect['expense_rows']) is int and 0 <= effect['expense_rows'] <= 10
                and type(effect['total']) is int and 1 <= effect['total'] <= 100000000
                and type(effect['linked_expense_id']) is str and len(effect['linked_expense_id']) <= 200)
        for used, value in zip(seen, (entry['request_id'], entry['case_id'], entry['source']['source_id'], entry['source']['sha256'])):
            require(value not in used);used.add(value)
    return plan


def check_intent(value, request, rid):
    """Validate the nested intent without replacing the original zero-write result."""
    from .receipt_purpose_owner import check_request
    require(type(value) is dict and value.get('schema') == INTENT)
    base = {'schema', 'phase', 'approval_digest', 'native_file_id', 'before_request', 'before_row', 'plan', 'plan_json'}
    phase = value.get('phase');keys = set(value)
    require(phase in {'writer_started', 'publishing', 'complete'}
            and (keys in (base, base | {'writing_row'}) if phase == 'writer_started' else
                 keys == base | {'writing_row', 'readback', 'result'} | ({'finished_row'} if phase == 'complete' else set())))
    before = value['before_request'];require('posting' not in before);check_request(before, rid)
    require({k: v for k, v in request.items() if k != 'posting'} == before
            and type(value['approval_digest']) is str and re.fullmatch('[a-f0-9]{64}', value['approval_digest'])
            and type(value['native_file_id']) is str and re.fullmatch('[A-Za-z0-9_-]{10,150}', value['native_file_id']))
    plan = value['plan'];entry = plan['manual_entry'];snapshot = plan['manual_snapshot'];p.validate_snapshot(snapshot, entry)
    require(plan['digest'] == digest({k: v for k, v in plan.items() if k != 'digest'})
            and value['plan_json'] == json.dumps({k: v for k, v in plan.items() if k != 'digest'},
                ensure_ascii=True, sort_keys=True, separators=(',', ':'), allow_nan=False)
            and plan['mode'] == 'receipt-legacy-confirmation-v1' and plan['source'] == entry['source']
            and entry['request_id'] == rid and digest(entry) == before['entry_digest']
            and digest(snapshot) == before['snapshot_digest']
            and value['before_row'][:7] == [rid, entry['case_id'], entry['source']['source_id'], entry['source']['version'],
                                           entry['source']['sha256'], value['before_row'][5], digest(snapshot)]
            and json.loads(value['before_row'][5]) == snapshot and value['before_row'][7] == '検証済み・未記帳'
            and json.loads(value['before_row'][8]) == before['result'])
    if 'writing_row' in value:
        row = value['writing_row'];require(row[:7] == value['before_row'][:7] and row[7] == '記帳照合中'
                                            and json.loads(row[8]) == writing_result(rid, before['snapshot_digest'], entry['purpose'], plan))
    if phase != 'writer_started':
        result = value['result'];readback = value['readback']
        require(result == posted_result(rid, before['snapshot_digest'], entry['purpose'], plan, readback)
                and readback['exact_readback'] is True and readback['plan_digest'] == plan['digest']
                and type(readback['write_count']) is int and readback['write_count'] == len(plan['steps']) > 0)
    if phase == 'complete':
        row = value['finished_row'];require(row[:7] == value['before_row'][:7] and row[7] == '記帳済み' and json.loads(row[8]) == value['result'])


def effect(plan):
    imported = [row for title, row in plan['rows'] if title == '取込データ']
    require(len(imported) == 1)
    return dict(rows_digest=digest(plan['rows']), write_count=len(plan['steps']),
                expense_rows=sum(s['title'] == '支出明細' and s['mode'] == 'append' for s in plan['steps']),
                total=plan['parsed']['total'], linked_expense_id=imported[0][9])


def writing_result(rid, snapshot_digest, purpose, plan):
    return dict(request_id=rid, snapshot_digest=snapshot_digest, purpose=purpose, state='記帳照合中', issues=[],
                posting_authority=False, financial_write_count=None, plan_digest=plan['digest'])


def posted_result(rid, snapshot_digest, purpose, plan, readback):
    return dict(request_id=rid, snapshot_digest=snapshot_digest, purpose=purpose, state='記帳済み', issues=[],
                posting_authority=False, financial_write_count=readback['write_count'], plan_digest=plan['digest'],
                exact_readback=readback['exact_readback'], additional_expense_rows=effect(plan)['expense_rows'],
                linked_expense_id=effect(plan)['linked_expense_id'])


def source_record(rid, intent):
    plan = intent['plan']
    record = dict(state={'writer_started':'writer_started', 'publishing':'publishing', 'complete':'posted'}[intent['phase']],
                  source=deepcopy(plan['source']), parsed=deepcopy(plan['parsed']), entry=deepcopy(plan['manual_entry']),
                  active_request=rid, manual_posting_request=rid, native_plan=deepcopy(plan))
    if 'readback' in intent:record['native_readback'] = deepcopy(intent['readback'])
    return record


def check_source_record(record, requests):
    rid = record['manual_posting_request'];request = requests.get(rid)
    p.check_case(record['entry'])
    require(type(request) is dict and type(request.get('posting')) is dict
            and record['entry']['kind'] == 'legacy_manual' and not record['entry']['hold_reason']
            and record == source_record(rid, request['posting']))


def save_intent(native, rid, intent):
    from .receipt_hosted import KEY
    value = deepcopy(native.value);value[KEY]['requests'][rid]['posting'] = deepcopy(intent)
    value[KEY]['records'][intent['plan']['source']['source_id']] = source_record(rid, intent)
    require(len(encoded(value)) <= 1000000);mark('state_install');native.save(value)


def preflight(native, plan):
    from .receipt_hosted import KEY, ReceiptOwner
    validate_plan(plan);state = ReceiptOwner(native).read()
    require(native.transport.binding.file_id == plan['native_file_id']
            and sha256(native.payload).hexdigest() == plan['native_sha256']
            and native.value['manifest']['spreadsheet_id'] == plan['spreadsheet_id']
            and state['financial_write_enabled'] is False and state['records'] == {}
            and 'review_only_plan' in state
            and set(state['requests']) == {x['entry']['request_id'] for x in plan['entries']})
    for item in plan['entries']:
        require(state['requests'][item['entry']['request_id']] == item['request']
                and item['entry'] in state['review_only_plan']['entries'])
    return state


def prepare_scan(env):
    plan = configuration(env)
    if plan is None:return None
    from .receipt_confirmation_production import open_context
    from pathlib import Path
    _, native, _, _ = open_context(env, False);preflight(native, plan)
    require(env.get('RECEIPT_PARENT_ATTEMPT') and not env.get('RECEIPT_REVIEW_ONLY_PARENT_SHA256'))
    path = Path(env['RECEIPT_SCAN_PLAN'])
    path.write_text(json.dumps(dict(sources=[], multipage_sources=[], hosted_receipts=True, manual_posting=True)), encoding='utf-8')
    path.chmod(0o600)
    return dict(found=len(plan['entries']), written=0, medical_pending=0, medical_detected=0, blocked=0)


def scoped_environment(env):
    scoped = dict(env)
    for key in ('GEMINI_API_KEY', 'GOOGLE_GMAIL_TOKEN_JSON', 'BANK_PDF_RECURRING_AUTHORITY_JSON',
                'AUPAY_CARD_RECURRING_AUTHORITY_JSON', 'BANK_AUDIT_KEY_JSON', 'AUPAY_CARD_AUDIT_KEY_JSON'):
        scoped.pop(key, None)
    return scoped


def execution_request(env, plan, *, apply):
    require(env.get('GITHUB_EVENT_NAME') == 'workflow_dispatch' and env.get('GITHUB_RUN_ATTEMPT') == '1'
            and env.get('GITHUB_ACTOR') == env.get('GITHUB_TRIGGERING_ACTOR') == env.get('GITHUB_REPOSITORY', '').split('/')[0]
            and env.get('RUNNER_DEBUG') != '1' and env.get('MANUAL_SCOPE') == 'drive_receipts'
            and env.get('MANUAL_MODE') == ('apply' if apply else 'preview')
            and plan['not_before'] <= int(time.time()) <= plan['expires_at'])


def post(native, plan, *, writer, port, guard, validate, fresh, apply):
    """One existing financial attempt; no old registration claim or replay."""
    from .receipt_hosted import KEY
    from .receipt_hosted_writer import NativeReceiptWriter, ProductionReceiptAuthority
    preflight(native, plan);guard()
    require(type(writer) is NativeReceiptWriter and (not apply or type(writer.authority) is ProductionReceiptAuthority))
    prepared = []
    for item in plan['entries']:
        entry, row = item['entry'], item['row'];rid = entry['request_id']
        require(port.read(rid) == dict(entry=entry, row=row));validate(entry, json.loads(row[5]));fresh(entry)
        require(port.post_validated('inspect', rid, plan['native_file_id'], sha256(native.payload).hexdigest()) ==
                dict(request_id=rid, verified=True, financial_write_count=0))
        native_plan = writer.prepare_manual(entry, json.loads(row[5]))
        require(effect(native_plan) == item['effect']);prepared.append((item, native_plan))
    guard()
    if not apply:return dict(found=len(prepared), written=0, needs_review=len(prepared), unchanged=0, failure=0)
    for index, (item, prepared_plan) in enumerate(prepared):
        entry, row = item['entry'], item['row'];rid = entry['request_id'];guard();fresh(entry)
        # Re-read the global accounting baseline after each preceding approved
        # target, inside the SAME common Actions lock. Target rows remain fixed.
        if index:
            validate(entry, json.loads(row[5]));native_plan = writer.prepare_manual(entry, json.loads(row[5]))
        else:
            native_plan = prepared_plan  # Writer independently recreates it before its first mutation.
        require(effect(native_plan) == item['effect'] and port.read(rid) == dict(entry=entry, row=row))
        intent = dict(schema=INTENT, phase='writer_started', approval_digest=digest(plan), native_file_id=plan['native_file_id'],
                      before_request=deepcopy(item['request']), before_row=deepcopy(row), plan=native_plan,
                      plan_json=json.dumps({k: v for k, v in native_plan.items() if k != 'digest'},
                          ensure_ascii=True, sort_keys=True, separators=(',', ':'), allow_nan=False))
        save_intent(native, rid, intent)
        answer = port.post_validated('begin', rid, plan['native_file_id'], sha256(native.payload).hexdigest())
        require(answer['row'][:7] == row[:7] and answer['financial_write_count'] == 0)
        intent = deepcopy(native.value[KEY]['requests'][rid]['posting']);intent['writing_row'] = answer['row']
        check_intent(intent, dict(item['request'], posting=intent), rid)
        save_intent(native, rid, intent)
        def verify(expected):
            guard();require(native.transport.read() == native.payload and expected == intent['plan'])
            fresh(entry);require(port.read(rid) == dict(entry=entry, row=intent['writing_row']))
        mark('native');readback = writer.apply(native_plan, verify_intent=verify);verify(native_plan)
        intent.update(phase='publishing', readback=readback, result=posted_result(rid, row[6], entry['purpose'], native_plan, readback))
        save_intent(native, rid, intent)
        answer = port.post_validated('finish', rid, plan['native_file_id'], sha256(native.payload).hexdigest())
        finished = answer['row']
        require(finished[:7] == row[:7] and finished[7] == '記帳済み' and json.loads(finished[8]) == intent['result']
                and port.read(rid) == dict(entry=entry, row=finished))
        guard();fresh(entry);require(writer.reconcile(native_plan)[0] == 'written')
        intent.update(phase='complete', finished_row=finished)
        check_intent(intent, dict(item['request'], posting=intent), rid)
        save_intent(native, rid, intent)
    return dict(found=len(prepared), written=len(prepared), needs_review=0, unchanged=0, failure=0)


def run_from_environment(settings, env, *, apply):
    from .receipt_hosted import production_authority, pdf_source_unowned
    from .receipt_hosted_writer import NativeReceiptWriter, ReviewOnlyReceiptAuthority
    from .receipt_confirmation_production import open_context
    from .receipt_purpose_owner import open_services, review_source_folder
    from .receipt_hosted_review import open_review
    from .utils import now_jst_string
    plan = validate_plan(configuration(env))
    execution_request(env, plan, apply=apply)
    authority = production_authority(settings, env)
    if not apply:
        require(not env.get('RECEIPT_PARENT_ATTEMPT'))
        authority = ReviewOnlyReceiptAuthority(dict(env, RECEIPT_REVIEW_ONLY_PARENT_SHA256=sha256(authority.ledger.payload).hexdigest()), authority.ledger)
    def guard():
        authority.check();require(plan['not_before'] <= int(time.time()) <= plan['expires_at'])
    guard();current, native, db, verify = open_context(env, apply);preflight(native, plan)
    require(current.spreadsheet_id == settings.spreadsheet_id)
    folder = review_source_folder(settings, native, env)
    port = open_review(env, native.value['manifest'], settings.spreadsheet_id, folder)
    from .sheets import SheetsReadPacer
    pacer = getattr(db, '_read_pacer', None) or SheetsReadPacer()
    db._read_pacer = pacer
    services = open_services(settings, native, verify, env, read_pacer=pacer)
    from .google_clients import read_only_drive_service
    reader = read_only_drive_service()
    def fresh(entry):
        def metadata():
            return reader.files().get(fileId=entry['source']['source_id'], fields='id,version,mimeType,parents,trashed,owners(emailAddress)').execute(num_retries=0)
        before = metadata()
        require(before.get('parents') == [folder] and before.get('owners') == [{'emailAddress': native.value['manifest']['owner_email']}]
                and before.get('trashed') is False and before.get('mimeType') == entry['source']['mime_type'])
        require(verify(entry['source'], folder).get('version') == entry['source']['version']
                and pdf_source_unowned(settings, env, entry['source']) is True and metadata() == before)
    def validate(entry, snapshot):
        answer = services.validate(snapshot, entry);services.observe(entry)
        require(answer['state'] == '検証済み・未記帳' and answer['issues'] == [] and answer['financial_write_count'] == 0)
    return post(native, plan, writer=NativeReceiptWriter(db, authority, clock=now_jst_string), port=port,
                guard=guard, validate=validate, fresh=fresh, apply=apply)


def preview_from_environment(env):
    """Parent-only GET preview; never relay owner OAuth into a preview child."""
    from .settings import Settings
    return run_from_environment(Settings(), env, apply=False)
