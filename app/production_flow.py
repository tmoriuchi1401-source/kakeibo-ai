"""Actions-only parent assembly; reuse the existing source CLIs and policies."""
from __future__ import annotations

import argparse
import ast
import json
import os
import re
from pathlib import Path
import subprocess
import sys
import tempfile
from time import monotonic
from uuid import uuid4

from .drive_run_state import DriveStateTransport, DurableState, StateBinding, StateError
from .production_run import COUNT_KEYS, DEPENDENCIES, execute_serial, require_success, run_durable_source
from .production_ledger import ProductionLedger


REPO = Path(__file__).resolve().parents[1]
STATE_SOURCES = {"amazon": "amazon_gmail", "aupay_card": "au_pay_card_gmail", "bank": "bank_pdf_drive"}
STATE_ID_ENV = {"amazon": "AMAZON_STATE_FILE_ID", "aupay_card": "AUPAY_CARD_STATE_FILE_ID", "bank": "BANK_STATE_FILE_ID"}
COMMON_COMMANDS = {"review_apply": "review-apply", "reconcile": "reconcile", "auto_expense": "auto-expense",
                   "review_refresh": "review-refresh", "expenses_refresh": "expenses-refresh"}
COMMON_PREVIEWS = {"review_apply": "review-apply-preview", "reconcile": "reconcile-preview",
                  "auto_expense": "auto-expense-preview", "review_refresh": "review-preview",
                  "expenses_refresh": "expenses-preview"}

# The existing production ledger and source runners remain the single authority.
# A scheduled Drive run selects only its own source and its needed downstream steps.
DRIVE_SCHEDULE_SCOPES = {
    "core": frozenset(DEPENDENCIES) - {"receipts", "paypay", "bank", "aupay_card"},
    "drive_receipts": frozenset({"receipts"}),
    "drive_paypay": frozenset({"paypay"}),
    "drive_bank": frozenset({"bank"}),
}
MANUAL_SOURCE_SCOPES = {"amazon_catchup": frozenset({"amazon"}), "card_expenses": frozenset({"auto_expense"})}
SCHEDULE_SCOPES = {
    "23 20 * * *": ("core", "KAKEIBO_CORE_SCHEDULE_ENABLED"),
    "31 22 * * *": ("drive_receipts", "KAKEIBO_RECEIPT_SCHEDULE_ENABLED"),
    "47 21 * * *": ("drive_bank", "KAKEIBO_BANK_SCHEDULE_ENABLED"),
    "11 23 * * *": ("drive_paypay", "KAKEIBO_PAYPAY_SCHEDULE_ENABLED"),
}


