"""Bounded receipt child failures. Never publish stderr, credentials or inputs."""
import json
import re
from pathlib import Path
from decimal import Decimal, ROUND_CEILING
from email.utils import parsedate_to_datetime

PHASES = frozenset({'context', 'parent', 'owner', 'catalog', 'native', 'pdf_owner',
                    'state_install', 'intake', 'registration', 'readback'})
CLASSES = frozenset({'StateError', 'RuntimeError', 'ValueError', 'TypeError', 'KeyError',
    'AttributeError', 'ImportError', 'ModuleNotFoundError', 'RefreshError', 'HttpError',
    'TimeoutError', 'ConnectionError', 'ReadTimeout', 'ConnectTimeout', 'SSLError', 'OSError', 'OtherError'})
FILES = frozenset({'production_source.py', 'receipt_confirmation_production.py', 'receipt_work_window.py',
    'receipt_hosted.py', 'receipt_hosted_review.py', 'receipt_purpose_owner.py',
    'receipt_hosted_writer.py', 'receipt_legacy_posting.py', 'pdf_intake_production.py',
    'pdf_intake_registry.py', 'google_clients.py', 'sheets.py', 'drive_run_state.py', 'receipt_parent_recovery.py',
    'receipt_draft_reconciliation.py','receipt_validation_reconciliation.py','receipt_manual_posting.py',
    'receipt_review_column_cutover.py','receipt_review_column_migration.py','receipt_review_column_reconciliation.py',
    'receipt_review_capacity_backup.py','receipt_review_capacity_cutover.py','receipt_review_capacity_migration.py','receipt_review_capacity_restore.py',
    'receipt_source_operation.py','receipt_native_migration.py','receipt_shared_sources.py','receipt_pdf_items.py','receipt_intake_review.py',
    'receipt_posted_completion.py','receipt_pdf_analysis_recovery.py','receipt_scan_pdf_reviews.py','receipt_registered_pdf.py','receipt_pdf_posting.py','pdf_intake_runner.py','receipt_native_source_observer.py',
    'receipt_pdf_intake_recovery.py','receipt_pdf_intake_proof.py','receipt_capacity_derived_steps.py',
    'receipt_capacity_derived_values.py','receipt_generated_validation.py','receipt_capacity_completion.py',
    'receipt_stopped_capacity_parent.py','receipt_capacity_blank_grid_proof.py','receipt_pdf_draft_refresh.py',
    'receipt_pdf_draft_refresh_readback.py','receipt_pdf_draft_refresh_operator.py','receipt_pdf_draft_refresh_hosted.py'})
PREFIX = 'KAKEIBO_RECEIPT_PHASE:'
RPC_ERRORS=frozenset({'transport_timeout','transport_error','remote_timeout','remote_cancelled','remote_busy','remote_exception','http_rejected','invalid_response'})
RPC_FUNCTIONS = frozenset({
    'receiptHostedBackend', 'receiptHostedBootstrap', 'receiptReviewRegistrationStatus',
    'receiptHostedReconcileValidation', 'receiptHostedPostValidated', 'receiptHostedColumnCutover',
    'receiptHostedInstallSourceBindings', 'receiptHostedNormalScope',
    'receiptHostedNormalScopeStatus', 'receiptReviewCapacityFinancialStatus',
})
RPC_CAPACITY_ACTIONS = frozenset({'capacity_plan_derived_step', 'capacity_apply_derived_step',
    'capacity_plan_formula_repair', 'capacity_apply_formula_repair'})
QUOTA_REASONS = frozenset({'RATE_LIMIT_EXCEEDED', 'USER_RATE_LIMIT_EXCEEDED', 'QUOTA_EXCEEDED',
                            'RESOURCE_EXHAUSTED', 'CONCURRENT_LIMIT_EXCEEDED', 'QUOTA_FAILURE'})
BATCH_STATUSES=frozenset({'UNKNOWN','INVALID_ARGUMENT','UNAUTHENTICATED','PERMISSION_DENIED','NOT_FOUND','ALREADY_EXISTS',
    'RESOURCE_EXHAUSTED','FAILED_PRECONDITION','ABORTED','OUT_OF_RANGE','UNIMPLEMENTED','INTERNAL','UNAVAILABLE','DATA_LOSS','DEADLINE_EXCEEDED'})
