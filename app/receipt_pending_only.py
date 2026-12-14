"""Explicit existing-review processing without inbox scan, AI or source actions.

Reuses the normal hosted parent, ScriptLock, purpose validators and durable
request fences. The ordinary financial writer is never enabled by this mode.
"""
import json
from pathlib import Path

from .drive_run_state import StateError

FLAG = 'RECEIPT_EXISTING_REVIEW_ONLY'
MARKER = 'existing_review_only'


def requested(env):
    flag = env.get(FLAG, 'false')
    if flag not in {'', 'false', 'true'}:
        raise StateError('receipt_existing_review_scope_invalid')
    if flag != 'true':
        return False
    from .receipt_source_operation import execution_request
    execution_request(env)
    if (env.get('MANUAL_MODE') != 'apply' or not env.get('RECEIPT_CONFIRMATION_BINDING')
            or env.get('RECEIPT_REVIEW_ONLY_PARENT_SHA256')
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
    return True


def prepare_scan(env, *, apply):
    if not requested(env):
        return None
    if not apply or not env.get('RECEIPT_SCAN_PLAN'):
        raise StateError('receipt_existing_review_scope_invalid')
    path = Path(env['RECEIPT_SCAN_PLAN'])
    path.write_text(json.dumps(dict(sources=[], multipage_sources=[], hosted_receipts=True,
                                    existing_review_only=True)), encoding='utf-8')
    path.chmod(0o600)
    return dict(found=0, written=0, medical_pending=0, medical_detected=0, blocked=0, review_rows=0)


def run(settings, env, scan, *, apply):
    if (not requested(env) or not apply or type(scan) is not dict
            or set(scan) != {'sources', 'multipage_sources', 'hosted_receipts', MARKER}
            or scan['sources'] != [] or scan['multipage_sources'] != []
            or scan['hosted_receipts'] is not True or scan[MARKER] is not True):
        raise StateError('receipt_existing_review_scan_invalid')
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
    processed = runtime.process_pending(stage_sources=False)
    runtime.writer.authority.check()
    return dict(found=0, written=0, needs_review=runtime.last_staged_count,
                review=processed, failure=0, financial_write_count=0)