def verify_schedule(env: dict, *, scope: str, mode: str) -> None:
    if env.get("GITHUB_EVENT_NAME") != "schedule":
        return
    event = json.loads(Path(env["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8"))
    expected = SCHEDULE_SCOPES.get(event.get("schedule"))
    if (expected is None or scope != expected[0] or mode != "apply"
            or env.get(expected[1]) != "true"
            or env.get("GITHUB_RUN_ATTEMPT") != "1"
            or env.get("WORKFLOW_SHA") != env.get("GITHUB_SHA")
            or env.get("WORKFLOW_REF") != "tmoriuchi1401-source/kakeibo-ai/.github/workflows/kakeibo-production.yml@refs/heads/main"):
        raise StateError("production_schedule_disabled_or_mismatched")


def verify_source_readiness(env: dict, history: dict) -> None:
    if any(item["phase"] != "ready" or item["attempt"] or item["error"] for item in history.values()):
        raise StateError("source_reconciliation_required")
    from .google_clients import read_only_drive_service
    # Inspect omitted native dependencies without running their writers.
    for source, origin in STATE_SOURCES.items():
        binding = StateBinding(origin, env.get("SPREADSHEET_ID", ""),
            env.get("KAKEIBO_STATE_FOLDER_ID", ""), env.get(STATE_ID_ENV[source], ""))
        native = DurableState(DriveStateTransport(read_only_drive_service(), binding), binding)
        if native.inspect()["phase"] != "ready":
            raise StateError("source_reconciliation_required")


def verify_execution_boundary(env: dict, head: str) -> None:
    if (env.get("GITHUB_ACTIONS") != "true" or env.get("GITHUB_REF") != "refs/heads/main"
            or env.get("GITHUB_REPOSITORY") != "tmoriuchi1401-source/kakeibo-ai"
            or env.get("KAKEIBO_PRODUCTION_ENABLED") != "true"
            or env.get("KAKEIBO_VALIDATED_MAIN_SHA") != head
            or env.get("GITHUB_SHA") != head):
        raise StateError("production_main_boundary_required")


def command(source: str, *, apply: bool, canary_target: str = "", money_canary: bool = False,
            amazon_catchup: bool = False) -> list[str]:
    if amazon_catchup and (source != "amazon" or canary_target or money_canary):
        raise StateError("amazon_catchup_scope_other_source_forbidden")
    if canary_target and (source not in {"amazon","aupay_card"} or not apply or
                          not re.fullmatch(r"AM-[0-9a-f]{32}", canary_target)):
        raise StateError("amazon_canary_target_invalid")
    if money_canary and source not in {"amazon","aupay_card"}:raise StateError("money_canary_source_invalid")
    if money_canary and apply and not canary_target:raise StateError("money_canary_target_required")
    if source in {"receipts", "paypay"}:
        return [sys.executable, "-m", "app.production_source", source, "apply" if apply else "preview"]
    if source == "receipt_reimport":
        return [sys.executable, "-m", "app.receipt_reimport_production", "apply" if apply else "preview"]
    if source == "receipt_confirmation":
        return [sys.executable, "-m", "app.receipt_confirmation_production", "apply" if apply else "preview"]
    cli = [sys.executable, "-m", "app.cli"]
    if source == "amazon":
        args = cli + ["amazon-gmail-recurring", "--apply" if apply else "--dry-run"]
        if amazon_catchup:args.append("--catch-up")
        if canary_target:
            args += ["--apply-limit", "1", "--approved-target", canary_target]
        return args
    if source == "aupay_card":
        return cli + ["card-gmail-recurring"] + ([] if apply else ["--dry-run"]) + (
            ["--money-canary"]+(["--money-target",canary_target] if canary_target else []) if money_canary or canary_target else [])
    if source == "bank":
        return cli + ["bank-pdf-recurring", "--apply" if apply else "--dry-run"]
    if source == "aupay_balance":
        return cli + ["aupay-gmail"] + ([] if apply else ["--dry-run"])
    return cli + [(COMMON_COMMANDS if apply else COMMON_PREVIEWS)[source]]


def invoke(source: str, *, apply: bool, env: dict, canary_target: str = "", money_canary: bool = False,
           amazon_catchup: bool = False) -> dict:
    from .receipt_review_column_cutover import selected_configuration as column_configuration
    column_preview=source=='receipts' and not apply and column_configuration(env) is not None
    from .receipt_source_operation import selected_configuration as source_configuration
    source_preview=source=='receipts' and not apply and source_configuration(env) is not None
    from .receipt_normal_cutover import selected_configuration as normal_configuration
    normal_preview=source=='receipts' and not apply and normal_configuration(env) is not None
    if source == 'receipts':
        from .receipt_pending_only import requested as existing_requested, target_configuration
        if target_configuration(env) is not None:
            if (not apply or not existing_requested(env) or not env.get('RECEIPT_REVIEW_ONLY_PARENT_SHA256')
                    or env.get('GEMINI_API_KEY')):
                raise StateError('receipt_existing_review_scope_invalid')
        from .receipt_manual_posting import configuration as manual_posting, preview_from_environment, scoped_environment
        from .receipt_pdf_posting import configuration as pdf_posting, preview_from_environment as preview_pdf
        if pdf_posting(env) is not None:
            env=scoped_environment(env)
            if not apply:return preview_pdf(env)
        if manual_posting(env) is not None:
            env = scoped_environment(env)
            if not apply:return preview_from_environment(env)
    if source=='receipts' and apply and env.get('GITHUB_ACTIONS')=='true' and not env.get('RECEIPT_CONFIRMATION_BINDING'):
        raise StateError('receipt_confirmation_binding_required')
    if source=='receipts' and (apply or column_preview or source_preview or normal_preview) and env.get('RECEIPT_CONFIRMATION_BINDING') and not env.get('RECEIPT_SCAN_PLAN'):
        with tempfile.TemporaryDirectory(prefix='receipt-intake-',dir=env.get('RUNNER_TEMP')) as directory:
            prepared=dict(env,RECEIPT_SCAN_PLAN=str(Path(directory)/'plan.json'))
            if env.get('RECEIPT_INTAKE_LIMIT') == 'all':
                from .receipt_work_window import START_ENV
                prepared[START_ENV] = str(monotonic())
            # The ordinary confirmation child deliberately has no owner token.
            # A fixed zero-write operator prepares its empty scan in the
            # existing authenticated parent, before that sanitizing boundary.
            from .receipt_validation_reconciliation import prepare_scan
            from .receipt_manual_posting import prepare_scan as prepare_manual_scan
            from .receipt_pdf_posting import prepare_scan as prepare_pdf_scan
            from .receipt_normal_cutover import prepare_scan as prepare_normal_scan
            from .receipt_pending_only import prepare_scan as prepare_existing_review
            scan=prepare_existing_review(prepared,apply=apply)
            if scan is None:scan=prepare_normal_scan(prepared)
            if scan is None:scan=prepare_pdf_scan(prepared)
            if scan is None:scan=prepare_manual_scan(prepared)
            if scan is None:scan=prepare_scan(prepared)
            if scan is None:scan=invoke('receipt_confirmation',apply=True,env=prepared)
            # Validate the intake contract before the ordinary receipt writer.
            if any(type(scan.get(key)) is not int or scan[key] < 0 for key in
                   ('found','medical_pending','blocked','medical_detected','written')):
                raise StateError('receipt_intake_summary_invalid')
            from .receipt_work_window import START_ENV, WorkWindow
            if (prepared.get('RECEIPT_INTAKE_LIMIT')=='all' and 'inbox_evaluated'in scan
                    and START_ENV in prepared and not WorkWindow(prepared).can_start('work')):
                # The inbox child has finished its durable work. A fresh worker
                # would reopen clients before its own admission check, although
                # no new work can start. Preserve completed intake and defer that
                # unopened stage; never interrupt a child already in flight.
                result=dict(written=0,failure=0,receipt_budget_deferred=1)
            else:result=invoke('receipts',apply=apply,env=prepared)
            result['found']=scan['found']
            result['needs_review']=result.get('needs_review',0)+scan['medical_pending']+scan['blocked']
            result['medical_detected']=scan['medical_detected']
            result['confirmed_written']=scan['written']
            result['archived']=scan.get('archived',0)
            for name in ('inbox_evaluated','intake_candidates','intake_excluded','receipt_budget_deferred'):
                if name in scan:result[name]=(result.get(name,0) if name=='receipt_budget_deferred' else 0)+scan[name]
            for name in ('medical_ai_requests','medical_ai_reused','medical_ai_candidates','medical_ai_held','medical_auto_written','medical_local_written',
                         'review_pending','normal_review_pending','medical_review_pending','intake_review_pending'):
                if name in scan:result[name]=scan[name]
            return result
    # Child stdout/stderr can contain legacy filenames, totals and API errors.
    # Keep both in memory, never tee/upload/cache them. Disable legacy job summary.
    child_env = dict(env)
    child_env.pop("GITHUB_STEP_SUMMARY", None)
    if source=='receipt_confirmation':
        # The scanner receives only the finite, validated source declaration;
        # OAuth credentials and AI keys still never cross this boundary.
        from .receipt_inbox_confirmation import configuration as inbox_configuration,SCAN_ENV
        child_env.pop(SCAN_ENV,None)
        inbox=inbox_configuration(env)
        if inbox is not None:child_env[SCAN_ENV]=json.dumps(inbox,ensure_ascii=False,separators=(',',':'))
    if source != 'receipts' or not (apply or column_preview or source_preview or normal_preview):
        child_env.pop('GOOGLE_RECEIPT_OWNER_TOKEN_JSON', None)
    if source in {"receipt_reimport", "receipt_confirmation"}:
        for name in ("GOOGLE_GMAIL_TOKEN_JSON", "AUPAY_CARD_AUDIT_KEY_JSON",
                     "AUPAY_CARD_RECURRING_AUTHORITY_JSON", "BANK_AUDIT_KEY_JSON",
                     "BANK_PDF_RECURRING_AUTHORITY_JSON"):
            child_env.pop(name,None)
    if source not in {"receipts", "receipt_reimport"} or not apply or (
            source == "receipt_reimport" and env.get("RECEIPT_REIMPORT_OPERATION") == "replay"):
        child_env.pop("GEMINI_API_KEY", None)
    try:
        timeout = 900
        if source in {'receipts','receipt_confirmation'}:
            from .receipt_work_window import START_ENV, WorkWindow, COMPLETION_SECONDS
            if START_ENV in child_env:
                window = WorkWindow(child_env)
                timeout = max(1, COMPLETION_SECONDS-(monotonic()-window.started))
        result = subprocess.run(command(source, apply=apply, canary_target=canary_target,money_canary=money_canary,
            **({"amazon_catchup":True} if amazon_catchup else {})), cwd=REPO, env=child_env,
                                capture_output=True, text=True, encoding="utf-8", timeout=timeout)
    except subprocess.TimeoutExpired as error:
        if source in {'receipts','receipt_confirmation'}:
            # TimeoutExpired.stderr can be bytes even with text=True. Keep
            # only the existing strict value-free numeric timing schema.
            from .receipt_timing import records as timing_records,line as timing_line
            try:
                partial=error.stderr.decode('utf-8',errors='replace') if isinstance(error.stderr,bytes) else error.stderr
                for diagnostic in timing_records(partial):print(timing_line(diagnostic),file=sys.stderr,flush=True)
            except Exception:pass
        if source == 'amazon':
            from .production_run import SourceFailure
            raise SourceFailure('source_command_timed_out','amazon_source',amazon_diagnostics=dict(
                stage='child_process',exception_class='TimeoutError',http_status=None,
                external_writes='unknown' if apply else 'not_started',
                retry_hint='reconcile_before_retry' if apply else 'read_retry_candidate')) from None
        raise StateError('source_command_timed_out') from None
    if source in {'receipts','receipt_confirmation'}:
        from .receipt_timing import records as timing_records,line as timing_line
        try:
            for diagnostic in timing_records(result.stderr):print(timing_line(diagnostic),file=sys.stderr,flush=True)
        except Exception:pass
    if source=='receipts':
        # Forward only validated value-free receipt API metadata. Captured
        # response bodies, prompts, errors and all other child output stay private.
        from .gemini_diagnostics import records as api_records,line as api_line
        try:
            for diagnostic in api_records(result.stderr):print(api_line(diagnostic),file=sys.stderr,flush=True)
        except Exception:pass  # Logging cannot change the completed child's outcome.
    if result.returncode != 0:
        if source == 'amazon':
            from .production_run import SourceFailure
            from .source_diagnostics import safe_diagnostic
            try:
                failure=json.loads(result.stdout)
                diagnostic=safe_diagnostic(failure.get('diagnostic')) if isinstance(failure,dict) else {}
            except (ValueError,TypeError):
                diagnostic={}
            if not diagnostic:
                diagnostic=dict(stage='child_process',exception_class='OtherError',http_status=None,
                    external_writes='unknown' if apply else 'not_started',retry_hint='reconcile_before_retry' if apply else 'not_classified')
            raise SourceFailure('source_command_failed','amazon_source',amazon_diagnostics=diagnostic)
        if source == "bank":
            from .production_run import SourceFailure, bank_diagnostic_fields, SAFE_SOURCE_ERRORS
            try:
                failure = json.loads(result.stdout)
            except (ValueError, TypeError):
                failure = {}
            if isinstance(failure, dict):
                diagnostic = bank_diagnostic_fields(failure)
                code = failure.get('error')
                if isinstance(code, str) and code in SAFE_SOURCE_ERRORS and diagnostic.get('stage'):
                    raise SourceFailure(code, diagnostic['stage'], failure,
                                        bank_diagnostics=diagnostic)
            # The legacy CLI can raise before it prints JSON. Only an exact,
            # allowlisted terminal error code may cross this private boundary.
            from .production_run import SAFE_SOURCE_ERRORS
            last_line = result.stderr.strip().splitlines()[-1] if result.stderr.strip() else ""
            match = re.fullmatch(r"(?:RuntimeError|ValueError|StateError): ([a-z][a-z0-9_]+)", last_line)
            if match and match.group(1) in SAFE_SOURCE_ERRORS:
                raise StateError(match.group(1))
        if source in {"receipt_confirmation", "receipts", "paypay", "auto_expense"}:
            from .production_run import SAFE_SOURCE_ERRORS, SourceFailure
            receipt_diagnostic=None
            if source in {'receipt_confirmation','receipts'}:
                from .receipt_execution_diagnostics import child_failure
                receipt_diagnostic=child_failure(result.stdout,result.stderr,default_phase='context')
            try:
                failure=json.loads(result.stdout)
                code=failure.get("error")
            except (ValueError,AttributeError):
                code=None
            if isinstance(code,str) and code in SAFE_SOURCE_ERRORS:
                stage=failure.get('stage','')
                if receipt_diagnostic and not stage:
                    stage='confirmation_context'if source=='receipt_confirmation'else'receipt_preflight'
                raise SourceFailure(code, stage, failure,
                                    failure_class=failure.get('failure_class',''),failure_site=failure.get('failure_site',''),
                                    card_diagnostics=failure.get('diagnostic') if source=='auto_expense' else None,
                                    receipt_diagnostics=receipt_diagnostic)
            if receipt_diagnostic:
                raise SourceFailure('source_command_failed','confirmation_context' if source=='receipt_confirmation' else 'receipt_preflight',receipt_diagnostics=receipt_diagnostic)
        if source == "receipt_reimport":
            try:
                code=json.loads(result.stdout).get("error")
            except Exception:
                code=None
            if code in {"gemini_secret_not_injected", "gemini_auth_rejected", "gemini_quota_rejected",
                        "gemini_api_or_model_rejected", "gemini_result_invalid", "gemini_transport_unknown",
                        "gemini_request_failed_unknown", "receipt_analysis_reconciliation_required",
                        "receipt_manifest_or_result_invalid", "receipt_source_version_changed",
                        "receipt_source_content_changed", "receipt_result_permissions_mismatch",
                        "receipt_result_write_unknown", "receipt_result_readback_mismatch"}:
                raise StateError(code)
        raise StateError("source_command_failed")
    try:
        try:
            value = json.loads(result.stdout)
        except json.JSONDecodeError:
            value = ast.literal_eval(result.stdout.strip())
    except Exception:
        raise StateError("source_result_invalid") from None
    require_success(value)
    return value


def _secret_file(directory: Path, name: str, payload: str) -> str:
    if not payload:
        raise StateError("source_configuration_missing")
    path = directory / name
    with path.open("x", encoding="utf-8") as stream:
        stream.write(payload)
    path.chmod(0o600)
    return str(path)


def preview_authority_summary(directory: Path, sources: dict, env: dict) -> dict:
    """Publish checks only; keep validated policy details in an external private file."""
    from dataclasses import asdict
    from datetime import datetime, timezone
    import hashlib
    from .bank_recurring_authority import ProtectedBankRecurringAuthorityProvider
    from .aupay_card_batch import ProtectedRecurringAuthorityProvider
    from .drive_receipts import normalize_folder_id
    from .drive_run_state import _external_directory

    public, private = {}, {}
    now = datetime.now(timezone.utc)
    for source, provider, origin in (
        ("bank", ProtectedBankRecurringAuthorityProvider, "bank_pdf_drive"),
        ("aupay_card", ProtectedRecurringAuthorityProvider, "au_pay_card_gmail"),
    ):
        if source not in sources:
            continue
        checks = {"policy_valid": False}
        public[source] = checks
        path = directory / source / "authority.json"
        try:
            policy = provider(path, repo_root=REPO).load()
            checks.update(source_matches=policy.source == origin,
                spreadsheet_matches=policy.expected_spreadsheet_id == env.get("SPREADSHEET_ID"),
                bounds_valid=True, period_active=policy.valid_from <= now < policy.expires_at)
            if source == "bank":
                checks["folder_matches"] = normalize_folder_id(policy.expected_drive_folder_id) == normalize_folder_id(env.get("BANK_PDF_DRIVE_FOLDER_ID", ""))
            checks["policy_valid"] = all(value for key, value in checks.items() if key != "policy_valid")
            private[source] = {"policy": asdict(policy), "checks": dict(checks),
                "policy_sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
        except Exception:
            # Never emit exception text, paths, raw JSON, aliases or credentials.
            private[source] = {"checks": dict(checks), "error": "authority_diagnostic_unavailable"}
    if private:
        private["observed_at"] = now.isoformat()
        private["income_write_enabled"] = env.get("BANK_INCOME_WRITE_ENABLED", "false") == "true"
        report_dir = _external_directory(Path(env.get("RUNNER_TEMP") or tempfile.gettempdir()))
        payload = json.dumps(private, ensure_ascii=True, default=lambda value: value.isoformat())
        _secret_file(report_dir, "kakeibo-authority-" + uuid4().hex + ".private.json", payload)
        if env.get("KAKEIBO_AUTHORITY_RECIPIENT"):
            from .authority_report_delivery import seal_report
            seal_report(payload.encode("utf-8"), env, report_dir)
    return public


def source_environment(source: str, directory: Path, env: dict) -> dict:
    result = dict(env)
    if source == "amazon":
        # Exact current daily policy from amazon-daily-import.yml; no widening.
        authority = {
            "policy_id": "amazon-daily-v1", "source": "amazon_gmail",
            "expected_spreadsheet_id": env.get("SPREADSHEET_ID", ""), "max_messages": 100,
            "max_purchases": 3, "overlap_seconds": 7200, "max_window_seconds": 259200,
            "initial_start": "2026-09-12T12:26:44+09:00",
            "valid_from": "2026-08-01T00:00:00+09:00", "expires_at": "2027-09-13T00:00:00+09:00",
        }
        result["AMAZON_RECURRING_AUTHORITY_FILE"] = _secret_file(directory, "authority.json", json.dumps(authority))
    elif source == "aupay_card":
        result["AUPAY_CARD_RECURRING_AUTHORITY_FILE"] = _secret_file(directory, "authority.json", env.get("AUPAY_CARD_RECURRING_AUTHORITY_JSON", ""))
        result["AUPAY_CARD_AUDIT_KEY_FILE"] = _secret_file(directory, "audit-key.json", env.get("AUPAY_CARD_AUDIT_KEY_JSON", ""))
    elif source == "bank":
        result["BANK_PDF_RECURRING_AUTHORITY_FILE"] = _secret_file(directory, "authority.json", env.get("BANK_PDF_RECURRING_AUTHORITY_JSON", ""))
        if env.get("BANK_AUDIT_KEY_JSON"):
            result["BANK_AUDIT_KEY_FILE"] = _secret_file(directory, "audit-key.json", env["BANK_AUDIT_KEY_JSON"])
    return result


def verify_receipt_parent_admission(env: dict) -> None:
    """Observe existing native fences before reserving the financial parent.

    Child checks still run after reservation. A maintenance STOP/OFF or an
    unresolved native operation is never a reason to begin a new parent attempt.
    This read-only check cannot release or reconcile an existing pending parent.
    """
    from .receipt_confirmation_production import open_context
    from .receipt_hosted import ReceiptOwner
    try:
        _, native, _, _ = open_context(env, False)
        state = ReceiptOwner(native, financial_apply=True).read()
    except StateError:
        print(json.dumps(dict(event='receipt_parent_admission_denied',reason='native_fence',parent_reserved=False)),flush=True)
        raise
    if not state['financial_write_enabled'] or state['stopped']:
        reason='native_STOP'if state['stopped']else'financial_OFF'
        print(json.dumps(dict(event='receipt_parent_admission_denied',reason=reason,parent_reserved=False)),flush=True)
        raise StateError('receipt_parent_admission_stopped')
    if native.transport.read() != native.payload:
        print(json.dumps(dict(event='receipt_parent_admission_denied',reason='native_changed',parent_reserved=False)),flush=True)
        raise StateError('receipt_parent_admission_changed')


def assemble(env: dict, directory: Path, *, apply: bool, bank_apply: bool,
             ledger: ProductionLedger | None = None, canary_target: str = "", canary_source: str = "amazon", money_canary: bool = False,
             amazon_catchup: bool = False) -> dict:
    if canary_source not in {"amazon","aupay_card"} or (canary_source!="amazon" and not money_canary):raise StateError("money_canary_source_invalid")
    if money_canary and apply and not canary_target:raise StateError("money_canary_target_required")
    if canary_target:
        command(canary_source, apply=apply, canary_target=canary_target,money_canary=money_canary)
        if bank_apply:
            raise StateError("canary_bank_apply_forbidden")
    def execute(source):
        effective_apply = apply and (source != "bank" or bank_apply)
        if source not in STATE_SOURCES:
            if source == 'receipts' and effective_apply and ledger is not None:
                # Bind the child to THIS private parent attempt, never adopt an
                # abandoned pending attempt discovered by a fresh child.
                prepared = dict(env, RECEIPT_PARENT_ATTEMPT=ledger.value['sources']['receipts']['attempt'])
                return invoke(source, apply=True, env=prepared)
            return invoke(source, apply=effective_apply, env=env)
        private = directory / source
        private.mkdir()
        prepared = source_environment(source, private, env)
        if source == "bank" and not effective_apply and ledger is not None:
            bank_history = ledger.value["sources"]["bank"]
            cursor = bank_history["counts"].get("preview_cursor_epoch")
            if bank_history["phase"] == "ready" and type(cursor) is int and cursor > 0:
                prepared["BANK_PREVIEW_CURSOR_EPOCH"] = str(cursor)
        binding = StateBinding(STATE_SOURCES[source], env.get("SPREADSHEET_ID", ""),
                               env.get("KAKEIBO_STATE_FOLDER_ID", ""), env.get(STATE_ID_ENV[source], ""))
        from .google_clients import drive_service, read_only_drive_service
        service = drive_service() if effective_apply else read_only_drive_service()
        store = DurableState(DriveStateTransport(service, binding), binding)
        local = private / "state"
        state_env = {"amazon": "AMAZON_STATE_DIR", "aupay_card": "AUPAY_CARD_STATE_DIR", "bank": "BANK_PDF_STATE_DIR"}[source]
        prepared[state_env] = str(local)
        extra = ({"canary_target": canary_target,"money_canary":True} if source==canary_source and (canary_target or money_canary) else {})
        if amazon_catchup and source == "amazon":extra["amazon_catchup"]=True
        return run_durable_source(store, local, lambda _path: invoke(source, apply=effective_apply, env=prepared, **extra), apply=effective_apply)
    def run(source):
        from .receipt_review_column_cutover import selected_configuration as column_configuration,selected_capacity_configuration
        column_preview=source=='receipts' and not apply and column_configuration(env) is not None
        from .receipt_source_operation import selected_configuration as source_configuration
        source_preview=source=='receipts' and not apply and source_configuration(env) is not None
        from .receipt_normal_cutover import selected_configuration as normal_configuration
        normal_preview=source=='receipts' and not apply and normal_configuration(env) is not None
        if not apply and not (column_preview or source_preview or normal_preview):
            return execute(source)
        if ledger is None:
            raise StateError("production_ledger_required")
        if source=='receipts':
            from .receipt_pending_only import requested as existing_requested, target_configuration
            target = target_configuration(env)
            if target is not None:
                if not apply or not existing_requested(env):
                    raise StateError('receipt_existing_review_scope_invalid')
                from hashlib import sha256
                from .receipt_confirmation_production import open_context
                from .receipt_hosted import ReceiptOwner
                from .receipt_hosted_writer import ReviewOnlyReceiptAuthority
                _, native, _, _ = open_context(env, False)
                state = ReceiptOwner(native).read()
                if ('review_only_plan' in state or sha256(native.payload).hexdigest() != target['native_before_sha256']
                        or native.transport.read() != native.payload):
                    raise StateError('receipt_existing_review_target_changed')
                prepared = dict(env, RECEIPT_REVIEW_ONLY_PARENT_SHA256=sha256(ledger.payload).hexdigest())
                prepared.pop('GEMINI_API_KEY', None)
                authority = ReviewOnlyReceiptAuthority(prepared, ledger)
                authority.check()
                result = invoke(source, apply=True, env=prepared)
                authority.check()
                return result
            from .receipt_purpose_owner import review_only_configuration
            if normal_configuration(env) is not None and review_only_configuration(env) is None:
                raise StateError('receipt_review_metadata_authority_required')
            from .receipt_manual_posting import configuration as manual_posting, preflight as manual_preflight, execution_request
            posting_plan = manual_posting(env)
            from .receipt_pdf_posting import configuration as pdf_posting, preflight as pdf_preflight, execution_request as pdf_execution
            pdf_plan=pdf_posting(env)
            if pdf_plan is not None:
                pdf_execution(env,pdf_plan,apply=True)
                from .receipt_confirmation_production import open_context
                _,native,_,_=open_context(env,False)
                pdf_preflight(native,pdf_plan) # GET-only before the financial parent.
            if posting_plan is not None:
                execution_request(env, posting_plan, apply=True)
                from .receipt_confirmation_production import open_context
                _, native, _, _ = open_context(env, False)
                manual_preflight(native, posting_plan)  # GET-only before the financial parent reservation.
            source_operation = source_configuration(env)
            if posting_plan is None and pdf_plan is None and (review_only_configuration(env) is not None
                    or source_operation is not None and source_operation['mode'] == 'restore'
                    or selected_capacity_configuration(env) is not None):
                from hashlib import sha256
                from .receipt_hosted_writer import ReviewOnlyReceiptAuthority
                prepared=dict(env,RECEIPT_REVIEW_ONLY_PARENT_SHA256=sha256(ledger.payload).hexdigest())
                for name in ('GEMINI_API_KEY','GOOGLE_GMAIL_TOKEN_JSON','BANK_PDF_RECURRING_AUTHORITY_JSON',
                             'AUPAY_CARD_RECURRING_AUTHORITY_JSON','BANK_AUDIT_KEY_JSON','AUPAY_CARD_AUDIT_KEY_JSON'):
                    prepared.pop(name,None)
                from .receipt_stopped_capacity_parent import configuration as stopped_capacity_parent,StoppedCapacityReceiptAuthority
                authority_type=StoppedCapacityReceiptAuthority if stopped_capacity_parent(prepared)is not None else ReviewOnlyReceiptAuthority
                authority=authority_type(prepared,ledger);authority.check()
                # This path can write only existing review metadata. Its own
                # durable intents/UNKNOWN remain fenced; the financial parent
                # is never begun, completed, failed or automatically released.
                result=invoke(source,apply=apply,env=prepared)
                authority.check()
                return result
        if not apply:return execute(source)
        # Validate selected card contracts inside the shared lock, before pending.
        # The existing child repeats the check after reservation, before finance.
        if source == 'auto_expense' and env.get('CARD_EXPENSE_REQUEST'):
            invoke(source, apply=False, env=env)
        # A projection stage has no accounting writer. Its own durable dirty
        # markers make replay safe even after an ambiguous display/save result.
        # Native accounting stages retain their existing pending-state gate.
        projection_replay=(source=="expenses_refresh" and env.get("KAKEIBO_PROJECTION_FOLDER_ID")
                           and ledger.value["sources"][source]["phase"]=="pending")
        if not projection_replay:
            # Typed manual/PDF posting already passed its purpose-specific
            # execution and native preflight above. Those bounded contracts
            # deliberately require ordinary financial intake to remain OFF.
            if (source == 'receipts' and env.get('GITHUB_ACTIONS') == 'true'
                    and posting_plan is None and pdf_plan is None):
                verify_receipt_parent_admission(env)
            ledger.begin(source, uuid4().hex)
        started = monotonic()
        try:
            result = execute(source)
            ledger.complete(source, result, monotonic() - started)
            return result
        except Exception:
            ledger.fail(source)
            raise
    return {source: lambda source=source: run(source) for source in DEPENDENCIES}


def validate_scope(args) -> None:
    if args.scope in {'all', 'receipts', 'drive_receipts'}:
        from .receipt_manual_posting import configuration as manual_posting
        if manual_posting(os.environ) is not None and args.scope != 'drive_receipts':
            raise StateError('receipt_manual_posting_scope_required')
        from .receipt_pdf_posting import configuration as pdf_posting
        if pdf_posting(os.environ) is not None and args.scope!='drive_receipts':
            raise StateError('receipt_pdf_posting_scope_required')
    request=os.environ.get("CARD_EXPENSE_REQUEST","")
    if (args.scope=="card_expenses") != bool(request):
        raise StateError("card_expense_request_scope_required")
    if args.scope=="card_expenses" and (args.bank_apply or args.amazon_target or getattr(args,"receipt_store","")
            or getattr(args,"receipt_manifest","") or getattr(args,"projection_bootstrap",False)
            or os.environ.get("GITHUB_EVENT_NAME")!="workflow_dispatch"):
        raise StateError("card_expense_manual_scope_required")
    canary_source=getattr(args,"canary_source","amazon")
    if canary_source not in {"amazon","aupay_card"} or (canary_source!="amazon" and args.scope!="amazon_canary"):
        raise StateError("money_canary_source_invalid")
    if args.scope == "amazon_catchup" and (args.bank_apply or args.amazon_target
            or getattr(args,"receipt_store","") or getattr(args,"receipt_manifest","")
            or getattr(args,"projection_bootstrap",False)):
        raise StateError("amazon_catchup_scope_other_source_forbidden")
    if args.scope in {"daily", "ledger_order", "categories"}:
        if (args.bank_apply or args.amazon_target or getattr(args,"receipt_store","")
                or getattr(args,"receipt_manifest","") or getattr(args,"projection_bootstrap",False)):
            raise StateError(args.scope + "_scope_other_source_forbidden")
    if args.scope in DRIVE_SCHEDULE_SCOPES and (
            (args.bank_apply and args.scope != "drive_bank")
            or getattr(args, "projection_bootstrap", False)):
        raise StateError(args.scope + "_scope_other_source_forbidden")
    if args.scope == "projection":
        if args.bank_apply or args.amazon_target or getattr(args,"receipt_store","") or getattr(args,"receipt_manifest",""):
            raise StateError("projection_scope_other_source_forbidden")
    if getattr(args,"projection_bootstrap",False) and (args.scope!="projection" or args.mode!="apply"):
        raise StateError("projection_bootstrap_requires_isolated_apply")
    if args.scope in {'receipt_confirmation', 'receipts'} and (args.bank_apply or args.amazon_target):
        raise StateError('receipt_scope_other_source_forbidden')
    if args.scope == "receipt_reimport":
        if args.bank_apply or args.amazon_target:
            raise StateError("receipt_scope_other_source_forbidden")
        if not getattr(args,"receipt_store","") or not re.fullmatch(r"[0-9a-f]{64}",getattr(args,"receipt_manifest","")):
            raise StateError("receipt_fixed_manifest_required")
    elif getattr(args,"receipt_store","") or getattr(args,"receipt_manifest",""):
        raise StateError("receipt_inputs_require_reimport_scope")
    if args.scope == "amazon_canary":
        if args.bank_apply:
            raise StateError("canary_bank_apply_forbidden")
        if args.mode == "apply":
            if not args.amazon_target:
                raise StateError("amazon_canary_target_required")
            command(canary_source, apply=True, canary_target=args.amazon_target,money_canary=True)
        elif args.amazon_target:
            raise StateError("preview_has_no_approved_write_target")
    elif args.amazon_target:
        raise StateError("amazon_target_requires_canary_scope")


def finish_ledger_updates(env, result, *, apply):
    """Order only after all successful writers have released their row hints."""
    require_success(result or {"errors": 0})
    if apply:
        from .ledger_order import run_ledger_order
        return {**result, **run_ledger_order(env, apply=True)}
    return result


def needs_ledger_order(scope: str, report: dict, *, bank_apply: bool, env: dict | None = None) -> bool:
    """Only accounting writes from an isolated Drive run need the final sort."""
    if scope in {"drive_paypay", "amazon_catchup", "card_expenses"}:
        return False  # Intake rows are handled by the next existing core run.
    if scope == "drive_bank":
        return bank_apply and report["sources"]["bank"]["counts"].get("written", 0) > 0
    if scope == "drive_receipts":
        if report["sources"]["receipts"]["counts"].get("written", 0) <= 0:
            return False
        from .receipt_pdf_posting import configuration as pdf_posting
        # A fixed PDF apply owns its new rows only. The writer still records
        # the pending append for the usual projection maintenance.
        return pdf_posting(env or {}) is None
    return True


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=("preview", "apply"), default="preview")
    parser.add_argument("--bank-apply", action="store_true")
    parser.add_argument("--scope", choices=("all", "amazon_canary", "receipt_reimport", "receipt_confirmation", "receipts", "projection", "daily", "ledger_order", "categories", *DRIVE_SCHEDULE_SCOPES, *MANUAL_SOURCE_SCOPES), default="all")
    parser.add_argument("--projection-bootstrap", action="store_true")
    parser.add_argument("--amazon-target", default="")
    parser.add_argument("--canary-source",choices=("amazon","aupay_card"),default="amazon")
    parser.add_argument("--receipt-store", default="")
    parser.add_argument("--receipt-manifest", default="")
    parser.add_argument("--receipt-operation", choices=("reanalyze","replay"), default="reanalyze")
    parser.add_argument("--receipt-limit", type=int, choices=(1,2,3), default=1)
    parser.add_argument('--review-existing-only', action='store_true')
    args = parser.parse_args()
    report = None
    bank_stage = 'bank_parent_setup'
    try:
        env = dict(os.environ)
        head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=REPO, text=True).strip()
        verify_execution_boundary(env, head)
        verify_schedule(env, scope=args.scope, mode=args.mode)
        if args.review_existing_only:
            if (args.scope != 'drive_receipts' or args.mode != 'apply' or args.bank_apply
                    or args.amazon_target or args.projection_bootstrap or args.receipt_store or args.receipt_manifest):
                raise StateError('receipt_existing_review_scope_invalid')
            from .receipt_pending_only import FLAG, requested
            env[FLAG] = 'true'
            requested(env)
        if args.scope == "amazon_catchup" and env.get("GITHUB_EVENT_NAME") != "workflow_dispatch":
            raise StateError("amazon_catchup_manual_required")
        from .private_state_bindings import decode_environment
        bank_stage = 'bank_parent_bindings'
        env, args.amazon_target = decode_environment(env, canary_target=args.amazon_target)
        if env.get("CARD_EXPENSE_RECONCILIATION"):
            if (args.scope != "card_expenses" or args.bank_apply or args.amazon_target
                    or args.receipt_store or args.receipt_manifest or args.projection_bootstrap
                    or env.get("CARD_EXPENSE_REQUEST")):
                raise StateError("auto_expense_reconciliation_scope_required")
            from .auto_expense_reconciliation import run_from_environment
            print(json.dumps(run_from_environment(env,apply=args.mode=="apply"),sort_keys=True))
            return
        validate_scope(args)
        if env.get("BANK_FIXED_BACKFILL_BATCH") and not env.get("BANK_FIXED_BACKFILL_PLAN"):
            raise StateError("fixed_bank_plan_required")
        if env.get("BANK_FIXED_BACKFILL_RECOVERY") and not env.get("BANK_FIXED_BACKFILL_PLAN"):
            raise StateError("fixed_bank_plan_required")
        if env.get("BANK_FIXED_BACKFILL_PLAN"):
            from .bank_fixed_backfill import run_from_environment
            result = run_from_environment(env, mode=args.mode, scope=args.scope, bank_apply=args.bank_apply)
            print(json.dumps({"success": True, "mode": args.mode, "scope": args.scope,
                              "fixed_bank_backfill": result}, sort_keys=True))
            return
        from .authority_report_delivery import validate_delivery
        validate_delivery(env, args.mode, args.scope)
        if args.scope == "categories":
            if env.get("GITHUB_EVENT_NAME") != "workflow_dispatch":
                raise StateError("categories_manual_scope_required")
            from .category_operations import run_category_operations
            result=run_category_operations(env,apply=args.mode=="apply")
            print(json.dumps({"success":True,"scope":args.scope,"counts":result},sort_keys=True))
            return
        if args.scope == "ledger_order":
            if env.get("GITHUB_EVENT_NAME") != "workflow_dispatch":
                raise StateError("ledger_order_manual_scope_required")
            from .ledger_order import run_ledger_order
            result = run_ledger_order(env, apply=args.mode == "apply")
            print(json.dumps({"success": True, "scope": args.scope, "counts": result}, sort_keys=True))
            return
        if args.scope=="amazon_canary":
            if env.get("GITHUB_EVENT_NAME")!="workflow_dispatch":raise StateError("money_canary_manual_required")
            from .amazon_money_runtime import money_enabled
            if not money_enabled(env):raise StateError("money_canary_migration_required")
        if args.scope == "daily":
            if env.get("GITHUB_EVENT_NAME") != "workflow_dispatch":raise StateError("daily_manual_scope_required")
            from .daily_runtime import run_daily_requests
            result=run_daily_requests(env,apply=args.mode=="apply")
            result=finish_ledger_updates(env,result,apply=args.mode=="apply")
            print(json.dumps({"success":True,"scope":args.scope,"counts":result},sort_keys=True))
            return
        if args.scope == "projection":
            if env.get("GITHUB_EVENT_NAME") != "workflow_dispatch":
                raise StateError("projection_manual_scope_required")
            from .projection_runtime import run_projection
            result=run_projection(env,apply=args.mode=="apply",bootstrap=args.projection_bootstrap)
            print(json.dumps({"success":True,"scope":args.scope,"counts":result},sort_keys=True))
            return
        if args.scope=='receipts' and env.get('GITHUB_EVENT_NAME')!='workflow_dispatch':
            raise StateError('receipt_manual_scope_required')
        if args.scope=='receipt_confirmation':
            if env.get('GITHUB_EVENT_NAME')!='workflow_dispatch':raise StateError('confirmation_manual_scope_required')
            from .receipt_parent_recovery import configuration,run_from_environment
            if configuration(env) is not None:
                print(json.dumps(run_from_environment(env,apply=args.mode=='apply'),sort_keys=True))
                return
            result=invoke('receipt_confirmation',apply=args.mode=='apply',env=env)
            result=finish_ledger_updates(env,result,apply=args.mode=="apply")
            print(json.dumps({'success':True,'scope':args.scope,'counts':result},sort_keys=True))
            return
        if args.scope == "receipt_reimport":
            if env.get("GITHUB_EVENT_NAME") != "workflow_dispatch":
                raise StateError("receipt_reimport_manual_only")
            # The new scope is isolated from all daily accounting stages and from
            # the four native/ledger state files; the shared Workflow lock holds.
            env.update(RECEIPT_REIMPORT_FILE=args.receipt_store,
                       RECEIPT_REIMPORT_MANIFEST=args.receipt_manifest,
                       RECEIPT_REIMPORT_OPERATION=args.receipt_operation,
                       RECEIPT_REIMPORT_LIMIT=str(args.receipt_limit))
            result=invoke("receipt_reimport",apply=args.mode=="apply",env=env)
            result=finish_ledger_updates(env,result,apply=args.mode=="apply")
            print(json.dumps({"success":True,"scope":args.scope,"counts":result},sort_keys=True))
            return
        if args.bank_apply and args.mode != "apply":
            raise StateError("bank_apply_requires_approved_apply")
        from .google_clients import drive_service, read_only_drive_service
        ledger_binding = StateBinding("production_run", env.get("SPREADSHEET_ID", ""),
                                       env.get("KAKEIBO_STATE_FOLDER_ID", ""), env.get("KAKEIBO_RUN_LEDGER_FILE_ID", ""))
        ledger_service = drive_service() if args.mode == "apply" else read_only_drive_service()
        bank_stage = 'bank_parent_ledger'
        ledger = ProductionLedger(DriveStateTransport(ledger_service, ledger_binding), ledger_binding)
        history = ledger.value["sources"]
        if args.scope in {"core", "drive_receipts", "drive_paypay", "card_expenses"}:
            from .receipt_stopped_capacity_parent import configuration as stopped_capacity_parent,verify_dependencies
            if args.scope=='drive_receipts'and stopped_capacity_parent(env)is not None:
                verify_dependencies(env,ledger)
            else:verify_source_readiness(env, history)
        if args.scope == "amazon_catchup" and any(item["phase"] != "ready" for item in history.values()):
            raise StateError("source_reconciliation_required")
        daily_counts={}
        category_counts={}
        if args.scope == "all":
            from .daily_runtime import run_daily_requests
            from .category_operations import run_category_operations
            category_counts=run_category_operations(env,apply=args.mode=="apply")
            # The fixed-ID inbox is replayable independently of the native
            # accounting stages. Their ledger/checkpoint gates are unchanged.
            daily_counts=run_daily_requests(env,apply=args.mode=="apply")
        with tempfile.TemporaryDirectory(prefix="kakeibo-production-") as directory:
            bank_stage = 'bank_parent_sources'
            runners = assemble(env, Path(directory), apply=args.mode == "apply", bank_apply=args.bank_apply,
                               ledger=ledger, canary_target=args.amazon_target,canary_source=args.canary_source,money_canary=args.scope=="amazon_canary",
                               **({"amazon_catchup":True} if args.scope=="amazon_catchup" else {}))
            report = execute_serial(runners, history=history, preview=args.mode == "preview",
                                    amazon_canary=args.scope == "amazon_canary", canary_source=args.canary_source,
                                    receipts_only=args.scope == "receipts",
                                    selected_sources=DRIVE_SCHEDULE_SCOPES.get(args.scope, MANUAL_SOURCE_SCOPES.get(args.scope)),
                                    require_omitted_ready=args.scope in {"core","card_expenses"},
                                    stop_on_failure=args.scope in {"core","card_expenses"},
                                    **({"allow_amazon_partial":True} if args.scope=="amazon_catchup" else {}))
            if args.mode == "preview":
                bank_stage = 'bank_parent_authority'
                report["authority"] = preview_authority_summary(Path(directory), report["sources"], env)
        if report["success"] and args.mode == "apply" and needs_ledger_order(
                args.scope, report, bank_apply=args.bank_apply, env=env):
            report["ledger_order"] = finish_ledger_updates(env, {}, apply=True)
        # Re-read after ambiguous responses instead of reporting stale in-memory
        # markers. This is inspection only, never a retry of a source/write.
        ledger_confirmed = True
        bank_stage = 'bank_parent_readback'
        try:
            ledger = ProductionLedger(ledger.transport, ledger_binding)
        except Exception as error:
            ledger_confirmed = False
            report["success"] = False
            report["error"] = "ledger_final_read_failed"
            if args.scope == 'drive_bank' and not env.get('BANK_FIXED_BACKFILL_PLAN'):
                from .production_run import bank_failure_diagnostic
                report.update(bank_failure_diagnostic(error, bank_stage))
        # Success means a completed source operation, including bank preview.
        # bank_mode and written counts distinguish preview/no-op/new writes.
        for source, outcome in report["sources"].items():
            outcome["last_success"] = ledger.value["sources"][source]["last_success"]
            outcome["confirmation_pending"] = (ledger.value["sources"][source]["phase"] == "pending") if ledger_confirmed else None
        from .bank_review_refresh import refresh_bank_review_after_sources
        bank_stage = 'bank_review_refresh'
        category_counts.update(refresh_bank_review_after_sources(
            env, scope=args.scope, source_success=report["success"],
            apply=args.mode == "apply"))
        report["mode"] = args.mode
        if category_counts:report["category_operations"]=category_counts
        if daily_counts:report["daily_requests"]={key:value for key,value in daily_counts.items()
            if key in COUNT_KEYS and type(value) is int and value>=0}
        report["scope"] = args.scope
        report["bank_mode"] = ("apply" if args.bank_apply else "preview") if "bank" in report["sources"] else "not_run"
    except Exception as exc:
        # Keep completed, already-sanitized source counts if a later bank stage fails.
        normal_bank = args.scope == 'drive_bank' and not os.environ.get('BANK_FIXED_BACKFILL_PLAN')
        report = {**(report if normal_bank and isinstance(report, dict) else {}),
                  "schema": 1, "success": False, "error": "production_preflight_failed"}
        if os.environ.get('CARD_EXPENSE_RECONCILIATION'):
            from .auto_expense_reconciliation import AutoExpenseReconciliationFailure
            if isinstance(exc, AutoExpenseReconciliationFailure):
                report.update(error='auto_expense_reconciliation_stopped', **exc.diagnostic)
        if normal_bank:
            from .production_run import bank_failure_diagnostic
            report.update(bank_failure_diagnostic(exc, bank_stage))
        if os.environ.get("BANK_FIXED_BACKFILL_PLAN"):
            from .bank_fixed_backfill import failure_diagnostic
            report.update(failure_diagnostic(exc))
        from .category_operations import CategoryOperationFailure
        if isinstance(exc,CategoryOperationFailure):
            report.update(error="category_operation_failed",**exc.details)
    rendered = json.dumps(report, ensure_ascii=True, sort_keys=True)
    print(rendered)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as stream:
            stream.write("## Kakeibo production\n\n```json\n" + rendered + "\n```\n")
    if not report["success"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