BATCH_KINDS=frozenset({'unknown','repeatCell','updateCells','createDeveloperMetadata','deleteDeveloperMetadata',
    'updateProtectedRange','updateSheetProperties','updateDimensionProperties','updateBorders','addDimensionGroup',
    'updateDimensionGroup','deleteDimensionGroup','insertDimension','deleteDimension','appendDimension','setDataValidation'})
_current_phase = 'context'


def rpc_429_detail(response):
    """Only fixed reason codes and bounded delays. Never retain response text."""
    result = {}
    retry_after = response.headers.get('Retry-After')
    if isinstance(retry_after, str) and re.fullmatch(r'[0-9]{1,5}', retry_after) and int(retry_after) <= 86400:
        result['rpc_retry_after_seconds'] = int(retry_after)
    elif isinstance(retry_after, str) and len(retry_after) == 29 and retry_after.endswith(' GMT'):
        server_date = response.headers.get('Date')
        if isinstance(server_date, str) and len(server_date) == 29 and server_date.endswith(' GMT'):
            try:
                delay = int((parsedate_to_datetime(retry_after) - parsedate_to_datetime(server_date)).total_seconds())
            except (ValueError, TypeError, OverflowError):
                delay = -1
            if 0 <= delay <= 86400:
                result['rpc_retry_after_seconds'] = delay
    content = response.content
    if not isinstance(content, bytes) or not (0 < len(content) <= 16384):
        return result
    try:
        payload = json.loads(content)
    except (ValueError, RecursionError):
        return result
    error = payload.get('error') if type(payload) is dict else None
    if type(error) is not dict or error.get('code') != 429:
        return result
    if error.get('status') == 'RESOURCE_EXHAUSTED':
        result['rpc_quota_reason'] = 'RESOURCE_EXHAUSTED'
    details = error.get('details')
    reasons = set()
    delays = set()
    for detail in details[:16] if type(details) is list else []:
        if type(detail) is not dict:
            continue
        kind, reason = detail.get('@type'), detail.get('reason')
        if kind == 'type.googleapis.com/google.rpc.ErrorInfo' and isinstance(reason, str) and reason in QUOTA_REASONS:
            reasons.add(reason)
        if kind == 'type.googleapis.com/google.rpc.QuotaFailure':
            result.setdefault('rpc_quota_reason', 'QUOTA_FAILURE')
        delay = detail.get('retryDelay')
        if kind == 'type.googleapis.com/google.rpc.RetryInfo' and isinstance(delay, str) and re.fullmatch(r'[0-9]{1,5}(?:\.[0-9]{1,9})?s', delay):
            seconds = int(Decimal(delay[:-1]).to_integral_value(rounding=ROUND_CEILING))
            if seconds <= 86400:
                delays.add(seconds)
    if len(reasons) == 1:
        result['rpc_quota_reason'] = reasons.pop()
    if len(delays) == 1:
        result.setdefault('rpc_retry_after_seconds', delays.pop())
    return result


def sheet_batch(value):
    if type(value) is not dict or set(value)!={'http','request','kind','status'}:return {}
    if (type(value['http']) is not int or value['http']!=0 and not 300<=value['http']<=599
        or type(value['request']) is not int or not -1<=value['request']<=99999
        or type(value['kind']) is not str or value['kind'] not in BATCH_KINDS
        or type(value['status']) is not str or value['status'] not in BATCH_STATUSES
        or (value['request']==-1)!=(value['kind']=='unknown')):return {}
    return dict(value)


def remote_sheet_batch(details):
    if type(details) is not list:return {}
    for detail in details:
        message=detail.get('errorMessage') if type(detail) is dict else None
        if type(message) is not str:continue
        match=re.fullmatch(r'(?:Error: )?review_write_unknown\|http=(0|[3-5][0-9]{2})\|request=(-1|[0-9]{1,5})\|kind=([A-Za-z]+)\|status=([A-Z_]+)',message)
        if match:
            return sheet_batch(dict(http=int(match[1]),request=int(match[2]),kind=match[3],status=match[4]))
    return {}


