"""Small execution boundary around existing source runners.

The production workflow/CLI assembly is intentionally separate. Nothing in this
module constructs credentials, calls Google, or introduces a second writer.
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from time import monotonic
from typing import Callable, Mapping
from uuid import uuid4

from .drive_run_state import DurableState, StateError


SAFE_SOURCE_ERRORS = frozenset({
    'receipt_existing_review_target_changed',
    'card_expense_approved_plan_changed','card_expense_plan_changed','card_expense_requires_review',
    'card_expense_category_invalid','card_expense_owner_changed','card_expense_native_pending','card_expense_profile_changed','card_expense_failed',
    'source_execution_failed', 'source_timeout', 'source_connection_failed',
    'source_tls_failed', 'source_invalid_data', 'source_internal_error',
    'receipt_response_invalid',
    'projection_drive_read_failed', 'projection_drive_write_unknown',
    'projection_state_changed', 'projection_readback_failed',
    'projection_bootstrap_required', 'projection_range_incomplete',
    'projection_catalog_invalid', 'projection_index_invalid', 'projection_month_invalid',
    'projection_journal_invalid', 'projection_file_invalid',
    'projection_folder_sharing_mismatch', 'projection_file_sharing_mismatch',
    'state_drive_read_failed_401', 'state_drive_read_failed_403', 'state_drive_read_failed_404',
    'state_drive_read_failed_429', 'state_drive_read_failed_500', 'state_drive_read_failed_502',
    'state_drive_read_failed_503', 'state_drive_read_failed_504', 'receipt_audit_state_changed',
    'confirmation_archive_readback_required', 'confirmation_archive_folders_invalid',
    'confirmation_readback_mismatch',
    'confirmation_source_changed', 'confirmation_store_permissions_changed',
    'confirmation_store_invalid',
    'confirmation_sheet_header_mismatch', 'confirmation_unknown_ui_identity',
    'confirmation_duplicate_ui_identity', 'confirmation_missing_ui_identity',
    'confirmation_new_row_occupied', 'confirmation_new_row_write_unknown',
    'confirmation_new_row_readback_mismatch', 'source_reconciliation_required',
    'source_command_failed', 'source_result_invalid', 'source_reported_failure',
    'source_command_timed_out', 'receipt_intake_summary_invalid',
    'ledger_invalid', 'ledger_changed_since_read', 'ledger_readback_failed',
    'state_drive_read_failed', 'state_drive_write_unknown', 'state_save_readback_mismatch',
    'receipt_preflight_source_changed', 'receipt_preflight_content_changed',
    'receipt_inbox_collection_incomplete', 'receipt_preflight_required',
    'gemini_auth_rejected', 'gemini_quota_rejected', 'gemini_api_or_model_rejected',
    'gemini_result_invalid', 'gemini_transport_unknown', 'gemini_request_failed_unknown',
    'google_api_auth_rejected', 'google_api_quota_rejected', 'google_api_request_failed',
    'bank_recurring_drive_folder_mismatch', 'protected_bank_recurring_authority_invalid',
    'bank_recurring_authority_expired_or_not_started', 'bank_recurring_target_mismatch',
    'bank_recurring_window_exceeds_authority', 'bank_recurring_file_bound_exceeded',
    'bank_recurring_preview_cursor_invalid',
    'bank_cli_failed', 'bank_pdf_parse_failed', 'bank_review_cross_pdf_identity_collision',
    'bank_review_pdf_parse_unresolved', 'bank_review_existing_import_mismatch',
    'bank_review_submit_surface_required',
    'processed_folder_is_inbox',
    'receipt_result_changed', 'receipt_result_write_unknown', 'receipt_result_readback_mismatch',
    'pdf_intake_drive_unavailable', 'pdf_intake_drive_deadline',
    'pdf_intake_private_acl_changed', 'pdf_intake_registry_changed_during_read',
    'pdf_intake_registry_invalid', 'pdf_intake_registry_unavailable',
    'pdf_intake_registry_write_outcome_unknown', 'pdf_intake_source_changed',
    'pdf_intake_config_invalid', 'pdf_intake_config_acl_changed',
    'pdf_intake_folder_binding_changed', 'pdf_intake_archive_backend_rejected',
    'pdf_intake_archive_outcome_unknown', 'pdf_intake_review_changed',
    'pdf_intake_review_sheet_changed', 'pdf_intake_review_extent_limit',
    'pdf_intake_review_projection_invalid', 'pdf_intake_review_fragmented',
})


def safe_source_error(error):
    return str(error) if isinstance(error, StateError) and str(error) in SAFE_SOURCE_ERRORS else 'source_execution_failed'


# These are data dependencies, not simply a list of workflows to concatenate.
# Card monetary handling follows Amazon supplements and receipt import; final posting waits for
# all import outcomes, including bank preview, before making global decisions.
DEPENDENCIES = {
    "amazon": (),
    "receipts": (),
    "aupay_card": ("amazon", "receipts"),
    "aupay_balance": (),
    "paypay": (),
    "bank": ("amazon", "receipts", "aupay_card", "aupay_balance", "paypay"),
    "review_apply": ("amazon", "receipts", "aupay_card", "aupay_balance", "paypay", "bank"),
    "reconcile": ("review_apply",),
    "auto_expense": ("reconcile",),
    "review_refresh": ("auto_expense",),
    "expenses_refresh": ("auto_expense",),
}
from .receipt_execution_diagnostics import PDF_HOLD_COUNTS

COUNT_KEYS = PDF_HOLD_COUNTS | frozenset({
    'archived', 'review_eligible', 'review_closable',
    "projection_months", "projection_rows", "projection_sheet_requests", "projection_sheet_cells",
    "projection_drive_reads", "projection_drive_writes",
    "daily_changed_blocks", "daily_write_requests",
    "corrections_submitted", "corrections_applied", "corrections_failed", "corrections_pending",
    "correction_form_ready", "correction_input_changed",
    "money_reviews_submitted", "money_reviews_applied", "money_reviews_failed", "money_reviews_pending",
    "coverage_submitted", "coverage_applied", "coverage_failed", "coverage_pending", "coverage_form_ready", "coverage_input_changed",
    "categories_submitted", "categories_applied", "categories_failed", "categories_pending", "category_form_ready", "category_input_changed",
    "money_review_form_ready", "money_review_input_changed",
    "money_eligible", "money_posted", "money_linked", "money_review", "money_duplicate", "money_supplement", "money_transfer",
    "money_canary_selected", "money_canary_verified", "money_canary_replay",
    "money_notice_review",
    "medical_local_written",
    "found", "fetched", "new", "written", "written_purchases", "new_eligible",
    "inbox_evaluated", "intake_candidates", "intake_excluded", "receipt_budget_deferred",
    "already_present", "duplicate", "needs_review", "review", "withheld", "deferred",
    "gemini_quota_deferred", "gemini_unavailable_deferred",
    "failure", "errors", "failed_files", "imported_files", "skipped_files",
    "files_seen", "files_new", "files_processed", "write_requests", "catch_up_pending",
    "files_withheld", "parse_failed", "outside_write_window", "collision", "unresolved_income",
    "unresolved_expense",
    "unresolved_nonposting",
    "income_scope_withheld",
    "existing_content_mismatch",
    "review_resolved_existing", "review_unresolved",
    "preview_cursor_epoch", "preview_windows",
    "expenses_created", "expenses_updated", "updated", "unchanged",
    "event_rows_written", "header_rows_written", "import_rows_written", "expense_rows_written",
    "eligible_purchases", "new_event_rows", "new_header_rows",
    "income_created", "deposit_imports_created", "planned_income_writes", "planned_deposit_imports",
    "income_existing", "planned_deposit_reviews", "deposit_reviews_saved", "income_review_pending", "bounded_rows",
    "medical_ai_requests", "medical_ai_reused", "medical_ai_candidates", "medical_ai_held",
    "review_pending", "normal_review_pending", "medical_review_pending", "intake_review_pending",
})


SOURCE_STAGES = frozenset({'receipt_preflight', 'receipt_processing',
                           'receipt_archive', 'receipt_projection', 'pdf_page_intake',
                           'confirmation_context', 'confirmation_source_read',
                           'pdf_registration', 'confirmation_apply', 'confirmation_ui'})
BANK_STAGES = frozenset({'bank_parent_setup', 'bank_parent_bindings', 'bank_parent_ledger',
    'bank_parent_sources', 'bank_parent_authority', 'bank_parent_readback', 'bank_review_refresh',
    'bank_cli_setup', 'bank_cli_settings', 'bank_cli_authority', 'bank_cli_clients',
    'bank_cli_state', 'bank_cli_execution', 'bank_sheets_read', 'bank_drive_read',
    'bank_pdf_parse', 'bank_classification'})
BANK_READ_COUNTS = frozenset({'sheets_reads', 'sheets_read_attempts', 'sheets_read_retries', 'http_429_seen'})
SOURCE_STAGES = SOURCE_STAGES | BANK_STAGES | {'card_expense_preflight','card_expense_apply'}
FAILURE_CLASSES=frozenset({'StateError','RuntimeError','HttpError','BankPdfError','SSLError','SSLEOFError',
    'TimeoutError','ValueError','KeyError','TypeError','AttributeError','OSError','OtherError'})
FAILURE_FILES=frozenset({'receipt_confirmation_production.py','pdf_intake_production.py',
    'pdf_intake_runner.py','pdf_intake_registry.py','pdf_intake_proof_client.py',
    'receipt_confirmation.py','receipt_reimport_production.py','google_clients.py',
    'sheets.py','drive_run_state.py','receipt_privacy_gate.py','aupay_card_expense_stage.py','auto_expense.py'})


def failure_diagnostic(error):
    """Code location and fixed class only; no message, locals or stack text."""
    import traceback
    kind=type(error).__name__
    frames=[f for f in traceback.extract_tb(error.__traceback__) if Path(f.filename).name in FAILURE_FILES]
    site=f'{Path(frames[-1].filename).name}:{frames[-1].lineno}' if frames else ''
    return {'failure_class':kind if kind in FAILURE_CLASSES else 'OtherError','failure_site':site}


def card_diagnostic_fields(value):
    """Revalidate the child's bounded diagnostic; never forward arbitrary JSON."""
    from .aupay_card_reconciliation_diagnostics import STAGES,ERROR_CODES
    if not isinstance(value,dict):return {}
    result={}
    stage=value.get('last_stage');code=value.get('error_code');status=value.get('http_status')
    if isinstance(stage,str) and stage in STAGES:result['last_stage']=stage
    if isinstance(code,str) and code in ERROR_CODES:result['error_code']=code
    if type(status) is int and 100<=status<=599:result['http_status']=status
    return result


