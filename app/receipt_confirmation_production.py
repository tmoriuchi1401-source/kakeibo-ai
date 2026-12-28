"""Existing Actions receipt intake, with no AI credentials in this process."""
import json,os,sys
from .receipt_timing import session, timed, select_from, event
from copy import deepcopy
from hashlib import sha256
from pathlib import Path

from .drive_run_state import DriveStateTransport,StateError
from .receipt_reimport_production import ResultBinding,ReimportStore
from .receipt_confirmation import ReceiptConfirmation,TITLE,CHOICES,medical_categories
from .receipt_privacy_gate import evaluate_receipt_privacy
from .drive_receipts import normalize_folder_id,is_supported_receipt_mime


def configure_ui(db,validation_only=False):
    meta=db.svc.spreadsheets().get(spreadsheetId=db.sid,fields='sheets(properties)').execute(num_retries=0)
    sheet=next(s['properties'] for s in meta['sheets'] if s['properties']['title']==TITLE)
    sid=sheet['sheetId'];requests=[]
    def validation(col,choices):
        return {'setDataValidation':{'range':{'sheetId':sid,'startRowIndex':1,'startColumnIndex':col,'endColumnIndex':col+1},
            'rule':{'condition':{'type':'ONE_OF_LIST','values':[{'userEnteredValue':v} for v in choices]},'strict':True,'showCustomUi':True}}}
    choices=medical_categories(db.categories())
    if not choices:raise StateError('medical_category_master_missing')
    requests.extend([validation(12,CHOICES),validation(10,['｜'.join(c) for c in choices])])
    if validation_only:
        db.svc.spreadsheets().batchUpdate(spreadsheetId=db.sid,body={'requests':requests}).execute(num_retries=0)
        return
    requests += [{'updateSheetProperties':{'properties':{'sheetId':sid,'gridProperties':{'frozenRowCount':1,'frozenColumnCount':3}},'fields':'gridProperties.frozenRowCount,gridProperties.frozenColumnCount'}},
        {'repeatCell':{'range':{'sheetId':sid,'startRowIndex':0,'endRowIndex':1,'endColumnIndex':16},'cell':{'userEnteredFormat':{'backgroundColor':{'red':.94,'green':.95,'blue':.96},'textFormat':{'bold':True},'wrapStrategy':'WRAP'}},'fields':'userEnteredFormat'}},
        {'repeatCell':{'range':{'sheetId':sid,'startRowIndex':1,'endColumnIndex':16},'cell':{'userEnteredFormat':{'wrapStrategy':'WRAP','verticalAlignment':'TOP'}},'fields':'userEnteredFormat.wrapStrategy,userEnteredFormat.verticalAlignment'}},
        {'repeatCell':{'range':{'sheetId':sid,'startRowIndex':1,'startColumnIndex':7,'endColumnIndex':15},'cell':{'userEnteredFormat':{'backgroundColor':{'red':1,'green':.98,'blue':.88}}},'fields':'userEnteredFormat.backgroundColor'}},
        {'updateDimensionProperties':{'range':{'sheetId':sid,'dimension':'COLUMNS','startIndex':0,'endIndex':1},'properties':{'hiddenByUser':True},'fields':'hiddenByUser'}}]
    for a,b,width in [(1,3,110),(3,4,180),(4,7,300),(7,13,160),(13,16,240)]:
        requests.append({'updateDimensionProperties':{'range':{'sheetId':sid,'dimension':'COLUMNS','startIndex':a,'endIndex':b},'properties':{'pixelSize':width},'fields':'pixelSize'}})
    db.svc.spreadsheets().batchUpdate(spreadsheetId=db.sid,body={'requests':requests}).execute(num_retries=0)