def sheet_read(value):
    if (type(value) is dict and set(value)=={'http','status'} and type(value['http']) is int
            and (value['http']==0 or 300<=value['http']<=599) and type(value['status']) is str and value['status'] in BATCH_STATUSES):
        return dict(value)
    return {}


def remote_sheet_read(details):
    if type(details) is not list:return {}
    for detail in details:
        message=detail.get('errorMessage') if type(detail) is dict else None
        if type(message) is not str:continue
        match=re.fullmatch(r'(?:Error: )?review_read_unknown\|http=(0|[3-5][0-9]{2})\|status=([A-Z_]+)',message)
        if match:return sheet_read(dict(http=int(match[1]),status=match[2]))
    return {}


def safe(value):
    if type(value) is not dict:return {}
    out={}
    if type(value.get('phase')) is str and value['phase'] in PHASES:out['phase']=value['phase']
    if type(value.get('exception_class')) is str and value['exception_class'] in CLASSES:out['exception_class']=value['exception_class']
    if type(value.get('rpc_error')) is str and value['rpc_error'] in RPC_ERRORS:out['rpc_error']=value['rpc_error']
    operation = value.get('rpc_operation')
    if type(operation) is str and (operation in RPC_FUNCTIONS or operation in RPC_CAPACITY_ACTIONS):
        out['rpc_operation'] = operation
    status = value.get('rpc_http_status')
    if type(status) is int and 100 <= status <= 599:
        out['rpc_http_status'] = status
    if status == 429 and out.get('rpc_error') == 'http_rejected':
        reason = value.get('rpc_quota_reason')
        if isinstance(reason, str) and reason in QUOTA_REASONS:
            out['rpc_quota_reason'] = reason
        retry_after = value.get('rpc_retry_after_seconds')
        if type(retry_after) is int and 0 <= retry_after <= 86400:
            out['rpc_retry_after_seconds'] = retry_after
    elapsed = value.get('rpc_elapsed_ms')
    if type(elapsed) is int and 0 <= elapsed <= 86_400_000:
        out['rpc_elapsed_ms'] = elapsed
    batch=sheet_batch(value.get('sheets_batch'))
    if batch:out['sheets_batch']=batch
    read=sheet_read(value.get('sheets_read'))
    if read:out['sheets_read']=read
    site=value.get('site','')
    if isinstance(site,str):
        match=re.fullmatch(r'([a-z_]+\.py):([1-9][0-9]{0,4})',site)
        if match and match[1] in FILES:out['site']=site
    return out


def mark(phase):
    global _current_phase
    if phase not in PHASES:raise ValueError('receipt_diagnostic_phase_invalid')
    _current_phase=phase
    import sys
    # Child stderr is captured in memory by the existing parent. Only the
    # allowlisted phase survives; no HTTP response, path or business value.
    print(PREFIX+phase,file=sys.stderr,flush=True)


def failure(error, phase=None):
    import traceback
    # Only explicit causes survive a writer's fail-closed wrapper. Publish the
    # existing allowlisted class/site, never exception messages or SDK payloads.
    seen=set()
    for _ in range(8):
        if id(error) in seen or error.__cause__ is None:break
        seen.add(id(error));error=error.__cause__
    frames=[f for f in traceback.extract_tb(error.__traceback__) if Path(f.filename).name in FILES]
    if len(frames)>1 and Path(frames[-1].filename).name in {'receipt_review_column_cutover.py','receipt_parent_recovery.py','receipt_review_capacity_cutover.py','receipt_stopped_capacity_parent.py','receipt_capacity_blank_grid_proof.py','receipt_pdf_draft_refresh.py'} and frames[-1].name=='require':
        frames.pop()  # Report the failing condition, not the shared helper line.
    return safe(dict(phase=phase or _current_phase,exception_class=type(error).__name__ if type(error).__name__ in CLASSES else 'OtherError',
        rpc_error=getattr(error,'receipt_rpc_error',None),
        rpc_operation=getattr(error,'receipt_rpc_operation',None),
        rpc_http_status=getattr(error,'receipt_rpc_http_status',None),
        rpc_quota_reason=getattr(error,'receipt_rpc_quota_reason',None),
        rpc_retry_after_seconds=getattr(error,'receipt_rpc_retry_after_seconds',None),
        rpc_elapsed_ms=getattr(error,'receipt_rpc_elapsed_ms',None),
        sheets_batch=getattr(error,'receipt_sheets_batch',None),
        sheets_read=getattr(error,'receipt_sheets_read',None),
        site=f'{Path(frames[-1].filename).name}:{frames[-1].lineno}' if frames else ''))