def bank_diagnostic_fields(value):
    """Validate the bank child's untrusted, count-only diagnostic envelope."""
    if not isinstance(value, dict):
        return {}
    result = {}
    if isinstance(value.get('stage'), str) and value['stage'] in BANK_STAGES:
        result['stage'] = value['stage']
    if isinstance(value.get('failure_class'), str) and value['failure_class'] in FAILURE_CLASSES:
        result['failure_class'] = value['failure_class']
    if isinstance(value.get('failure_code'), str) and value['failure_code'] in SAFE_SOURCE_ERRORS:
        result['failure_code'] = value['failure_code']
    status = value.get('failure_http_status')
    if type(status) is int and status in {400,401,403,404,409,429,500,502,503,504}:
        result['failure_http_status'] = status
    for key in ('sheets_reads', 'sheets_read_attempts', 'sheets_read_retries', 'http_429_seen'):
        count = value.get(key)
        if type(count) is int and 0 <= count <= (1 if key == 'http_429_seen' else 1_000_000):
            result[key] = count
    return result


def bank_read_metrics(db):
    getter = getattr(db, 'sheet_read_metrics', None)
    metrics = getter() if callable(getter) else {}
    if not isinstance(metrics, dict): metrics = {}
    retries = metrics.get('retries', 0)
    return bank_diagnostic_fields(dict(sheets_reads=metrics.get('logical', 0),
        sheets_read_attempts=metrics.get('attempts', 0), sheets_read_retries=metrics.get('retries', 0),
        http_429_seen=int(type(retries) is int and retries > 0)))