@timed('source_verification')
def verify_receipt_source(source, original_folder, inbox_folder, processed_folder, read_metadata, read_bytes,*,identity_record=None,identity_pin=None):
    """Bind a review to unchanged bytes in an allowed receipt lifecycle location."""
    sid=source['source_id']
    def metadata():
        m=read_metadata(sid)
        if (m.get('id')!=sid or m.get('trashed') or m.get('mimeType')!=source['mime_type']
                or not isinstance(m.get('parents'),list) or len(m['parents'])!=1):
            raise StateError('confirmation_source_changed')
        return m
    before=metadata()
    parents=before['parents']
    in_original=parents==[original_folder]
    moved_to_processed=(original_folder==inbox_folder and bool(processed_folder)
                        and parents==[processed_folder] and processed_folder!=inbox_folder)
    if not (in_original or moved_to_processed):
        raise StateError('confirmation_source_changed')
    saved_hash=source.get('sha256')
    if not saved_hash:
        # The intake scanner has not downloaded this new source yet. Its
        # metadata must still match exactly; the caller then hashes the bytes.
        if not in_original or before.get('version')!=source.get('version'):
            raise StateError('confirmation_source_changed')
    else:
        if (not isinstance(saved_hash,str) or len(saved_hash)!=64
                or any(c not in '0123456789abcdef' for c in saved_hash)):
            raise StateError('confirmation_source_changed')
        if sha256(read_bytes(sid)).hexdigest()!=saved_hash:
            raise StateError('confirmation_source_changed')
    after=metadata()
    if after!=before:
        raise StateError('confirmation_source_changed')
    if identity_record is not None:
        from .receipt_source_identity import verify_reader,require
        require(identity_record['source']==source)
        proof=verify_reader(identity_record,[before,after],'service_account',pin=identity_pin.get('proof') if identity_pin is not None else None)
        if identity_pin is not None:identity_pin['proof']=proof
    return before


def open_context(env,apply):
    from .google_clients import drive_service,read_only_drive_service,read_only_sheets_service,download_drive_file
    from .settings import Settings,service_account_source
    from .private_state_bindings import unwrap
    from .sheets import SheetsDB, SheetsReadPacer
    settings=Settings();settings.validate(need_sheet=True,need_drive=True)
    path,info=service_account_source();info=info or json.loads(Path(path).read_bytes())
    config=json.loads(env['RECEIPT_CONFIRMATION_BINDING'])
    fid=unwrap('RECEIPT_REIMPORT_FILE_ID',config['file'],info['private_key'])
    if fid in [env.get(n) for n in ('AMAZON_STATE_FILE_ID','AUPAY_CARD_STATE_FILE_ID','BANK_STATE_FILE_ID','KAKEIBO_RUN_LEDGER_FILE_ID')]:
        raise StateError('confirmation_store_must_be_separate')
    drive=drive_service() if apply else read_only_drive_service()
    store=ReimportStore(DriveStateTransport(drive,ResultBinding(env['KAKEIBO_STATE_FOLDER_ID'],fid)),config['manifest'],settings.spreadsheet_id)
    for target in (env['KAKEIBO_STATE_FOLDER_ID'],fid):
        meta=drive.files().get(fileId=target,fields='owners(emailAddress),permissions(type,role,emailAddress,deleted)').execute(num_retries=0)
        owner=store.value['manifest']['owner_email'];sa=store.value['manifest']['sa_email']
        if [o['emailAddress'] for o in meta['owners']]!=[owner] or {(p['type'],p['role'],p['emailAddress']) for p in meta['permissions'] if not p.get('deleted')}!={('user','owner',owner),('user','writer',sa)}:
            raise StateError('confirmation_store_permissions_changed')
    reader=read_only_drive_service()
    inbox=normalize_folder_id(settings.receipt_drive_folder_id)
    processed_folder=getattr(settings,'processed_drive_folder_id','')
    processed=normalize_folder_id(processed_folder) if processed_folder else ''
    identity_pins={}
    initial_pins={}
    def metadata(source,folder):
        from .receipt_source_identity import lookup,FIELDS,observation,require
        fresh_reader=read_only_drive_service()
        baseline=lookup(store.value,source)
        normal=source.get('classification')=='normal'
        result=verify_receipt_source(source,folder,inbox,processed,
            lambda sid:fresh_reader.files().get(fileId=sid,fields=FIELDS if baseline or normal else 'id,parents,mimeType,version,trashed').execute(num_retries=0),
            lambda sid:download_drive_file(sid,fresh_reader),identity_record=baseline,
            identity_pin=identity_pins.setdefault(source['source_id'],{}) if baseline else None)
        if normal:
            current=observation(result);sid=source['source_id']
            require(baseline is not None or current['version']==source['version'])
            require(sid not in initial_pins or initial_pins[sid]==current);initial_pins[sid]=current
        return result
    db=SheetsDB(settings.spreadsheet_id,service=None if apply and not env.get('RECEIPT_REVIEW_ONLY_PARENT_SHA256') else read_only_sheets_service(),
        read_pacer=SheetsReadPacer() if apply else None,read_retry_base=20)
    return settings,store,db,metadata