def child_failure(stdout, stderr, *, default_phase):
    """Failure diagnostics only. Never accept a noisy success or retry a child."""
    out=dict(phase=default_phase,exception_class='OtherError')
    for line in stderr.splitlines():
        if line.startswith(PREFIX) and line[len(PREFIX):] in PHASES:out['phase']=line[len(PREFIX):]
    for line in reversed(stdout.splitlines()):
        try:value=json.loads(line)
        except (TypeError,ValueError):continue
        if type(value) is dict and type(value.get('failure')) is int and value['failure']==1:
            diagnostic=safe(value.get('receipt_diagnostic'))
            if diagnostic:return diagnostic
    # An import/crash before JSON must still identify a class and an app site.
    # Never forward the exception message or any non-app traceback location.
    for line in stderr.splitlines():
        match=re.match(r'^([A-Za-z]+Error):',line)
        if match and match[1] in CLASSES:out['exception_class']=match[1]
        match=re.fullmatch(r'\s*File "[^"]*[/\\]app[/\\]([a-z_]+\.py)", line ([1-9][0-9]{0,4}), in [A-Za-z0-9_<>]+',line)
        if match and match[1] in FILES:out['site']=match[1]+':'+match[2]
    return safe(out)


# Existing PDF analysis diagnostics cross the child boundary as fixed counts.
# Never copy a report, model response, original identity or SDK error message.
PDF_HOLD_STATUSES = frozenset({'privacy_blocked', 'authority_held', 'analysis_failed',
    'receipt_segmentation_review', 'medical_manual_pending', 'payroll_held',
    'human_general_authority_required'})
PDF_HOLD_KINDS = frozenset({'gemini_api', 'response_schema', 'adapter_contract', 'response_processing'})
PDF_HOLD_STAGES = frozenset({'api', 'response_schema'})
PDF_HOLD_HTTP = frozenset({400, 401, 403, 404, 408, 413, 422, 429, 500, 502, 503, 504})
PDF_HOLD_REASONS = frozenset({'schema_complexity', 'unsupported_feature', 'background',
    'tool_required', 'model', 'response_format', 'input_shape', 'media', 'resource_size',
    'authentication', 'parameter', 'required', 'invalid_request'})
PDF_HOLD_COUNTS = frozenset({'pdf_analysis_held', 'pdf_analysis_requests', 'pdf_outcomes_reconciled', 'pdf_budget_deferred', 'pdf_drive_read_deferred',
    'pdf_analysis_other_status', *('pdf_hold_'+s for s in PDF_HOLD_STATUSES),
    *('pdf_api_'+str(s) for s in PDF_HOLD_HTTP), *('pdf_failure_'+s for s in PDF_HOLD_KINDS),
    *('pdf_stage_'+s for s in PDF_HOLD_STAGES), *('pdf_reason_'+s for s in PDF_HOLD_REASONS)})


def pdf_hold_counts(report):
    out={'pdf_analysis_held': 1}
    status=report.get('status')
    out['pdf_hold_'+status if type(status)is str and status in PDF_HOLD_STATUSES else 'pdf_analysis_other_status']=1
    calls=report.get('gemini_calls')
    if type(calls)is int and 0<=calls<=6:out['pdf_analysis_requests']=calls
    diagnostic=report.get('analysis_diagnostic')
    if type(diagnostic)is not dict:return out
    for field,allowed,prefix in (('failure_kind',PDF_HOLD_KINDS,'pdf_failure_'),
                                ('failure_stage',PDF_HOLD_STAGES,'pdf_stage_')):
        value=diagnostic.get(field)
        if type(value)is str and value in allowed:out[prefix+value]=1
    code=diagnostic.get('http_status')
    if type(code)is int and code in PDF_HOLD_HTTP:out['pdf_api_'+str(code)]=1
    labels=diagnostic.get('api_reason_labels')
    if type(labels)is list:
        for label in labels:
            if type(label)is str and label in PDF_HOLD_REASONS:out['pdf_reason_'+label]=1
    return out