def bank_failure_diagnostic(error, stage, db=None):
    """No exception text, Google response, child output or caller-supplied site."""
    from googleapiclient.errors import HttpError
    result = dict(bank_read_metrics(db), stage=stage, failure_class=type(error).__name__)
    code = safe_source_error(error)
    if isinstance(error, (ValueError, RuntimeError, StateError)) and str(error) in SAFE_SOURCE_ERRORS:
        code = str(error)
    if isinstance(error, HttpError):
        status = getattr(error.resp, 'status', None)
        result['failure_http_status'] = status
        result['http_429_seen'] |= int(status == 429)
        code = ('google_api_quota_rejected' if status == 429 else 'google_api_auth_rejected'
                if status in {401,403} else 'google_api_request_failed')
    elif isinstance(error, StateError) and code.startswith('state_drive_read_failed_'):
        result['failure_http_status'] = int(code.rsplit('_', 1)[1])
        result['http_429_seen'] |= int(result['failure_http_status'] == 429)
        result['stage'] = 'bank_drive_read'
    result['failure_code'] = code
    sites = {('sheets.py','_execute_sheet_read'): 'bank_sheets_read',
             ('bank_pdf_recurring.py','list_bounded_bank_pdfs'): 'bank_drive_read',
             ('bank_review_source.py','_files'): 'bank_drive_read',
             ('bank_meaning_source_guard.py','require_unchanged'): 'bank_drive_read',
             ('google_clients.py','download_drive_file'): 'bank_drive_read'}
    tb = error.__traceback__
    while tb:
        filename = Path(tb.tb_frame.f_code.co_filename)
        if filename.resolve().parent == Path(__file__).resolve().parent:
            site = sites.get((filename.name, tb.tb_frame.f_code.co_name))
            if filename.name == 'bank_pdf_pipeline.py': site = 'bank_pdf_parse'
            if filename.name in {'bank_meaning_resolver.py', 'bank_reconciliation.py', 'bank_income.py'}:
                site = 'bank_classification'
            if site: result['stage'] = site
        tb = tb.tb_next
    result.update(getattr(error, 'bank_diagnostics', {}))
    return bank_diagnostic_fields(result)


