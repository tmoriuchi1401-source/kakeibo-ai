"""Explicit existing-review processing without inbox scan, AI or source actions.

Reuses the normal hosted parent, ScriptLock, purpose validators and durable
request fences. The ordinary financial writer is never enabled by this mode.
"""
import json
from hashlib import sha256
from pathlib import Path
import re

from .drive_run_state import StateError

FLAG = 'RECEIPT_EXISTING_REVIEW_ONLY'
MARKER = 'existing_review_only'
PDF_TARGET = 'review_pdf_validation_target'


def target_configuration(env):
    try:
        owner = json.loads(env.get('GOOGLE_RECEIPT_OWNER_TOKEN_JSON', 'null'))
    except (ValueError, TypeError):
        return None  # Existing credential validation handles unparseable owner settings.
    if type(owner) is not dict or PDF_TARGET not in owner:
        return None
    target = owner[PDF_TARGET]
    digests = {'entry_digest', 'snapshot_digest', 'native_before_sha256'}
    if (type(target) is not dict or set(target) != digests | {'request_id'}
            or any(type(target[key]) is not str or not re.fullmatch('[0-9a-f]{64}', target[key]) for key in digests)):
        raise StateError('receipt_existing_review_scope_invalid')
    from .receipt_review_cases import request_id
    try:
        request_id(target['request_id'])
    except ValueError:
        raise StateError('receipt_existing_review_scope_invalid') from None
    return target


def requested(env):
    flag = env.get(FLAG, 'false')
    if flag not in {'', 'false', 'true'}:
        raise StateError('receipt_existing_review_scope_invalid')
    if flag != 'true':
        return False
    from .receipt_source_operation import execution_request
    execution_request(env)
    target = target_configuration(env)
    if (env.get('MANUAL_MODE') != 'apply' or not env.get('RECEIPT_CONFIRMATION_BINDING')
            or target is None and env.get('RECEIPT_REVIEW_ONLY_PARENT_SHA256')
            or target is not None and env.get('RECEIPT_PARENT_ATTEMPT')
            or any(env.get(k) for k in ('CARD_EXPENSE_REQUEST', 'CARD_EXPENSE_RECONCILIATION',
                'AMAZON_TARGET', 'BANK_FIXED_BACKFILL_PLAN', 'BANK_FIXED_BACKFILL_RECOVERY'))):
        raise StateError('receipt_existing_review_scope_invalid')
    try:
        owner = json.loads(env.get('GOOGLE_RECEIPT_OWNER_TOKEN_JSON', 'null'))
    except (ValueError, TypeError):
        raise StateError('receipt_existing_review_scope_invalid') from None
    forbidden = {'review_only_plan', 'review_manual_posting', 'review_pdf_posting',
        'review_column_cutover', 'review_column_restore', 'review_validation_reconciliation',
        'review_draft_reconciliation', 'review_source_binding_installation',
        'review_shared_source_intake_reconciliation', 'review_normal_cutover'}
    if type(owner) is not dict or forbidden.intersection(owner) or owner.get('review_shared_source_migration'):
        raise StateError('receipt_existing_review_scope_invalid')
    if target is not None:
        from .receipt_inbox_confirmation import KEY as INBOX
        from .receipt_intake_application import KEY as KIND
        allowed = {PDF_TARGET, 'review_shared_sources', INBOX, KIND}
        if any(key.startswith('review_') and key not in allowed for key in owner):
            raise StateError('receipt_existing_review_scope_invalid')
    return True


def prepare_scan(env, *, apply):
    if not requested(env):
        return None
    if not apply or not env.get('RECEIPT_SCAN_PLAN'):
        raise StateError('receipt_existing_review_scope_invalid')
    path = Path(env['RECEIPT_SCAN_PLAN'])
    plan = dict(sources=[], multipage_sources=[], hosted_receipts=True, existing_review_only=True)
    target = target_configuration(env)
    if target is not None:
        plan[PDF_TARGET] = target
    path.write_text(json.dumps(plan), encoding='utf-8')
    path.chmod(0o600)
    return dict(found=int(target is not None), written=0, medical_pending=0, medical_detected=0, blocked=0, review_rows=0)