def sync_review_visibility(review):
    """Archive completed/obsolete rows by hiding, preserving every owner cell."""
    rows=review.ui_rows()
    if not rows:return
    db=review.db
    result=db.svc.spreadsheets().get(spreadsheetId=db.sid,ranges=[f"'{TITLE}'!A1:P{max(n for n,_ in rows.values())}"],
        fields='sheets(properties(sheetId),data(startRow,rowMetadata(hiddenByUser)))').execute(num_retries=0)
    sheet=result['sheets'][0];sid=sheet['properties']['sheetId'];hidden={}
    for grid in sheet.get('data',[]):
        for i,value in enumerate(grid.get('rowMetadata',[]),grid.get('startRow',0)+1):hidden[i]=value.get('hiddenByUser',False)
    requests=[]
    for key,(n,row) in rows.items():
        hide=not review.needs_attention(key)
        if hidden.get(n,False)!=hide:
            requests.append({'updateDimensionProperties':{'range':{'sheetId':sid,'dimension':'ROWS','startIndex':n-1,'endIndex':n},
                'properties':{'hiddenByUser':hide},'fields':'hiddenByUser'}})
    from .receipt_confirmation_ui import dropdown_requests
    requests.extend(dropdown_requests(review,sid,rows))
    if requests:db.svc.spreadsheets().batchUpdate(spreadsheetId=db.sid,body={'requests':requests}).execute(num_retries=0)