class SourceFailure(StateError):
    """Only fixed codes and completed-result counts may cross the child boundary.

    Counts are a lower bound after a failed/unknown write, never permission to
    replay or clear the durable pending marker.
    """
    def __init__(self, code, stage='', counts=None, *, failure_class='',failure_site='', bank_diagnostics=None,card_diagnostics=None,amazon_diagnostics=None,receipt_diagnostics=None):
        super().__init__(code if isinstance(code, str) and code in SAFE_SOURCE_ERRORS
                         else 'source_execution_failed')
        self.stage = stage if isinstance(stage, str) and stage in (SOURCE_STAGES | {'amazon_source'}) else ''
        from .source_diagnostics import safe_diagnostic
        self.amazon_diagnostics = safe_diagnostic(amazon_diagnostics)
        from .receipt_execution_diagnostics import safe as safe_receipt_diagnostic
        self.receipt_diagnostics = safe_receipt_diagnostic(receipt_diagnostics)
        self.failure_class=failure_class if failure_class in FAILURE_CLASSES else ''
        import re
        match=re.fullmatch(r'([a-z_]+\.py):([1-9][0-9]{0,3})',failure_site) if isinstance(failure_site,str) else None
        self.failure_site=failure_site if match and match[1] in FAILURE_FILES else ''
        self.bank_diagnostics = bank_diagnostic_fields(bank_diagnostics)
        self.card_diagnostics = card_diagnostic_fields(card_diagnostics)
        self.counts = {key: value for key, value in (counts or {}).items()
                       if key in COUNT_KEYS and type(value) is int and value >= 0}

    def report(self):
        return {**self.counts, 'failure': 1, 'error': str(self),
                **({'stage': self.stage} if self.stage else {}),
                **({'failure_class':self.failure_class} if self.failure_class else {}),
                **({'failure_site':self.failure_site} if self.failure_site else {}),
                **self.bank_diagnostics,
                **({'receipt_diagnostic':self.receipt_diagnostics} if self.receipt_diagnostics else {}),
                **({'diagnostic':self.card_diagnostics} if self.card_diagnostics else {})}


def require_success(result: Mapping) -> None:
    if not isinstance(result, Mapping) or not result:
        raise StateError("source_result_invalid")
    for name in ("failure", "errors", "failed_files"):
        if name in result and (type(result[name]) is not int or result[name] != 0):
            raise StateError("source_reported_failure")
    if "status" in result and result["status"] not in {
        "complete", "noop", "dry_run_ready", "dry_run_noop", "success",
        "imported", "skipped", "needs_review", "privacy_blocked", "unchanged",
    }:
        raise StateError("source_reported_failure")


def run_durable_source(store: DurableState, directory: Path,
                       run: Callable[[Path], Mapping], *, apply: bool) -> Mapping:
    """Preview uses a disposable local copy; apply persists intent then success.

    A failed/unknown source leaves the old remote checkpoint pending. The parent
    must fail the run and skip dependent accounting; recovery is never automatic.
    """
    store.restore(directory)
    if apply:
        store.begin(uuid4().hex)
    result = run(directory)
    require_success(result)
    if apply:
        store.commit(directory)
    return result