def run(settings, env, scan, *, apply):
    target = target_configuration(env)
    plan_fields = {'sources', 'multipage_sources', 'hosted_receipts', MARKER}
    if target is not None:
        plan_fields.add(PDF_TARGET)
    if (not requested(env) or not apply or type(scan) is not dict
            or set(scan) != plan_fields or scan.get(PDF_TARGET) != target
            or scan['sources'] != [] or scan['multipage_sources'] != []
            or scan['hosted_receipts'] is not True or scan[MARKER] is not True):
        raise StateError('receipt_existing_review_scan_invalid')
    if target is not None and (not env.get('RECEIPT_REVIEW_ONLY_PARENT_SHA256') or env.get('GEMINI_API_KEY')):
        raise StateError('receipt_existing_review_scope_invalid')
    from .pdf_analysis_reconciliation import configuration as completed_analysis_configuration
    packet=completed_analysis_configuration(env)
    if packet is not None:
        # Same existing hosted parent and empty-scan entry. This branch only
        # archives proven completed analysis failures in the PDF registry.
        # It never constructs the ordinary financial writer or AI client.
        from .receipt_confirmation_production import open_context
        from .receipt_hosted import production_authority
        from .pdf_analysis_reconciliation import execute as reconcile_analysis
        _,native,_,metadata=open_context(env,False)
        result=reconcile_analysis(env,settings,native,metadata,production_authority(settings,env),packet)
        return dict(found=0,written=0,needs_review=0,review=0,failure=0,financial_write_count=0,
                    pdf_outcomes_reconciled=result['reconciled'])
    from .google_clients import read_only_sheets_service
    from .sheets import SheetsDB
    from .receipt_hosted_writer import ReadOnlyFinancialDB
    from .receipt_pipeline import ReceiptPipeline
    from .receipt_hosted import open_pipeline
    db = ReadOnlyFinancialDB(SheetsDB(settings.spreadsheet_id, service=read_only_sheets_service()))
    runtime = open_pipeline(settings, ReceiptPipeline(db, None), [], env)
    state = runtime.owner.read()
    if (runtime.native_apply is not False or runtime.legacy_migration is not False
            or state['financial_write_enabled'] is not False or 'review_only_plan' in state):
        raise StateError('receipt_existing_review_scope_invalid')
    runtime.writer.authority.check()
    if target is not None:
        return validate_target(runtime, state, target)
    processed = runtime.process_pending(stage_sources=False)
    runtime.writer.authority.check()
    return dict(found=0, written=0, needs_review=runtime.last_staged_count,
                review=processed, failure=0, financial_write_count=0)


def validate_target(runtime, state, target):
    from .page_receipt_model import digest
    from .receipt_purpose_owner import SCHEMA, register
    from .receipt_hosted_writer import ReviewOnlyReceiptAuthority

    store = runtime.owner.store
    if (type(runtime.writer.authority) is not ReviewOnlyReceiptAuthority
            or sha256(store.payload).hexdigest() != target['native_before_sha256']
            or store.transport.read() != store.payload):
        raise StateError('receipt_existing_review_target_changed')
    rid = target['request_id']
    request = state['requests'].get(rid, {})
    if (request.get('schema') != SCHEMA or request.get('state') != 'draft' or request.get('phase') != 'intake'
            or request.get('kind') != 'pdf_accounting' or request.get('entry_digest') != target['entry_digest']):
        raise StateError('receipt_existing_review_target_changed')
    frozen = runtime.review.read(rid)
    entry, row = frozen['entry'], frozen['row']
    if (digest(entry) != target['entry_digest'] or entry.get('kind') != 'pdf_accounting'
            or entry.get('purpose') != 'ACCOUNTING_POST' or entry.get('native_ref') != request.get('native_ref')
            or entry.get('hold_reason')
            or len(row) != 10 or row[6] != target['snapshot_digest'] or row[7:9] != ['受付済み', '']
            or store.transport.read() != store.payload):
        raise StateError('receipt_existing_review_target_changed')
    runtime.purpose_services.observe(entry)
    runtime.writer.authority.check()
    result = register(runtime, rid, state, frozen, rearm_on_validation_failure=False)
    runtime.writer.authority.check()
    if (result.get('request_id') != rid or result.get('snapshot_digest') != target['snapshot_digest']
            or result.get('financial_write_count') != 0 or result.get('posting_authority') is not False):
        raise StateError('receipt_existing_review_target_changed')
    return dict(found=1, written=0, needs_review=int(result['state'] != '検証済み・未記帳' or bool(result['issues'])),
                review=1, failure=0, financial_write_count=0)
