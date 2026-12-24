"""Receipt/PayPay source adapters with count-only output for the parent runner."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from .cli import make_receipt_pipeline
from .receipt_timing import session, select_from, event
from .drive_paypay import DrivePayPayPipeline
from .drive_receipts import is_supported_receipt_mime, normalize_folder_id, process_inbox
from .google_clients import download_drive_file, read_only_drive_service, read_only_sheets_service
from .receipt_privacy_gate import evaluate_receipt_privacy
from .settings import Settings
from .sheets import SheetsDB


def source_error_code(error):
    """Emit fixed diagnostic codes, never API responses or document values."""
    from .gemini_errors import is_gemini_api_error
    from googleapiclient.errors import HttpError
    from .production_run import SAFE_SOURCE_ERRORS, safe_source_error
    from .monthly_projection import ProjectionError
    import ssl
    try:
        from requests import exceptions as request_errors
    except ModuleNotFoundError as missing:
        if missing.name!='requests':raise
        request_timeouts=();request_connections=();request_tls=()
    else:
        request_timeouts=(request_errors.Timeout,);request_connections=(request_errors.ConnectionError,);request_tls=(request_errors.SSLError,)
    # Error reporting must not replace the original failure if a transport
    # dependency is absent. Runtime requirements still declare the direct use.
    try:
        import httpx
    except ModuleNotFoundError as missing:
        if missing.name!='httpx':raise
        timeout_types=(TimeoutError,*request_timeouts);connection_types=(ConnectionError,*request_connections)
    else:
        timeout_types=(TimeoutError,httpx.TimeoutException,*request_timeouts)
        connection_types=(ConnectionError,httpx.TransportError,*request_connections)
    if is_gemini_api_error(error):
        from .receipt_reimport_production import error_code
        return error_code(error)
    if isinstance(error, HttpError):
        if error.resp.status in (401,403):return 'google_api_auth_rejected'
        if error.resp.status==429:return 'google_api_quota_rejected'
        return 'google_api_request_failed'
    if isinstance(error, RuntimeError) and str(error) in {
            'receipt_preflight_source_changed','receipt_preflight_content_changed',
            'receipt_inbox_collection_incomplete','receipt_preflight_required',
            'receipt_response_invalid'}:
        return str(error)
    if isinstance(error, ProjectionError) and str(error) in SAFE_SOURCE_ERRORS:
        return str(error)
    if isinstance(error, (ssl.SSLError,*request_tls)):return 'source_tls_failed'
    if isinstance(error, timeout_types):return 'source_timeout'
    if isinstance(error, connection_types):return 'source_connection_failed'
    if isinstance(error, (KeyError, TypeError, AttributeError, NameError)):return 'source_internal_error'
    if isinstance(error, ValueError) and not isinstance(error, ProjectionError):return 'source_invalid_data'
    return safe_source_error(error)


@session('execution')
def receipts(settings, *, apply: bool) -> dict:
    from .receipt_execution_diagnostics import mark,failure as receipt_failure
    from .receipt_normal_plan_only import configuration as candidate_plans
    if candidate_plans(dict(os.environ))is not None:
        from .drive_run_state import StateError
        raise StateError('receipt_normal_plan_hosted_entry_required')
    mark('context')
    settings.validate(need_drive=True, need_sheet=True)
    owner=json.loads(os.environ.get('GOOGLE_RECEIPT_OWNER_TOKEN_JSON') or 'null')
    if type(owner) is dict and owner.get('review_draft_reconciliation') is not None:
        raise ValueError('receipt_draft_reconciliation_retired')
    from .receipt_pdf_posting import configuration as pdf_configuration
    pdf_scope=pdf_configuration(dict(os.environ))
    scan_file=os.environ.get('RECEIPT_SCAN_PLAN');selected_scan=json.loads(Path(scan_file).read_bytes()) if scan_file and Path(scan_file).exists() else {}
    from .receipt_pending_only import FLAG, MARKER, run as process_existing_review
    if os.environ.get(FLAG) not in (None, '', 'false') or MARKER in selected_scan:
        # Reject a missing/changed plan before constructing ordinary clients or
        # reaching any inbox, AI, archive or legacy receipt path.
        return process_existing_review(settings, dict(os.environ), selected_scan, apply=apply)
    if pdf_scope is not None or 'pdf_posting' in selected_scan:
        if (not apply or not os.environ.get('RECEIPT_CONFIRMATION_BINDING') or not os.environ.get('RECEIPT_HOSTED_REVIEW_BINDING')
                or pdf_scope is None or set(selected_scan)!={'sources','multipage_sources','hosted_receipts','pdf_posting'}
                or selected_scan['pdf_posting'] is not True or selected_scan['hosted_receipts'] is not True
                or selected_scan['sources']!=[] or selected_scan['multipage_sources']!=[]):
            raise ValueError('receipt_pdf_posting_scan_invalid') # Never fall through to inbox/AI.
    from .sheets import SheetsReadPacer
    db = SheetsDB(settings.spreadsheet_id, service=None if apply and not os.environ.get('RECEIPT_REVIEW_ONLY_PARENT_SHA256') else read_only_sheets_service(),
                  read_pacer=SheetsReadPacer() if apply else None, read_retry_base=20)
    counts = {"found": 0, "written": 0, "needs_review": 0, "unchanged": 0, "failure": 0}
    from .receipt_review_column_cutover import selected_configuration as column_config
    from .receipt_source_operation import selected_configuration as source_config
    from .receipt_normal_cutover import selected_configuration as normal_config
    scan_path=os.environ.get('RECEIPT_SCAN_PLAN')
    if scan_path and Path(scan_path).exists():
        markers=json.loads(Path(scan_path).read_bytes())
        normal_marker=markers.get('normal_operation')
        if normal_marker is not None:
            from .receipt_normal_scope import SCHEMA as normal_schema
            if normal_marker!=normal_schema or normal_config(dict(os.environ)) is None:
                raise ValueError('receipt_review_only_scan_invalid')
        marker=markers.get('source_operation')
        if marker is not None:
            from .receipt_source_operation import SCHEMA as source_schema
            if marker!=source_schema or source_config(dict(os.environ)) is None:
                raise ValueError('receipt_review_only_scan_invalid')  # Never fall back to inbox/AI.
    column_preview=not apply and column_config(dict(os.environ)) is not None
    source_preview=not apply and source_config(dict(os.environ)) is not None
    normal_preview=not apply and normal_config(dict(os.environ)) is not None
    if apply or column_preview or source_preview or normal_preview:
        stage = 'receipt_preflight'
        def progress(current, result=None):
            nonlocal stage
            stage = current
            if result is None:return
            counts["found"] += 1
            status = result.get("status")
            if status == "imported":
                counts["written"] += 1
            elif status in {"needs_review", "privacy_blocked"}:
                counts["needs_review"] += 1
            elif status == "skipped" and result.get("reason") in {
                    "already_imported", "durable_receipt_exists", "financial_write_off", "synthetic_complete"}:
                counts["unchanged"] += 1
            elif status == 'deferred':
                counts['deferred']=counts.get('deferred',0)+1
                if result.get('reason')=='receipt_work_budget':
                    counts['receipt_budget_deferred']=counts.get('receipt_budget_deferred',0)+1
                # Affected receipts, not the number of failed API requests.
                key = {429:'gemini_quota_deferred',503:'gemini_unavailable_deferred'}.get(
                    result.get('gemini_api_status'))
                if key:counts[key]=counts.get(key,0)+1
            else:
                counts["failure"] += 1
            if result.get("medical_shadow_status") == "handoff_failed":
                counts["failure"] += 1
        try:
            approved=None;multipage=[];hosted=False
            if os.environ.get('RECEIPT_CONFIRMATION_BINDING'):
                if not os.environ.get('RECEIPT_SCAN_PLAN'):raise RuntimeError('receipt_preflight_required')
                scan_plan=json.loads(Path(os.environ['RECEIPT_SCAN_PLAN']).read_bytes())
                if (column_preview or source_preview or normal_preview) and scan_plan.get('review_only') is not True:
                    raise ValueError('receipt_review_only_scan_invalid')
                approved=scan_plan['sources'];multipage=scan_plan.get('multipage_sources',[])
                if 'native_questions' in scan_plan and (not apply or scan_plan.get('hosted_receipts') is not True
                        or any(scan_plan.get(k) for k in ('review_only','pdf_posting','manual_posting','source_operation','normal_operation'))):
                    raise ValueError('receipt_scan_question_changed')
                from .receipt_pdf_posting import configuration as pdf_posting,run_from_environment as post_pdf
                if pdf_posting(dict(os.environ)) is not None or scan_plan.get('pdf_posting'):
                    if (pdf_posting(dict(os.environ)) is None or scan_plan.get('pdf_posting') is not True or not apply
                            or approved or multipage or scan_plan.get('hosted_receipts') is not True or scan_plan.get('review_only')
                            or scan_plan.get('manual_posting')):
                        raise ValueError('receipt_pdf_posting_scan_invalid')
                    return post_pdf(settings,dict(os.environ),apply=True)
                from .receipt_manual_posting import configuration as manual_posting, run_from_environment as post_manual
                if manual_posting(dict(os.environ)) is not None or scan_plan.get('manual_posting'):
                    if (manual_posting(dict(os.environ)) is None or scan_plan.get('manual_posting') is not True
                            or approved or multipage or scan_plan.get('hosted_receipts') is not True or scan_plan.get('review_only')):
                        raise ValueError('receipt_manual_posting_scan_invalid')
                    return post_manual(settings, dict(os.environ), apply=True)
                if scan_plan.get('review_only') is True:
                    if approved or multipage or scan_plan.get('hosted_receipts') is not True:
                        raise ValueError('receipt_review_only_scan_invalid')
                    from .receipt_normal_cutover import run_from_environment as normal_cutover
                    if normal_config(dict(os.environ)) is not None:
                        from .receipt_normal_scope import SCHEMA as normal_schema
                        if set(scan_plan)!={'sources','multipage_sources','hosted_receipts','review_only','normal_operation'} or scan_plan['normal_operation']!=normal_schema:
                            raise ValueError('receipt_review_only_scan_invalid')
                        return normal_cutover(settings,dict(os.environ),apply=apply)
                    from .receipt_source_operation import selected_configuration as source_config,run_from_environment as source_operation,SCHEMA as source_schema
                    if source_config(dict(os.environ)) is not None:
                        if scan_plan.get('source_operation')!=source_schema:raise ValueError('receipt_review_only_scan_invalid')
                        return source_operation(settings,dict(os.environ),apply=apply)
                    from .receipt_review_column_cutover import selected_configuration as column_config,run_from_environment as cutover_columns
                    if column_config(dict(os.environ)) is not None:
                        return cutover_columns(settings,dict(os.environ),apply=apply)
                    from .receipt_validation_reconciliation import configuration as validation_record,run_from_environment as reconcile_validation
                    if validation_record(dict(os.environ)) is not None:
                        return reconcile_validation(settings,dict(os.environ))
                    from .receipt_hosted import open_pipeline,ensure_review_namespace
                    from .receipt_hosted_writer import ReadOnlyFinancialDB
                    from .receipt_pipeline import ReceiptPipeline
                    readonly=ReadOnlyFinancialDB(SheetsDB(settings.spreadsheet_id,service=read_only_sheets_service()))
                    ensure_review_namespace(settings,dict(os.environ))
                    runtime=open_pipeline(settings,ReceiptPipeline(readonly,None),[],dict(os.environ))
                    if 'review_only_plan' not in runtime.owner.read():
                        raise ValueError('receipt_review_only_plan_missing')
                    counts.update(review=runtime.process_pending(),needs_review=runtime.last_staged_count)
                    return counts  # No AI client/factory, inbox scan, original action or projection.
            if column_preview or source_preview or normal_preview:raise ValueError('receipt_review_only_scan_invalid')
            if os.environ.get('RECEIPT_HOSTED_REVIEW_BINDING') and approved is None:
                raise ValueError('receipt_preflight_required')
            pipeline = make_receipt_pipeline(settings, db, None)
            pipeline.verify_materialization = True
            if approved is not None and (scan_plan.get('hosted_receipts') is True or os.environ.get('RECEIPT_HOSTED_REVIEW_BINDING')):
                hosted=True
                from .receipt_hosted import open_pipeline
                # Normal apply composition still needs the separately approved
                # Root financial flag and the current pending parent authority.
                # Review-only/operator branches above retain prepare-only.
                pipeline = open_pipeline(settings, pipeline, approved, dict(os.environ),native_apply=True)
                if os.environ.get('RECEIPT_INTAKE_LIMIT')=='all':
                    from .receipt_work_window import WorkWindow
                    pipeline.work_window=WorkWindow(dict(os.environ),db=db)
                    pipeline.defer_pdf_projection=True
                if 'review_only_plan' in pipeline.owner.read():
                    raise ValueError('receipt_review_only_scan_required')
                if 'native_questions' in scan_plan:
                    from .receipt_scan_questions import stage as stage_questions
                    from .sheets import SheetsReadPacer
                    counts['needs_review']+=stage_questions(pipeline,scan_plan['native_questions'],
                        normalize_folder_id(settings.receipt_drive_folder_id),case_pacer=SheetsReadPacer(interval=61))
                pipeline.process_pending(progress=progress)
            if hosted and getattr(pipeline,'work_window',None) is not None:
                from .receipt_work_window import rotate,progress as intake_progress,advance
                # Finish saved Units across prepared PDFs before new AI/retry.
                if multipage:
                    stage='pdf_page_intake'
                    cached=pipeline.process_multipage(settings,multipage,dict(os.environ),work_kind='saved')
                    for name,value in cached.items():counts[name]=counts.get(name,0)+value
                # Reuse the same ordinary scanner/runner in source batches.
                # A completed/held source cannot take the next source's turn.
                work=rotate(approved+multipage,intake_progress(pipeline.owner.store.value)['pdf'],
                            key=lambda s:s['source_id'])
                for selected in work:
                    select_from('source',selected,'source_id')
                    if not pipeline.work_window.can_start('work'):
                        counts['deferred']=counts.get('deferred',0)+1
                        counts['receipt_budget_deferred']=counts.get('receipt_budget_deferred',0)+1
                        continue
                    if 'page_count' in selected:
                        stage='pdf_page_intake'
                        native=pipeline.process_multipage(settings,[selected],dict(os.environ),work_kind='remaining')
                        for name,value in native.items():counts[name]=counts.get(name,0)+value
                    else:
                        stage='receipt_processing'
                        process_inbox(settings.receipt_drive_folder_id,pipeline,
                            settings.processed_drive_folder_id,progress=progress,approved_sources=[selected])
                        advance(pipeline.owner.store,'pdf',selected['source_id'],pipeline.writer.authority.check)
                    # PDF admission owns its exact page/source continuation.
                    # A source with no admitted work must not overwrite it.
                multipage=[]
            else:
                process_inbox(
                    settings.receipt_drive_folder_id, pipeline,
                    settings.processed_drive_folder_id, progress=progress,
                    **({'approved_sources':approved} if approved is not None else {}),
                )
            if multipage and hosted:
                stage='pdf_page_intake'
                pdf_counts=pipeline.process_multipage(settings,multipage,dict(os.environ))
                for key,value in pdf_counts.items():counts[key]=counts.get(key,0)+value
            elif multipage:
                from .pdf_intake_production import Context,process
                stage='pdf_page_intake'
                pdf_counts=process(Context(dict(os.environ),settings,db,writable=True),settings,multipage,apply=True)
                for key,value in pdf_counts.items():counts[key]=counts.get(key,0)+value
            if counts['written']:
                stage = 'receipt_projection'
                from .expense_view import ExpenseViewPipeline
                ExpenseViewPipeline(db).refresh()
            if hosted and getattr(pipeline,'work_window',None) is not None:
                for name,value in pipeline.flush_pdf_projections().items():counts[name]=counts.get(name,0)+value
                from .receipt_scan_questions import stage_queued
                from .sheets import SheetsReadPacer
                questions=stage_queued(pipeline,normalize_folder_id(settings.receipt_drive_folder_id),
                    pipeline.work_window,case_pacer=SheetsReadPacer(interval=61))
                counts['needs_review']+=questions['staged']
                counts['receipt_budget_deferred']=counts.get('receipt_budget_deferred',0)+questions['deferred']
        except Exception as error:
            from .production_run import SourceFailure,failure_diagnostic
            raise SourceFailure(source_error_code(error), stage, counts,
                                receipt_diagnostics=receipt_failure(error),
                                **failure_diagnostic(error)) from None
        return counts
    # Read-only preview inspects identities and the existing local privacy gate.
    # AI extraction/write counts cannot be promised before the approved AI run.
    service = read_only_drive_service()
    folder = normalize_folder_id(settings.receipt_drive_folder_id)
    response = service.files().list(
        q=f"'{folder}' in parents and trashed=false", pageSize=100,
        fields="nextPageToken,files(id,mimeType,version,sha256Checksum,size)", orderBy="createdTime",
        supportsAllDrives=True, includeItemsFromAllDrives=True,
    ).execute()
    if response.get("nextPageToken"):
        raise RuntimeError("receipt_inbox_collection_incomplete")
    identities = db.import_ids()
    counts["new_eligible"] = 0
    from .drive_receipts import receipt_batch,receipt_intake_exclusions,receipt_intake_check_bytes
    files=response.get("files", [])
    existing={f['id'] for f in files if f"receipt:{f['id']}" in identities}
    suppressed=receipt_intake_exclusions(os.environ.get('RECEIPT_INTAKE_EXCLUDED_SOURCE_IDS'),files=files)
    existing.update(f['id'] for f in files if f['id'] in suppressed)
    counts['unchanged']=len(existing)
    for file in receipt_batch(files,os.environ.get('RECEIPT_INTAKE_LIMIT','1'),excluded=existing):
        if not is_supported_receipt_mime(file["mimeType"]):
            continue
        counts["found"] += 1
        if f"receipt:{file['id']}" in identities:
            counts["unchanged"] += 1
            continue
        raw=download_drive_file(file['id'],service=service)
        from hashlib import sha256
        receipt_intake_check_bytes(os.environ.get('RECEIPT_INTAKE_EXCLUDED_SOURCE_IDS'),dict(source_id=file['id'],
            version=file.get('version'),mime_type=file['mimeType'],sha256=sha256(raw).hexdigest()),raw)
        if file['mimeType']=='application/pdf':
            from .pdf_intake_production import page_count
            if page_count(raw)>1:
                from .receipt_pdf_units import observe_pdf
                pages=observe_pdf(raw,file['id']).pages
                counts['new_eligible']+=sum(p.classification=='normal' and p.observation_complete and not p.clearly_sensitive for p in pages)
                counts['needs_review']+=sum(p.classification!='normal' or not p.observation_complete or p.clearly_sensitive for p in pages)
                counts['multipage_sources']=counts.get('multipage_sources',0)+1
                continue
        gate = evaluate_receipt_privacy(raw,file['mimeType'])
        if gate.classification == "normal" and gate.gemini_allowed:
            counts["new_eligible"] += 1
        else:
            counts["needs_review"] += 1
    return counts


def paypay(settings, *, apply: bool) -> dict:
    settings.validate(need_paypay_drive=True, need_sheet=True)
    if apply:
        if not settings.paypay_processed_drive_folder_id:
            raise RuntimeError("PAYPAY_PROCESSED_DRIVE_FOLDER_ID is required")
        result = DrivePayPayPipeline(settings.paypay_drive_folder_id, SheetsDB(settings.spreadsheet_id),
                                     settings.paypay_processed_drive_folder_id).apply()
        return {key: result[key] for key in ("imported_files", "skipped_files", "failed_files")}
    service = read_only_drive_service()
    result = DrivePayPayPipeline(
        settings.paypay_drive_folder_id, service=service,
        downloader=lambda file_id: download_drive_file(file_id, service=service),
    ).preview()
    return {"found": result["target_csvs"], "new_eligible": result["processable_csvs"],
            "needs_review": sum(not file["processable"] and file["skip_reason"] not in {"CSV以外", "処理済み"}
                                for file in result["files"]), "written": 0}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("source", choices=("receipts", "paypay"))
    parser.add_argument("mode", choices=("preview", "apply"))
    args = parser.parse_args()
    if args.source=='receipts':
        from .receipt_execution_diagnostics import mark
        mark('context')
    result = {"failure": 1}
    try:
        result = {"receipts": receipts, "paypay": paypay}[args.source](Settings(), apply=args.mode == "apply")
    except Exception as error:
        from .production_run import SourceFailure
        if isinstance(error, SourceFailure):result = error.report()
        else:
            result['error'] = source_error_code(error)
            from .receipt_execution_diagnostics import failure as receipt_failure
            if args.source=='receipts':result['receipt_diagnostic']=receipt_failure(error)
    print(json.dumps(result, sort_keys=True))
    if result.get("failure") or result.get("failed_files"):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