def execute_serial(runners: Mapping[str, Callable[[], Mapping]], *, history: Mapping | None = None,
                   preview: bool = False, amazon_canary: bool = False, receipts_only: bool = False,
                   canary_source: str = "amazon", selected_sources: frozenset[str] | None = None,
                   require_omitted_ready: bool = False, allow_amazon_partial: bool = False,
                   stop_on_failure: bool = False) -> dict:
    """Run fixed existing stages serially and expose only count/status metadata.

    Independent sources continue after a failure. Each dependent stage is skipped
    unless all its prerequisites succeeded. A post-processing failure remains a
    failure even if another independent display refresh succeeds.
    """
    if amazon_canary and receipts_only:
        raise StateError('conflicting_source_scopes')
    if selected_sources is not None and (not selected_sources or not selected_sources <= DEPENDENCIES.keys()
                                         or amazon_canary or receipts_only):
        raise StateError('invalid_source_scope')
    if require_omitted_ready and selected_sources is None:
        raise StateError('invalid_source_scope')
    if allow_amazon_partial and selected_sources != frozenset({"amazon"}):
        raise StateError('invalid_source_scope')
    if canary_source not in {"amazon","aupay_card"} or (canary_source!="amazon" and not amazon_canary):raise StateError("money_canary_source_invalid")
    outcomes = {}
    for source, dependencies in DEPENDENCIES.items():
        if selected_sources is not None and source not in selected_sources:
            continue
        if receipts_only and source != 'receipts':
            continue
        if amazon_canary and source != canary_source:
            continue
        started = monotonic()
        previous = (history or {}).get(source, {})
        outcome = {"status": "skipped", "error": "dependency_failed", "counts": {},
                   "last_success": previous.get("last_success"), "duration_seconds": 0.0}
        if not (stop_on_failure and any(x['status'] != 'success' for x in outcomes.values())) and (amazon_canary or all(
                outcomes[name]["status"] == "success" if name in outcomes
                else not require_omitted_ready or (
                    (history or {}).get(name, {}).get("phase") == "ready"
                    and (name != "bank" or not (history or {}).get(name, {}).get("counts", {}).get("catch_up_pending"))
                )
                for name in dependencies)):
            try:
                if source not in runners:
                    raise StateError("source_runner_missing")
                result = runners[source]()
                require_success(result)
                count_keys = COUNT_KEYS | BANK_READ_COUNTS if source == 'bank' else COUNT_KEYS
                counts = {key: value for key, value in result.items()
                          if key in count_keys and type(value) is int and value >= 0}
                outcome.update(status="success", error="", counts=counts)
                if source=='auto_expense' and preview and 'plan_sha256' in result:
                    import re
                    profile=result.get('planning_profile')
                    require_success({'failure':0 if all(isinstance(result.get(k),str) and
                        re.fullmatch('[0-9a-f]{64}',result[k]) for k in ('plan_sha256','profile_sha256')) else 1})
                    outcome['card_expense_preview']={k:result[k] for k in
                        ('plan_sha256','profile_sha256','expense_rows','expense_yen')}
                    if isinstance(profile,dict) and set(profile)=={'effective_settings_sha256','category_master_sha256','category_rules_sha256'} and all(
                            isinstance(v,str) and re.fullmatch('[0-9a-f]{64}',v) for v in profile.values()):
                        outcome['card_expense_preview']['planning_profile']=profile
                if source == "bank":
                    from .bank_pdf_status import safe_file_statuses
                    outcome["file_statuses"] = safe_file_statuses(result.get("file_statuses", []))
                if source == "bank" and counts.get("catch_up_pending"):
                    outcome.update(status="partial", error="bank_catch_up_pending")
                if source == "amazon" and counts.get("catch_up_pending") and not preview:
                    outcome.update(status="partial", error="" if allow_amazon_partial else "amazon_catch_up_pending")
                if not preview:
                    outcome["last_success"] = datetime.now(timezone.utc).isoformat()
            except Exception as error:
                # Exception text may contain a document name, account ID or API
                # response. The safe parent summary deliberately never includes it.
                outcome.update(status="failed", error=safe_source_error(error))
                if isinstance(error, SourceFailure) and error.stage:
                    outcome.update(stage=error.stage, counts=error.report())
                    if error.failure_class:outcome['failure_class']=error.failure_class
                    if error.failure_site:outcome['failure_site']=error.failure_site
                    outcome['counts'] = {key: value for key, value in outcome['counts'].items()
                                         if key in (COUNT_KEYS | BANK_READ_COUNTS if source == 'bank' else COUNT_KEYS)}
                    outcome.update(error.bank_diagnostics)
                    if source=='auto_expense' and error.card_diagnostics:outcome['diagnostic']=error.card_diagnostics
                    if source=='amazon' and error.amazon_diagnostics:outcome['diagnostic']=error.amazon_diagnostics
                    if source=='receipts' and error.receipt_diagnostics:outcome['receipt_diagnostic']=error.receipt_diagnostics
        outcome["duration_seconds"] = round(monotonic() - started, 3)
        outcomes[source] = outcome
    return {"schema": 1, "success": all(item["status"] == "success" or (
                allow_amazon_partial and name == "amazon" and item["status"] == "partial" and not item["error"])
                for name, item in outcomes.items()),
            "sources": outcomes}