@session('preparation')
def execute(env,apply,diagnostic=lambda _:None):
    from .receipt_execution_diagnostics import mark
    mark('context')
    diagnostic('confirmation_context')
    if env.get('GEMINI_API_KEY'):raise StateError('medical_process_must_not_receive_ai_key')
    from .drive_receipts import receipt_batch,receipt_intake_exclusions,receipt_intake_check_bytes,receipt_intake_metadata_hold
    receipt_batch([],env.get('RECEIPT_INTAKE_LIMIT','1'))
    receipt_intake_exclusions(env.get('RECEIPT_INTAKE_EXCLUDED_SOURCE_IDS'))
    from .google_clients import read_only_drive_service,download_drive_file
    settings,store,db,metadata=open_context(env,apply)
    hosted_mode='receipt_hosted_v1' in store.value
    normal_financial_read=(apply is True and bool(env.get('RECEIPT_HOSTED_REVIEW_BINDING'))
        and not env.get('RECEIPT_REVIEW_ONLY_PARENT_SHA256') and hosted_mode
        and store.value['receipt_hosted_v1'].get('financial_write_enabled') is True
        and 'review_only_plan' not in store.value['receipt_hosted_v1'])
    normal_authority=None
    if hosted_mode and normal_financial_read and store.value['receipt_hosted_v1'].get('financial_write_enabled') is True:
        if not env.get('RECEIPT_PARENT_ATTEMPT'):raise StateError('receipt_native_parent_attempt_required')
        from .receipt_hosted import production_authority
        normal_authority=production_authority(settings,env);normal_authority.check()
    question_before=deepcopy(store.value.get('confirmation_items',{})) if hosted_mode else None
    if apply and env.get('RECEIPT_HOSTED_REVIEW_BINDING') and 'receipt_hosted_v1' not in store.value:
        # The actual state installation is performed by the existing hosted
        # receipt child, under its private durable parent attempt. This scan
        # only produces the existing runner-local plan; no owner token here.
        if not env.get('RECEIPT_SCAN_PLAN'):
            raise StateError('receipt_hosted_review_scan_plan_required')
        Path(env['RECEIPT_SCAN_PLAN']).write_text(json.dumps(dict(
            sources=[],multipage_sources=[],hosted_receipts=True,review_only=True)),encoding='utf-8')
        return dict(found=0,written=0,medical_pending=0,medical_detected=0,blocked=0,review_rows=0)
    if apply and 'receipt_hosted_v1' in store.value:
        from .receipt_hosted import ReceiptOwner
        owner=ReceiptOwner(store,financial_apply=normal_financial_read).read()  # STOP/UNKNOWN before any legacy/UI/PDF mutation.
        if not env.get('RECEIPT_HOSTED_REVIEW_BINDING'):
            raise StateError('receipt_review_binding_required')
        if not env.get('RECEIPT_SCAN_PLAN'):
            raise StateError('receipt_hosted_review_scan_plan_required')
        if 'review_only_plan' in owner:
            # Reuse the parent's existing receipt preflight/temp plan. Do not
            # scan originals, run legacy medical writers or archive anything.
            if not env.get('RECEIPT_SCAN_PLAN'):
                raise StateError('receipt_hosted_review_scan_plan_required')
            if not env.get('RECEIPT_HOSTED_REVIEW_BINDING'):
                raise StateError('receipt_review_binding_required')
            Path(env['RECEIPT_SCAN_PLAN']).write_text(json.dumps(dict(
                sources=[],multipage_sources=[],hosted_receipts=True,review_only=True)),encoding='utf-8')
            return dict(found=0,written=0,medical_pending=0,medical_detected=0,blocked=0,review_rows=0)
    reader=read_only_drive_service()
    review=ReceiptConfirmation(store,db,metadata)
    # Medical is owner-confirmed only; legacy automatic/AI policy variables
    # cannot enable posting or derived image sending.
    if not apply:
        from types import SimpleNamespace
        # Exercise the real validator with current owner input and read-only
        # clients. Only the in-memory store receives diagnostic state changes.
        memory=SimpleNamespace(value=deepcopy(store.value))
        memory.save=lambda value:setattr(memory,'value',deepcopy(value))
        preview=ReceiptConfirmation(memory,db,metadata)
        preview.capture_inputs()
        eligible=preview.apply_confirmations(dry_run=True)
        closed=sum(x['status']=='closed_user' and review.items[k]['status']!='closed_user' for k,x in preview.items.items())
        report={'found':len(review.items),'written':0,'failure':0,'review_eligible':eligible,
            'review_closable':closed,**preview.review_counts()}
        if env.get('KAKEIBO_RUN_LEDGER_FILE_ID'):
            from .drive_run_state import StateBinding
            from .production_ledger import ProductionLedger
            from .receipt_recovery_audit import audit_rows
            binding=StateBinding('production_run',settings.spreadsheet_id,env['KAKEIBO_STATE_FOLDER_ID'],env['KAKEIBO_RUN_LEDGER_FILE_ID'])
            ledger=ProductionLedger(DriveStateTransport(reader,binding),binding)
            tables=review.tables()
            raw={'spreadsheet_id':settings.spreadsheet_id,'imports':tables['import_rows'],'expenses':tables['expense_rows']}
            report['recovery_audit']=audit_rows(raw,tables['receipt_rows'],review,ledger)
            if store.transport.read()!=store.payload or ledger.transport.read()!=ledger.payload:
                raise StateError('receipt_audit_state_changed')
        return report
    if not hosted_mode:
        review.capture_inputs()
        review.prepare_general()
        review.resolve_general_without_writes()
    def archive():
        # Hosted completion/source ownership is resolved by its own existing
        # all-member completion path. Old UI choices must not activate either
        # its medical writer or an independent legacy source action.
        if hosted_mode:return 0
        from .receipt_confirmation_archive import archive_confirmations
        from .google_clients import drive_service
        destination=getattr(settings,'processed_drive_folder_id','')
        if not destination:return 0
        return archive_confirmations(review,normalize_folder_id(settings.receipt_drive_folder_id),
            normalize_folder_id(destination),drive_service(),lambda sid:download_drive_file(sid,reader))
    resumed_archives=archive()
    folder=normalize_folder_id(settings.receipt_drive_folder_id)
    from .drive_receipts import receipt_files
    files=receipt_files(reader,folder)
    plans=[];multipage_plans=[];pdf_context=None;blocked_sources=set();counts={'found':0,'medical_detected':0,'blocked':0,'written':0,'medical_local_written':0,'failure':0,'archived':resumed_archives}
    previous_medical={x['source']['source_id'] for x in review.items.values() if x['kind']=='medical'}
    from .receipt_inbox_confirmation import configuration as inbox_configuration,answer_existing,scope as inbox_scope,match as inbox_match,metadata_history
    inbox_confirmation=inbox_configuration(env) if hosted_mode else None
    if inbox_confirmation is not None:
        if inbox_confirmation['folder_id']!=folder:raise StateError('receipt_inbox_confirmation_invalid')
        counts['owner_kind_answers']=answer_existing(review,inbox_confirmation,files)
    # Existing unchanged holds already have a durable review row. Do not let
    # them monopolize the bounded scan; owner answers are still processed.
    held={(x['source']['source_id'],x['source']['version']) for x in review.items.values()
          if x['kind']=='medical' or (x['kind']=='intake' and x['status']=='waiting' and not any(x['inputs']))}
    excluded={f['id'] for f in files if (f['id'],f.get('version')) in held}
    if hosted_mode:
        # Existing native reviews own these originals, including changed holds
        # and answered kind questions. Their own version/UNKNOWN gates remain.
        from .receipt_confirmation import closed_intake_metadata
        for f in files:
            observed=dict(source_id=f['id'],version=f.get('version'),mime_type=f['mimeType'],sha256=f.get('sha256Checksum'))
            conflicts=[(key,x) for key,x in review.items.items() if x['source']['source_id']==f['id']
                or observed['sha256'] and x['source']['sha256']==observed['sha256']]
            if any(not (closed_intake_metadata(key,x,observed,exact_source=True)
                        or metadata_history(key,x,observed,inbox_confirmation)) for key,x in conflicts):excluded.add(f['id'])
    # Durable review/unposted holds have their own polling path. They must not
    # occupy every bounded inbox slot and starve independent normal originals.
    hosted_records=store.value.get('receipt_hosted_v1',{}).get('records',{})
    excluded.update(f['id'] for f in files if f['id'] in hosted_records
        and hosted_records[f['id']].get('state') in {'review','held','validated_unposted','synthetic_complete','posted'}
        and (hosted_mode or hosted_records[f['id']]['source']['version']==f.get('version')))
    owned=[];ownership=None
    pdf_automatic=env.get('PDF_INTAKE_AUTOMATION_ENABLED')=='true'
    if hosted_mode and env.get('PDF_INTAKE_CONFIG_FILE_ID'):
        from .pdf_intake_production import open_ownership_registry
        ownership=open_ownership_registry(env,settings).load()
        owned=[p['page']['source'] for p in ownership['pages'].values()]
        from .receipt_inbox_confirmation import resumable_pdf,complete_pdf_privacy
        resumption_categories=db.categories() if pdf_automatic else None
        excluded.update(f['id'] for f in files if any(f['id']==s['source_file_id'] or
            f.get('sha256Checksum')==s['source_content_hash'] for s in owned)
            and not resumable_pdf(inbox_confirmation,dict(source_id=f['id'],version=f.get('version'),
                sha256=f.get('sha256Checksum'),mime_type=f['mimeType']),ownership,store.value,
                normal_automation=pdf_automatic,categories=resumption_categories))
    excluded.update(receipt_intake_exclusions(env.get('RECEIPT_INTAKE_EXCLUDED_SOURCE_IDS'),files=files))
    batch=receipt_batch(files,env.get('RECEIPT_INTAKE_LIMIT','1'),excluded=excluded)
    window=None
    if hosted_mode and env.get('RECEIPT_INTAKE_LIMIT')=='all':
        from .receipt_work_window import WorkWindow,rotate,progress
        window=WorkWindow(env,db=db)
        batch=rotate(batch,progress(store.value)['scan'])
        counts.update(inbox_evaluated=len(files),intake_candidates=len(batch),intake_excluded=len(files)-len(batch))
    selected={f['id'] for f in batch}
    # A partial scan must never close a review for an unexamined original.
    blocked_sources.update(f['id'] for f in files if f['id'] not in selected)
    if window is not None and pdf_automatic and ownership is not None:
        # A scan plan is a scheduling hint, NEVER original/AI/financial authority.
        # Reuse complete, same-content native observations without doing cold
        # OCR first. process_multipage still rereads bytes, source identity,
        # page count, privacy, native ownership and each effect's authority.
        # Keep the single durable scan cursor for the remaining cold/partial
        # originals, rather than resetting it with a second priority group.
        remaining=[]
        for f in batch:
            source=dict(source_id=f['id'],version=f.get('version'),sha256=f.get('sha256Checksum'),mime_type=f['mimeType'])
            registered=[(k,r) for k,r in ownership['pages'].items() if r['page']['source']['source_file_id']==f['id']]
            if (f['mimeType']=='application/pdf' and registered
                    and registered[0][1]['page']['source']['page_count']>1
                    and not receipt_intake_metadata_hold(env.get('RECEIPT_INTAKE_EXCLUDED_SOURCE_IDS'),f['id'])
                    and complete_pdf_privacy(source,[r for _,r in registered])):
                keys=[k for k,r in sorted(registered,key=lambda pair:pair[1]['page']['page_number'])]
                multipage_plans.append({**source,'page_count':len(keys),'page_keys':keys})
                counts['found']+=1;counts['multipage_sources']=counts.get('multipage_sources',0)+1
            else:remaining.append(f)
        batch=remaining
    next_preparation_turn=None
    if window is not None and normal_authority is not None and batch and multipage_plans:
        from .receipt_preparation_queue import preparation_turn
        from time import time
        turn=preparation_turn(store.value,multipage_plans,ownership,int(time()))
        if turn is not None:
            next_preparation_turn='observe'if turn=='analysis'else'analysis'
            if turn=='analysis':
                # A cold OCR observation can finish after its 120-second
                # admission window and consume the cached page's 240-second
                # latest start. Keep all existing budgets and alternate turns
                # so neither the durable queue nor new originals starve.
                blocked_sources.update(f['id']for f in batch)
                counts['deferred']=counts.get('deferred',0)+len(batch)
                counts['receipt_budget_deferred']=counts.get('receipt_budget_deferred',0)+len(batch)
                event('preparation',outcome='deferred',reason='cached_analysis_priority')
                batch=[]
    last_scanned=None
    for index,f in enumerate(batch):
        select_from('source',f,'id')
        if window is not None and not window.can_start('prepare'):
            for skipped in batch[index:]:
                select_from('source',skipped,'id')
                event('preparation',outcome='deferred',reason='admission_blocked')
            counts['deferred']=counts.get('deferred',0)+len(batch)-index
            counts['receipt_budget_deferred']=counts.get('receipt_budget_deferred',0)+len(batch)-index
            break
        last_scanned=f['id']
        try:
            diagnostic('confirmation_source_read')
            if not is_supported_receipt_mime(f['mimeType']):continue
            counts['found']+=1
            source=dict(source_id=f['id'],mime_type=f['mimeType'],version=f['version'])
            before=metadata(source,folder)
            hold=receipt_intake_metadata_hold(env.get('RECEIPT_INTAKE_EXCLUDED_SOURCE_IDS'),f['id'])
            if hold:
                # No byte retrieval, OCR, candidate or financial plan. The normal
                # owner still verifies source ownership before publishing the case.
                from .medical_receipt_privacy import classify_receipt_text
                fields='id,version,mimeType,sha256Checksum,size,parents,trashed'
                observed=reader.files().get(fileId=f['id'],fields=fields).execute(num_retries=0)
                if (any(observed.get(k)!=hold[k] for k in ('id','version','mimeType','sha256Checksum','size'))
                        or observed.get('trashed') is not False or observed.get('parents')!=[folder]
                        or observed!=reader.files().get(fileId=f['id'],fields=fields).execute(num_retries=0)
                        or before!=metadata(source,folder)):
                    raise StateError('confirmation_source_changed')
                source['sha256']=observed['sha256Checksum']
                if any(source['sha256']==s['source_content_hash'] for s in owned):
                    raise StateError('receipt_hosted_native_owner_conflict_or_unknown')
                review.observe_intake_hold(source,folder,classify_receipt_text(''),processing_hold='privacy_unknown')
                counts['blocked']+=1;blocked_sources.add(f['id']);continue
            payload=download_drive_file(f['id'],reader)
            if before!=metadata(source,folder):raise StateError('confirmation_source_changed')
            source['sha256']=sha256(payload).hexdigest()
            receipt_intake_check_bytes(env.get('RECEIPT_INTAKE_EXCLUDED_SOURCE_IDS'),source,payload)
            if any(source['sha256']==s['source_content_hash'] and
                   ((not pdf_automatic and inbox_match(inbox_confirmation,source) is None) or s['source_file_id']!=f['id']) for s in owned):
                raise StateError('receipt_hosted_native_owner_conflict_or_unknown')
            if f['mimeType']=='application/pdf':
                from .pdf_intake_production import page_count,Context
                # Always separate multipage PDFs, including when the adapter is
                # unavailable. No fall-through to whole-document AI or archive.
                try:number=page_count(payload)
                except StateError:
                    counts['blocked']+=1;blocked_sources.add(f['id']);continue
                if number>1:
                    # Whole-source/legacy ownership cannot be bypassed by changing
                    # the PDF route or minting new Unit IDs in the native registry.
                    old_sources=[r.get('source',{}) for r in review.items.values()]
                    old_sources += [r['source'] for r in store.value.get('receipt_hosted_v1',{}).get('records',{}).values()]
                    if hosted_mode and any(s.get('source_id')==f['id'] or s.get('sha256')==source['sha256'] for s in old_sources):
                        from .receipt_confirmation import closed_intake_metadata
                        conflicts=[(k,x)for k,x in review.items.items()if x['source']['source_id']==f['id']or x['source']['sha256']==source['sha256']]
                        owned_elsewhere=any(r['source']['source_id']==f['id']or r['source']['sha256']==source['sha256']for r in hosted_records.values())
                        closed_only=(conflicts and not owned_elsewhere and all(closed_intake_metadata(k,x,source,exact_source=True)
                            or metadata_history(k,x,source,inbox_confirmation)for k,x in conflicts))
                        if closed_only and (pdf_automatic or inbox_match(inbox_confirmation,source) is not None):
                            pass  # Exact current-inbox answer; normal PDF privacy/Unit checks follow.
                        elif closed_only:
                            from .medical_receipt_privacy import classify_receipt_text
                            review.observe_intake_hold(source,folder,classify_receipt_text(''))
                            counts['blocked']+=1;blocked_sources.add(f['id']);continue
                        else:
                            counts['blocked']+=1;blocked_sources.add(f['id']);continue
                    intake_enabled=(env.get('PDF_INTAKE_AUTOMATION_ENABLED')=='true' or inbox_match(inbox_confirmation,source) is not None)
                    if not intake_enabled or not env.get('PDF_INTAKE_CONFIG_FILE_ID'):
                        if hosted_mode and not intake_enabled and env.get('PDF_INTAKE_CONFIG_FILE_ID'):
                            from .medical_receipt_privacy import classify_receipt_text
                            # Uninspected content stays UNKNOWN; this is a processing
                            # hold, never a privacy decision or permission to send AI.
                            review.observe_intake_hold(source,folder,classify_receipt_text(''),processing_hold='multipage_automation_disabled')
                        counts['blocked']+=1;blocked_sources.add(f['id']);continue
                    if pdf_context is None:
                        pdf_context=Context(env,settings,db,writable=True,**({'remote_proof':False} if hosted_mode else {}))
                    from .pdf_intake_runner import observe_source
                    archived=pdf_context.proof.archive(f['id'],source['sha256']) if not hosted_mode else {'archive_allowed':False}
                    if archived['archive_allowed']:
                        from .pdf_intake_production import archive_terminal
                        archive_terminal(pdf_context,f['id'],source['sha256'])
                        counts['archived']+=1;continue
                    diagnostic('pdf_registration')
                    try:
                        with inbox_scope(inbox_confirmation,source,payload):
                            keys=observe_source(payload,f['id'],pdf_context.store,reuse_complete=True,
                                **({'can_observe':lambda:window.can_start('prepare'),'source_page_count':number} if window is not None else {}))
                    except StateError as error:
                        if str(error) not in {'pdf_intake_source_changed','pdf_intake_source_structure_invalid'}:raise
                        counts['blocked']+=1;blocked_sources.add(f['id']);continue
                    if len(keys)!=number:
                        event('preparation',outcome='deferred',reason='preparation_incomplete',level='source')
                        counts['deferred']=counts.get('deferred',0)+1
                        counts['receipt_budget_deferred']=counts.get('receipt_budget_deferred',0)+1
                        blocked_sources.add(f['id']);continue
                    multipage_plans.append({**source,'page_count':number,'page_keys':keys})
                    counts['multipage_sources']=counts.get('multipage_sources',0)+1
                    reader=read_only_drive_service()
                    continue
            owner_route='' if hosted_mode else review.route_owner_intake(source,folder)
            if owner_route and owner_route!='医療':
                continue
            with inbox_scope(inbox_confirmation,source,payload):
                gate=evaluate_receipt_privacy(payload,f['mimeType'],**({'known_source_classification':'medical'} if f['id'] in previous_medical or owner_route=='医療' else {}))
            if gate.classification=='medical':
                review.observe_medical(source,folder);counts['medical_detected']+=1
                if not hosted_mode:review.resolve_intake_kind(source,folder,gate)
            elif gate.classification=='normal' and gate.gemini_allowed:
                from .receipt_confirmation import closed_intake_metadata
                if hosted_mode and any((x['source'].get('source_id')==source['source_id']
                        or x['source'].get('sha256')==source['sha256']) and not (closed_intake_metadata(key,x,source,exact_source=True)
                            or metadata_history(key,x,source,inbox_confirmation))
                        for key,x in review.items.items()):
                    counts['blocked']+=1;blocked_sources.add(f['id']);continue
                if not hosted_mode:review.resolve_intake_kind(source,folder,gate)
                if env.get('RECEIPT_SCAN_PLAN'):
                    directory=Path(env['RECEIPT_SCAN_PLAN']).parent
                    original=directory/(sha256(f['id'].encode()).hexdigest()+'.bin')
                    original.write_bytes(payload);original.chmod(0o600)
                    plans.append(dict(source,path=str(original)))
            elif gate.classification=='payroll':
                # A confident non-receipt is outside accounting and external AI.
                if not hosted_mode:review.resolve_intake_kind(source,folder,gate)
            else:
                counts['blocked']+=1;blocked_sources.add(f['id'])
                review.observe_intake_hold(source,folder,gate)
        except StateError as error:
            if window is None or str(error) not in {
                    'confirmation_source_changed','receipt_hosted_native_owner_conflict_or_unknown'}:
                raise
            counts['blocked']+=1;blocked_sources.add(f['id'])
    diagnostic('confirmation_apply')
    if window is not None and last_scanned is not None and normal_authority is not None:
        from .receipt_work_window import advance
        advance(store,'scan',last_scanned,normal_authority.check,preparation_turn=next_preparation_turn)
    elif next_preparation_turn is not None:
        from .receipt_work_window import advance
        advance(store,'prepare',next_preparation_turn,normal_authority.check)
    if not hosted_mode:review.finish_intake_scan(blocked_sources)
    # Optional new owner uses the SAME Actions receipt scope. Never let the
    # legacy confirmation writer and the new owner both post these originals.
    hosted = 'receipt_hosted_v1' in store.value
    if hosted:
        from .receipt_hosted import ReceiptOwner
        if normal_authority is not None:normal_authority.check()
        ReceiptOwner(store,financial_apply=normal_financial_read)  # No legacy posting fallback.
    if not hosted:
        counts['written']+=review.apply_confirmations()
    counts['archived']+=archive()
    counts['medical_pending']=sum(x['kind']=='medical' and x['status']=='waiting' for x in review.items.values())
    diagnostic('confirmation_ui')
    counts['review_rows']=0
    if not hosted:
        create_ui=TITLE not in db.sheet_titles()
        counts['review_rows']=review.render()
        if create_ui or not store.value.get('confirmation_ui_configured'):
            configure_ui(db)
            value=deepcopy(store.value);value['confirmation_ui_configured']=True;store.save(value)
        sync_review_visibility(review)
    counts.update(review.review_counts())
    if env.get('RECEIPT_SCAN_PLAN'):
        plan={'sources':plans,'multipage_sources':multipage_plans}
        if hosted:
            plan['hosted_receipts']=True
            if 'review_only_plan' not in store.value['receipt_hosted_v1']:
                from .receipt_scan_questions import references,enqueue
                questions=references(question_before,store.value.get('confirmation_items',{}),folder,
                    **({'limit':None} if window is not None else {}))
                if window is not None:
                    enqueue(store,questions,normal_authority.check)
                elif questions:plan['native_questions']=questions
        path=Path(env['RECEIPT_SCAN_PLAN']);path.write_text(json.dumps(plan),encoding='utf-8');path.chmod(0o600)
    if not hosted and review.refresh_needed():
        # Existing display writer, only after actual accounting changes.
        from .expense_view import ExpenseViewPipeline
        ExpenseViewPipeline(db).refresh()
        review.mark_refreshed()
    return counts


def main():
    stage=['confirmation_context']
    try:
        from .production_flow import verify_execution_boundary,REPO
        import subprocess
        env=dict(os.environ);head=subprocess.check_output(['git','rev-parse','HEAD'],cwd=REPO,text=True).strip()
        verify_execution_boundary(env,head)
        if len(sys.argv)!=2 or sys.argv[1] not in {'preview','apply'}:raise StateError('confirmation_mode_invalid')
        print(json.dumps(execute(env,sys.argv[1]=='apply',diagnostic=lambda value:stage.__setitem__(0,value)),sort_keys=True))
    except Exception as error:
        from .production_source import source_error_code
        from .production_run import failure_diagnostic
        from .receipt_execution_diagnostics import failure as receipt_failure
        print(json.dumps({'failure':1,'error':source_error_code(error),'stage':stage[0],
                          'receipt_diagnostic':receipt_failure(error),
                          **failure_diagnostic(error)}));raise SystemExit(1)

if __name__=='__main__':main()
