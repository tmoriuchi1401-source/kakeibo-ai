"""Existing three-hour receipt flow: bounded registered PDF pages only.

Config is a private Drive reference, not a GitHub binding or session dump.
Scanner has no AI key. Runner uses separate page and posting capabilities.
"""
from copy import deepcopy
from .receipt_timing import timed, select, select_from, select_page, select_page_at, event
from hashlib import sha256
from io import BytesIO
import json
import os
from time import monotonic
from time import time
from pathlib import Path
from urllib.parse import urlencode

from .drive_run_state import StateError
from .pdf_intake_authority import digest, page_key, eligible_for_hga
from .pdf_intake_registry import DriveRegistryIO, RegistryStore, TERMINAL, DriveReadDeferred
from .pdf_intake_runner import PageIntake, observe_source
from .receipt_item_review import card,evaluate,fields
from .receipt_item_review_ui import SCHEMA, encoded_rows, requests, read_snapshot, cell_range
from .pdf_review_fields import SHEET_ID, original_uri

CONFIG_SCHEMA='pdf-intake-production-config-v1'
PAGE_MARKER='pdf-intake-page-review-v1'
MAX_FILES=3
MAX_NEW_PAGE_ANALYSES=1
PROCESS_BUDGET_SECONDS=300
PROJECTION_BUDGET_SECONDS=600


@timed('pdf_decode')
def page_count(raw):
    from pypdf import PdfReader
    if type(raw) is not bytes or len(raw)>50*1024*1024:raise StateError('pdf_intake_source_size_limit')
    try:
        reader=PdfReader(BytesIO(raw),strict=True)
        if reader.is_encrypted:raise ValueError()
        count=len(reader.pages)
        if count>50:raise ValueError()
        return count
    except Exception:raise StateError('pdf_intake_source_structure_invalid') from None


class UnavailableProof:
    """Keep unsupported human page/Unit authority held; no remote fallback."""
    def verify(self, *args, **kwargs):
        raise StateError('pdf_intake_authenticated_connection_required')


def _registry_config(env,settings,info):
    """Existing native config/ledger/ACL binding; no source or authority IO."""
    from .google_clients import read_only_drive_service,download_drive_file
    fid=env.get('PDF_INTAKE_CONFIG_FILE_ID','')
    import re
    if not re.fullmatch('[A-Za-z0-9_-]{10,150}',fid):raise StateError('pdf_intake_config_missing')
    reader=read_only_drive_service()
    meta=reader.files().get(fileId=fid,fields='id,mimeType,parents,owners(emailAddress),permissions(type,role,emailAddress,deleted)').execute(num_retries=0)
    raw=download_drive_file(fid,reader)
    if len(raw)>4096:raise StateError('pdf_intake_config_invalid')
    config=json.loads(raw)
    if (set(config)!={'schema','registry','origin','spreadsheet_id'} or config['schema']!=CONFIG_SCHEMA
            or config['spreadsheet_id']!=settings.spreadsheet_id or meta.get('id')!=fid or meta.get('mimeType')!='application/json'
            or meta.get('parents')!=[config['registry']['folder_id']]):raise StateError('pdf_intake_config_invalid')
    owner=[o.get('emailAddress') for o in meta.get('owners',[])]
    if (len(owner)!=1 or digest(owner[0])!=config['registry']['owner_digest']
            or {(p.get('type'),p.get('role'),p.get('emailAddress')) for p in meta.get('permissions',[]) if not p.get('deleted')}
            !={('user','owner',owner[0]),('user','writer',info['client_email'])}):raise StateError('pdf_intake_config_acl_changed')
    return config,reader


def open_ownership_registry(env,settings):
    """Read ALL existing native ownership, even for a different inbox.

    The ledger, configured registry, owner/SA ACL and native anchor stay exact.
    This is neither source admission nor a PDF automation/Cloud permission.
    No original, proof client, AI, writer or writable registry is opened here.
    """
    from .settings import service_account_source
    path,info=service_account_source();info=info or json.loads(Path(path).read_bytes())
    config,_=_registry_config(env,settings,info)
    io=DriveRegistryIO(config['registry'],info,writable=False)
    store=RegistryStore(io,io.anchor);store.load()
    return store


class Context:
    def __init__(self,env,settings,db,*,writable,remote_proof=True):
        self.process_started=monotonic()
        self._source_observation=None
        self.env=env
        self.work_window=None
        if env.get('RECEIPT_INTAKE_LIMIT')=='all':
            from .receipt_work_window import WorkWindow
            self.work_window=WorkWindow(env,db=db)
            self.process_started=self.work_window.started
        from .receipt_inbox_confirmation import configuration
        self.inbox_confirmation=configuration(env)
        from .settings import service_account_source
        path,info=service_account_source();self.info=info or json.loads(Path(path).read_bytes())
        config,self.reader=_registry_config(env,settings,self.info)
        from .drive_receipts import normalize_folder_id
        if (config['registry']['inbox_id']!=normalize_folder_id(settings.receipt_drive_folder_id)
                or config['registry']['processed_id']!=normalize_folder_id(settings.processed_drive_folder_id)):
            raise StateError('pdf_intake_folder_binding_changed')
        self.config,self.db=config,db
        self.io=DriveRegistryIO(config['registry'],self.info,writable=writable)
        self.store=RegistryStore(self.io,self.io.anchor);self.store.load()
        if remote_proof:
            from .pdf_intake_proof_client import ProofClient
            self.proof=ProofClient(config['origin'],self.info)
        else:
            # Hosted receipts reuse native page/Unit processing without
            # adopting the historical Cloud Run authentication dependency.
            self.proof=UnavailableProof()

    @timed('source_verification',level='source',key_arg=1)
    def source(self,sid):
        from .google_clients import download_drive_file,read_only_drive_service
        # OCR/AI can take minutes. Freshness checks use a fresh transport
        # rather than a connection left idle during local processing.
        reader=read_only_drive_service()
        fields='id,mimeType,parents,version,trashed,size'
        cached=getattr(self,'_source_observation',None)
        self._source_observation=None
        before=reader.files().get(fileId=sid,fields=fields).execute(num_retries=0)
        if (before.get('id')!=sid or before.get('mimeType')!='application/pdf' or before.get('trashed')
                or before.get('parents') not in ([self.config['registry']['inbox_id']],[self.config['registry']['processed_id']])):
            raise StateError('pdf_intake_source_location_changed')
        if not 0<int(before.get('size',0))<=50*1024*1024:raise StateError('pdf_intake_source_size_limit')
        # Drive's monotonic version reflects every server-side change. Reuse
        # only one immutable original at an exact version/metadata identity;
        # both fresh metadata reads remain mandatory on every permission/retry.
        version=before.get('version')
        reusable=type(version)is str and version.isascii() and version.isdecimal() and int(version)>0
        raw=cached[1]if reusable and cached is not None and cached[0]==before else download_drive_file(sid,reader)
        if (type(raw)is not bytes or len(raw)!=int(before['size']) or len(raw)>50*1024*1024
                or reader.files().get(fileId=sid,fields=fields).execute(num_retries=0)!=before):
            raise StateError('pdf_intake_source_changed')
        if reusable:self._source_observation=(deepcopy(before),raw)
        return raw

    def runner(self,settings):
        def analyzer(permission):
            from .gemini_ai import GeminiAI
            from .page_receipt_ai import GeminiPageReceipts
            ai=GeminiAI(settings.gemini_api_key,settings.normal_receipt_gemini_model,request_attempts=1)
            return GeminiPageReceipts(ai.client,ai.model,permission,retry_reads=True)
        from .utils import now_jst_string
        return PageIntake(self.store,self.source,self.db,self.proof,analyzer,clock=now_jst_string,
                          unit_limit=None if getattr(self,'work_window',None) is not None else 1)


class Projection:
    """Append to the existing sheet once. Never overwrite owner input."""
    def __init__(self,context):self.context=context;self.db=context.db
    def rows(self):
        rows=self.db.get_raw("'PDFページ確認'!A1:W5000")
        if len(rows)>=5000:raise StateError('pdf_intake_review_extent_limit')
        return rows
    def batch(self,requests):
        if requests:self.db.svc.spreadsheets().batchUpdate(spreadsheetId=self.db.sid,body={'requests':requests}).execute(num_retries=0)
    def geometry(self):
        result=self.db.svc.spreadsheets().get(spreadsheetId=self.db.sid,fields='sheets(properties)').execute(num_retries=0)
        p=next((s['properties'] for s in result['sheets'] if s['properties']['title']=='PDFページ確認'),None)
        if p is None or p['sheetId']!=SHEET_ID:raise StateError('pdf_intake_review_sheet_changed')
        return p['gridProperties']
    def link(self,index,uri):
        self.batch([{'repeatCell':{'range':cell_range(index,1),
            'cell':{'userEnteredFormat':{'textFormat':{'link':{'uri':uri}}}},'fields':'userEnteredFormat.textFormat.link'}}])
    def pending(self,key):
        record=self.context.store.load()['pages'][key];page=record['page'];rows=self.rows()
        if any(len(r)>18 and r[17]==PAGE_MARKER and r[18]==key for r in rows):return
        kind=page['automatic_classification'];allowed=eligible_for_hga(page)
        label='医療：AI送信せず手入力確認待ち' if kind=='medical' else '給与：専用経路で処理' if kind=='payroll' else '一般レシートの送信許可待ち' if allowed else 'ページの原本確認が必要です'
        values=[]
        for f,l,v in [('target','対象',f"p{page['page_number']}"),('state','状態',label),('original','原本','ページ全体を見る'),('permission','送信許可','一般レシートとしてGemini送信を許可' if allowed else '外部AI送信は停止中')]:
            row=['']*23;row[0:2]=[l,v];row[17:21]=[PAGE_MARKER,key,json.dumps(page,separators=(',',':')),f];values.append(row)
        start=max(len(rows),145);geometry=self.geometry();batch=[]
        if geometry['rowCount']<start+len(values):batch.append({'appendDimension':{'sheetId':SHEET_ID,'dimension':'ROWS','length':start+len(values)-geometry['rowCount']}})
        if geometry['columnCount']<23:batch.append({'appendDimension':{'sheetId':SHEET_ID,'dimension':'COLUMNS','length':23-geometry['columnCount']}})
        batch.append({'updateCells':{'range':{'sheetId':SHEET_ID,'startRowIndex':start,'endRowIndex':start+len(values),'startColumnIndex':0,'endColumnIndex':23},
            'rows':[{'values':[{'userEnteredValue':{'stringValue':str(v)}} for v in row]} for row in values],'fields':'userEnteredValue'}})
        batch.append({'mergeCells':{'range':{'sheetId':SHEET_ID,'startRowIndex':start,'endRowIndex':start+len(values),'startColumnIndex':1,'endColumnIndex':17},'mergeType':'MERGE_ROWS'}})
        if self.rows()!=rows:raise StateError('pdf_intake_review_changed')
        self.batch(batch);self.link(start+2,original_uri(page['source']['source_file_id'],page['page_number']))
        if allowed:self.link(start+3,self.context.config['origin']+'/review?'+urlencode({'target':key}))
    def unit(self,key,uid):
        state=self.context.store.load();unit=state['pages'][key]['units'][uid];candidate=unit['candidate'];rows=self.rows()
        # A two-resource candidate revision is reconciled by exact read-back,
        # never silently appended as another card by a scheduled run.
        if unit['status']=='settlement_projection_pending':return
        view=candidate['view'];found=[i for i,r in enumerate(rows) if len(r)>18 and r[17]==SCHEMA and r[18]==view['token']]
        if found:
            read_snapshot(rows,view,original_uri(state['pages'][key]['page']['source']['source_file_id'],state['pages'][key]['page']['page_number']))
        else:
            values=encoded_rows(view);start=max(len(rows),145);geometry=self.geometry()
            # Reuse the semantic formatter on a virtual, equal-length placeholder.
            virtual=deepcopy(rows)+[[] for _ in range(start-len(rows))]+deepcopy(values)
            batch,_,actual,extra=requests(virtual,deepcopy(virtual),[view],self.db.categories(),column_count=geometry['columnCount'],row_count=geometry['rowCount'])
            if actual!=start or extra:raise StateError('pdf_intake_review_projection_invalid')
            if geometry['rowCount']<start+len(values):batch.insert(0,{'appendDimension':{'sheetId':SHEET_ID,'dimension':'ROWS','length':start+len(values)-geometry['rowCount']}})
            if self.rows()!=rows:raise StateError('pdf_intake_review_changed')
            self.batch(batch)
            read_snapshot(self.rows(),view,original_uri(state['pages'][key]['page']['source']['source_file_id'],state['pages'][key]['page']['page_number']))
        if not candidate.get('ui_projected'):
            latest=self.context.store.load()
            if latest['pages'][key]!=state['pages'][key]:raise StateError('pdf_intake_review_candidate_changed')
            latest['pages'][key]['units'][uid]['candidate']['ui_projected']=True;latest['generation']+=1;self.context.store.save(latest)
    def snapshot(self,key,uid):
        candidate=self.context.store.load()['pages'][key]['units'][uid]['candidate']
        return read_snapshot(self.rows(),candidate['view'],original_uri(candidate['view']['identity']['source_file_id'],candidate['view']['identity']['page_number']))
    def confirmation_link(self,key,uid):
        view=self.context.store.load()['pages'][key]['units'][uid]['candidate']['view'];rows=self.rows()
        indices=[i for i,r in enumerate(rows) if len(r)>20 and r[17]==SCHEMA and r[18]==view['token'] and r[20]=='result']
        if len(indices)!=1:raise StateError('pdf_intake_review_result_missing')
        self.link(indices[0],self.context.config['origin']+'/review?'+urlencode({'target':key,'unit':uid}))
    def hide(self,key,uid):
        view=self.context.store.load()['pages'][key]['units'][uid]['candidate']['view'];rows=self.rows()
        indices=[i for i,r in enumerate(rows) if len(r)>18 and r[17]==SCHEMA and r[18]==view['token']]
        if not indices:return
        if indices!=list(range(indices[0],indices[-1]+1)):raise StateError('pdf_intake_review_fragmented')
        self.batch([{'updateDimensionProperties':{'range':{'sheetId':SHEET_ID,'dimension':'ROWS','startIndex':indices[0],'endIndex':indices[-1]+1},'properties':{'hiddenByUser':True},'fields':'hiddenByUser'}}])

    def hide_pending(self,key):
        indices=[i for i,r in enumerate(self.rows()) if len(r)>18 and r[17]==PAGE_MARKER and r[18]==key]
        if indices:
            if indices!=list(range(indices[0],indices[-1]+1)):raise StateError('pdf_intake_review_fragmented')
            self.batch([{'updateDimensionProperties':{'range':{'sheetId':SHEET_ID,'dimension':'ROWS','startIndex':indices[0],'endIndex':indices[-1]+1},'properties':{'hiddenByUser':True},'fields':'hiddenByUser'}}])


def process(context,settings,plans,*,apply,financial_write=True,unified_runtime=None,work_kind='all'):
    effects={'attempted':False}
    def before_effect():effects['attempted']=True
    try:
        return _process(context,settings,plans,apply=apply,financial_write=financial_write,
                        unified_runtime=unified_runtime,before_effect=before_effect,work_kind=work_kind)
    except DriveReadDeferred:
        if (unified_runtime is None or effects['attempted']
                or getattr(context.store.io,'mutation_attempted',True)):
            raise
        # No AI, registry, financial or review write was reached. Native state
        # stays resumable; ordinary completion releases only this parent attempt.
        return dict(deferred=len(plans),pdf_drive_read_deferred=1)
    finally:
        # Deferred projections may retain Context until the end of the run;
        # they must not retain one PDF per original alongside those handles.
        context._source_observation=None


def _saved_review_projection(record,now):
    from .pdf_analysis_outcomes import due
    page=record['page']
    return (record['status']=='analysis_review' and not record['analysis'] and not record['units']
            and bool(record.get('analysis_outcomes')) and page['automatic_classification']=='normal'
            and page['observation_complete'] and not page['clearly_sensitive'] and not due(record,now))


def _fair_work(plans,state,root,*,categories=None,work_kind='all'):
    """Saved actionable Units first; one page per source in each round."""
    from .receipt_work_window import rotate,progress
    from .pdf_analysis_outcomes import due
    from .pdf_saved_analysis_revision import due as revision_due,evaluate_unit,unanswered
    cursor=progress(root)
    ordered=rotate(plans,cursor['pdf'],key=lambda s:s['source_id'])
    reviewed={r.get('native_ref',{}).get('key') for r in root.get('receipt_hosted_v1',{}).get('requests',{}).values()}
    from .receipt_normal_candidate import request_hint
    from .receipt_saved_unit_source import eligible as saved_unit_eligible
    if work_kind not in {'all','saved','remaining'}:raise StateError('pdf_intake_work_kind_invalid')
    structure_reviewed={r.get('native_ref',{}).get('key')
        for r in root.get('receipt_hosted_v1',{}).get('requests',{}).values()
        if r.get('kind')=='pdf_structure'and r.get('native_ref',{}).get('namespace')=='pdf_registry'}
    groups={'saved':[],'projection':[],'fresh':[],'review':[]}
    now=int(time())
    for source in ordered:
        pages=[(k,r) for k,r in state['pages'].items() if r['page']['source']['source_file_id']==source['source_id']]
        unknown=any(r['status']=='analysis_started' or unanswered(r) for _,r in pages)
        saved=[];projection=[];fresh=[];review=[]
        for key,r in rotate(pages,cursor['pages'].get(source['source_id'],''),key=lambda pair:pair[0]):
            if not unknown and revision_due(r,now):
                fresh.append(key);continue
            if r['analysis'] or r['units']:
                units=[u for uid,u in r['units'].items() if u['status'] not in TERMINAL and (uid not in reviewed
                    or categories is not None and request_hint(root,uid) is not None and (not unknown or saved_unit_eligible(state,uid)))
                       and not u.get('candidate',{}).get('ui_projected')]
                if units:
                    from .receipt_item_review import evaluate,fields
                    ready=categories is None or any(evaluate_unit(r,uid,categories)['status']=='ready_to_confirm' for uid,u in r['units'].items() if u in units)
                    (saved if ready else review).append(key)
            elif not unknown and r['status'] not in TERMINAL and r['status']!='privacy_observation_changed' and due(r,int(time())):
                fresh.append(key)
            elif (not unknown and source['source_id']not in structure_reviewed and not projection
                    and _saved_review_projection(r,now)):
                projection.append(key)  # One whole-source case, not one per rejected page.
        groups['saved'].append((source,saved));groups['projection'].append((source,projection))
        groups['fresh'].append((source,fresh));groups['review'].append((source,review))
    work=[]
    phases=('saved',) if work_kind=='saved' else ('projection','fresh','review') if work_kind=='remaining' else tuple(groups)
    for phase in phases:
        queues=groups[phase]
        while any(keys for _,keys in queues):
            for source,keys in queues:
                if keys:work.append((source,[keys.pop(0)]))
    return work


def _unchanged_saved_hold(context,runner,key,uid,unit):
    """A current validation can defer work; it never grants posting authority."""
    candidate=unit['candidate']
    if (unit['intent']is not None or unit['readback']is not None or unit['posting_authority']is not None
            or candidate.get('ui_projected')or candidate.get('posting')or candidate.get('confirmation_journal')):
        return None
    from .receipt_item_review import evaluate,fields
    from .pdf_saved_analysis_revision import evaluate_unit
    record=context.store.load()['pages'][key]
    if record['units'][uid]!=unit:return None
    validation=evaluate_unit(record,uid,runner.db.categories())
    if validation['status'] not in {'needs_review','needs_human_completion'}:return None
    # Do not turn a planning observation into an effect or miss a new intent.
    # A changed Unit falls through to the unchanged fresh financial safeguards.
    if context.store.load()['pages'][key]['units'][uid]!=unit:return None
    return dict(status=validation['status'],write=0)


def _process(context,settings,plans,*,apply,financial_write,unified_runtime,before_effect,work_kind='all'):
    started=getattr(context,'process_started',monotonic())
    window=getattr(context,'work_window',None)
    # Selection only narrows ordinary all-inbox work; it grants no authority.
    if (work_kind not in {'all','saved','remaining'} or work_kind!='all'
            and (window is None or unified_runtime is None)):
        raise StateError('pdf_intake_work_kind_invalid')
    if unified_runtime is not None:
        state=unified_runtime.owner.read()
        from .receipt_normal_pdf_posting import has_unit_review
        if (apply is not True or type(financial_write) is not bool
                or financial_write is not (unified_runtime.native_apply and state['financial_write_enabled'])):
            raise StateError('receipt_scan_pdf_review_changed')
        from .receipt_scan_pdf_reviews import UnifiedPDFProjection
        from .sheets import SheetsReadPacer
        from .receipt_work_window import FINISH_SECONDS
        projection=UnifiedPDFProjection(unified_runtime,context,plans,case_pacer=SheetsReadPacer(interval=61),
                                        deadline=window.started+FINISH_SECONDS if window is not None else started+PROJECTION_BUDGET_SECONDS,
                                        clock=monotonic,before_stage=before_effect,
                                        admit=(lambda:window.can_start('projection')) if window is not None else None)
        projection.skip_owned=window is not None
    else:projection=Projection(context)
    runner=context.runner(settings)
    counts={'found':0,'written':0,'needs_review':0,'unchanged':0,'failure':0}
    analyzed=0
    if window is None and len(plans)>MAX_FILES:raise StateError('pdf_intake_file_limit')
    sources={p['source_id'] for p in plans}
    # One observation for selection only. Every actual page admission, durable
    # claim, wire permission, posting and readback still reloads its native state.
    # A selection snapshot cannot authorize work or reset an UNKNOWN fence.
    work_state=context.store.load()
    from .pdf_saved_analysis_revision import due as revision_due,unanswered,evaluate_unit
    held_sources={r['page']['source']['source_file_id'] for r in work_state['pages'].values()if r['status']=='analysis_started' or unanswered(r)}
    from .pdf_analysis_outcomes import due,circuit_open
    pending=[key for key,r in work_state['pages'].items()
             if r['page']['source']['source_file_id'] in sources-held_sources
             and r['status']!='privacy_observation_changed' and r['page']['observation_complete']
             and (revision_due(r,int(time())) or not r['analysis'] and (window is None or not r['units']) and due(r,int(time())))
             and not r['page']['clearly_sensitive']
             and (r['page']['automatic_classification']=='normal' or r['authority'].get('single_page_ai'))]
    pending.sort()
    # Rotate the bounded AI slot each three-hour window. A single failing
    # page must not indefinitely starve other independently eligible pages.
    offset=(int(time())//10800)%len(pending) if pending else 0
    selected=set(pending if window is not None else (pending[offset:]+pending[:offset])[:MAX_NEW_PAGE_ANALYSES])
    work=_fair_work(plans,work_state,unified_runtime.owner.store.value,
        categories=runner.db.categories(),work_kind=work_kind) if window is not None and unified_runtime is not None else [(s,None) for s in plans]
    raw_cache={};last_source=last_page=None
    for source,scheduled_keys in work:
        projection_only=False
        select_from('source',source,'source_id')
        if scheduled_keys and len(scheduled_keys)==1:select_page_at(work_state,scheduled_keys[0])
        # Selection may defer without source/registry IO. It grants no work:
        # execution below still rereads the page and checks its actual budget.
        admission_kind='work'
        if window is not None and scheduled_keys and len(scheduled_keys)==1:
            planned=work_state['pages'][scheduled_keys[0]]
            projection_only=_saved_review_projection(planned,int(time()))
            if projection_only:admission_kind='projection'
            elif revision_due(planned,int(time())):admission_kind='analysis'
            elif planned['analysis']or planned['units']:admission_kind='write'
            elif planned['page']['automatic_classification']=='normal' or planned['authority'].get('single_page_ai'):
                admission_kind='analysis'
        if (window is not None and not window.can_start(admission_kind)
                or window is None and monotonic()-started>=PROCESS_BUDGET_SECONDS):
            event('execution',outcome='deferred',reason='admission_blocked'if window is not None else'time_start')
            counts['pdf_budget_deferred']=counts.get('pdf_budget_deferred',0)+1
            counts['deferred']=counts.get('deferred',0)+1;continue
        if projection_only:
            # A saved, definitively returned rejection only needs the existing
            # native review path. Never reopen its AI reservation or analysis
            # cursor. Actual intake still performs all fresh source/owner checks.
            state=context.store.load();key=scheduled_keys[0]
            records=[r for r in state['pages'].values()if r['page']['source']['source_file_id']==source['source_id']]
            from .receipt_inbox_confirmation import complete_pdf_privacy
            if (state['pages'].get(key)!=planned or not _saved_review_projection(state['pages'][key],int(time()))
                    or not complete_pdf_privacy(source,records)
                    or any(r['status']=='analysis_started'or any(u.get('intent')is not None
                        and u['intent'].get('status')!='complete'for u in r['units'].values())for r in records)):
                counts['deferred']=counts.get('deferred',0)+1;continue
            counts['needs_review']+=1
            if apply:projection.pending(key)
            continue
        from .receipt_source_identity import pdf_original
        original=pdf_original(unified_runtime.owner.store.value,source)if unified_runtime is not None else None
        def source_guard(page):
            if (page['source']['source_file_id']!=original['source_id'] or page['source']['source_content_hash']!=original['sha256']
                    or page['source']['page_count']!=source['page_count']):raise StateError('pdf_intake_source_changed')
            unified_runtime.writer.authority.check();unified_runtime._fresh(original)
        # The scanner plan is NOT permission. Runtime rereads registry and source.
        try:
            raw=raw_cache.get(source['source_id'])
            if raw is None:
                raw=context.source(source['source_id'])
                raw_cache.clear()  # Keep at most one bounded original in memory.
                raw_cache[source['source_id']]=raw
            if sha256(raw).hexdigest()!=source['sha256'] or page_count(raw)!=source['page_count']:
                raise StateError('pdf_intake_source_changed')
            state=context.store.load();keys=[k for k,r in state['pages'].items() if r['page']['source']['source_file_id']==source['source_id']]
            if len(keys)!=source['page_count']:raise StateError('pdf_intake_source_pages_missing')
            # Reuse saved Units before a new AI reading can consume the budget.
            # Existing Unit ownership, input and accounting gates still apply.
            keys.sort(key=lambda key:not bool(state['pages'][key]['analysis']))
            if scheduled_keys is not None:keys=scheduled_keys
        except DriveReadDeferred:raise
        except Exception:counts['failure']+=1;continue
        unknown=[k for k in keys if state['pages'][k]['status']=='analysis_started' or unanswered(state['pages'][k])]
        if unknown and unified_runtime is not None:
            counts['needs_review']+=1
            if apply:projection.pending(unknown[0])
            from .receipt_inbox_confirmation import match as inbox_match,complete_pdf_privacy
            if (inbox_match(getattr(context,'inbox_confirmation',None),source) is None
                    or not complete_pdf_privacy(source,[state['pages'][k]for k in keys])):
                continue
            # Preserve every UNKNOWN page and forbid ANY new AI in this source.
            # Already saved results may still use their unchanged Unit validator.
        for key in keys:
            record=context.store.load()['pages'][key]
            select_page(record,fallback=key)
            if unknown and (not record['analysis'] or not record['units']):continue
            # A retry can become due after planning. Fresh unanalysed work must
            # never inherit the shorter write reserve or an unselected AI slot.
            new_analysis=key in pending
            requires_analysis=new_analysis or revision_due(record,int(time())) or (window is not None and not(record['analysis']or record['units'])
                and (record['page']['automatic_classification']=='normal' or record['authority'].get('single_page_ai')))
            if (window is not None and not window.can_start('analysis' if requires_analysis else 'write')
                    or window is None and monotonic()-started>=PROCESS_BUDGET_SECONDS):
                event('execution',outcome='deferred',reason='admission_blocked'if window is not None else'time_start')
                counts['pdf_budget_deferred']=counts.get('pdf_budget_deferred',0)+1
                counts['deferred']=counts.get('deferred',0)+1;continue
            circuit_denied=requires_analysis and circuit_open(context.store.load()['pages'].values(),int(time()))
            page_denied=requires_analysis and (key not in selected or window is None and analyzed>=MAX_NEW_PAGE_ANALYSES)
            unit_denied=requires_analysis and runner.unit_limit is not None and runner.written>=runner.unit_limit
            if circuit_denied or page_denied or unit_denied:
                event('execution',outcome='deferred',reason='circuit_open'if circuit_denied else'page_limit'if page_denied else'unit_limit')
                counts['deferred']=counts.get('deferred',0)+1;continue
            # Native completion/review already tracks saved work. Only a new
            # AI admission advances its round-robin; a later review or circuit
            # skip must not reset the successor of the page actually tried.
            if new_analysis:last_source,last_page=source['source_id'],key
            try:
                if new_analysis:analyzed+=1
                from .receipt_inbox_confirmation import scope as inbox_scope
                with inbox_scope(getattr(context,'inbox_confirmation',None),source,raw):
                    if requires_analysis or not record['analysis']:before_effect()
                    if window is not None and not requires_analysis and (record['analysis'] or record['units']):
                        result={'status':record['status'],'units':len(record['units'])}
                    else:
                        result=runner.analyze(key,source_guard=source_guard)if unified_runtime is not None else runner.analyze(key)
                for code,value in result.get('hold_counts',{}).items():counts[code]=counts.get(code,0)+value
                if not context.store.load()['pages'][key]['units']:
                    counts['needs_review']+=1
                    if apply:projection.pending(key)
                    continue
                if apply:projection.hide_pending(key)
            except DriveReadDeferred:raise
            except StateError:
                counts['needs_review']+=1
                if apply:projection.pending(key)
                continue
            except Exception:counts['failure']+=1;continue
            for uid in context.store.load()['pages'][key]['units']:
                select('unit',uid)
                if (window is not None and not window.can_start('write')
                        or window is None and monotonic()-started>=PROCESS_BUDGET_SECONDS):
                    event('execution',outcome='deferred',reason='admission_blocked'if window is not None else'time_start')
                    counts['pdf_budget_deferred']=counts.get('pdf_budget_deferred',0)+1
                    counts['deferred']=counts.get('deferred',0)+1;continue
                counts['found']+=1
                try:
                    unit=context.store.load()['pages'][key]['units'][uid]
                    if unified_runtime is not None and unit['status'] in TERMINAL:
                        # Retained native completion is not a new registration
                        # or a reason to replay the old projection's inputs.
                        outcome={'status':'terminal','write':0}
                    elif unified_runtime is not None and (unit['candidate'].get('ui_projected')or has_unit_review(unified_runtime,uid)):
                        # Only a native draft with independently ready evidence
                        # may enter the exact default-input automatic lane.
                        # Changed drafts and legacy confirmations stay owned.
                        from .receipt_normal_candidate import request_hint,complete as complete_candidate
                        automatic_id=request_hint(unified_runtime.owner.store.value,uid)
                        from .receipt_saved_unit_source import eligible as saved_unit_eligible
                        if (financial_write and (not unknown or saved_unit_eligible(context.store.load(),uid)) and not unit['candidate'].get('ui_projected') and automatic_id is not None
                                and evaluate_unit(context.store.load()['pages'][key],uid,runner.db.categories())['status']=='ready_to_confirm'):
                            before_effect()
                            answer=complete_candidate(unified_runtime,runner,automatic_id,apply=apply and financial_write,
                                admit=lambda:window.can_start('write') if window is not None else monotonic()-started<PROCESS_BUDGET_SECONDS)
                            if answer.get('state')=='記帳済み':
                                saved=unified_runtime.owner.store.value['receipt_hosted_v1']['requests'][automatic_id]['automatic']['native_plan']
                                outcome=dict(status='imported',write=1,items=saved['item_count'],total=saved['total'])
                                if 'purchase_link' in saved:outcome.update(linked_existing=True,spending_delta=0)
                            else:outcome=dict(status=answer['status'],write=0)
                        else:outcome={'status':'posting_authority_required','write':0}
                    elif unit['candidate'].get('ui_projected'):
                        snapshot=projection.snapshot(key,uid)
                        before_effect()
                        outcome=runner.post_manual(key,uid,snapshot,apply=apply and financial_write)
                        if outcome.get('status')=='posting_authority_required' and apply and financial_write:
                            prepared=runner.prepare_manual(key,uid,snapshot)
                            if prepared['status']=='awaiting_authenticated_confirmation':projection.confirmation_link(key,uid)
                    elif (window is not None and unified_runtime is not None and financial_write
                            and record['page']['automatic_classification']=='normal'
                            and (hold:=_unchanged_saved_hold(context,runner,key,uid,unit))is not None):
                        # Neither existing-purchase linking nor normal posting
                        # can accept this unchanged incomplete candidate. Keep
                        # the existing fresh exception projection below.
                        outcome=hold
                    else:
                        if unified_runtime is not None and financial_write:
                            def execution_guard():
                                unified_runtime.writer.authority.check()
                                current=unified_runtime.owner.read()
                                if (current['financial_write_enabled'] is not True or unified_runtime.native_apply is not True
                                        or unified_runtime.owner.store.transport.read()!=unified_runtime.owner.store.payload):
                                    raise StateError('receipt_hosted_unknown_no_retry')
                                unified_runtime._fresh(original)
                            execution_guard()
                            from .receipt_normal_pdf_posting import link_existing_unit
                            before_effect()
                            outcome=link_existing_unit(unified_runtime,runner,key,uid,original)
                            if outcome is None:outcome=runner.post_normal(key,uid,apply=True,execution_guard=execution_guard)
                        else:
                            before_effect()
                            outcome=runner.post_normal(key,uid,apply=apply and financial_write)
                    if (unified_runtime is not None and financial_write
                            and (outcome.get('retry_allowed') is False or outcome.get('write_outcome')=='unknown')):
                        raise StateError('pdf_registered_reconciliation_required')
                    status=outcome['status']
                    if status=='imported':
                        counts['written']+=1;projection.hide(key,uid)
                        if outcome.get('linked_existing'):counts['linked_existing']=counts.get('linked_existing',0)+1
                    elif status in {'complete','terminal'}:
                        counts['unchanged']+=1
                        if apply and context.store.load()['pages'][key]['units'][uid]['status'] in TERMINAL:projection.hide(key,uid)
                    elif status=='unit_limit':counts['unchanged']+=1
                    elif status=='deferred':
                        counts['deferred']=counts.get('deferred',0)+1
                        counts['pdf_budget_deferred']=counts.get('pdf_budget_deferred',0)+1
                    elif unified_runtime is not None and status=='ready_to_write':
                        # Financial OFF is not a human review requirement.
                        counts['unchanged']+=1
                    else:
                        counts['needs_review']+=1
                        if apply:projection.unit(key,uid)
                except DriveReadDeferred:raise
                except StateError as error:
                    current=context.store.load()['pages'][key]['units'][uid]
                    if (unified_runtime is not None and financial_write
                            and (str(error)=='pdf_registered_reconciliation_required'
                                or current.get('intent') is not None and current['intent'].get('status')!='complete')):
                        raise  # Stop before another Unit, never auto-complete an uncertain attempt.
                    counts['needs_review']+=1
                    if apply:projection.unit(key,uid)
                except Exception:counts['failure']+=1
        # Unified financial activation is not original-move authority. Keep its
        # all-member completion/original operation separately approved.
        if apply and financial_write and unified_runtime is None:
            try:
                current=context.store.load();pages=[r for r in current['pages'].values() if r['page']['source']['source_file_id']==source['source_id']]
                if len(pages)==source['page_count'] and all(r['units'] and all(u['status'] in TERMINAL for u in r['units'].values()) for r in pages):
                    if archive_terminal(context,source['source_id'],source['sha256']):counts['archived']=counts.get('archived',0)+1
            except StateError:counts['archive_held']=counts.get('archive_held',0)+1
    if unified_runtime is not None:
        if window is not None and getattr(unified_runtime,'defer_pdf_projection',False):
            if not hasattr(unified_runtime,'pending_pdf_projections'):unified_runtime.pending_pdf_projections=[]
            unified_runtime.pending_pdf_projections.append(projection)
        else:
            counts['unified_cases']=projection.flush()
            counts['unified_deferred']=projection.deferred
            counts['legacy_projection_held']=projection.legacy_held
            if projection.budget_deferred:counts['pdf_budget_deferred']=counts.get('pdf_budget_deferred',0)+projection.budget_deferred
        if window is not None and apply and last_source is not None:
            from .receipt_work_window import advance
            advance(unified_runtime.owner.store,'pdf',last_source,unified_runtime.writer.authority.check)
            advance(unified_runtime.owner.store,'page',last_page,unified_runtime.writer.authority.check,source_id=last_source)
    return counts


def archive_terminal(context,sid,source_hash):
    """Attest exact ledger history first, move once, compact ONLY current data."""
    registered=context.store.load()
    pages={k:r for k,r in registered['pages'].items() if r['page']['source']['source_file_id']==sid}
    from .pdf_saved_analysis_revision import KEY as REVISION
    if any(r['status']=='analysis_started' or REVISION in r and r[REVISION]['phase']!='complete'for r in pages.values()):return False
    proof=context.proof.archive(sid,source_hash,attest=bool(pages))
    if proof['archive_allowed'] is not True:return False
    before=context.source(sid)
    if sha256(before).hexdigest()!=source_hash:raise StateError('pdf_intake_archive_source_changed')
    from .google_clients import drive_service
    drive=drive_service();fields='id,parents,mimeType,version,trashed'
    meta=drive.files().get(fileId=sid,fields=fields).execute(num_retries=0)
    inbox=context.config['registry']['inbox_id'];processed=context.config['registry']['processed_id']
    if meta.get('parents')==[inbox]:
        # Any lost response is resolved by one read-back, never an automatic retry.
        try:drive.files().update(fileId=sid,addParents=processed,removeParents=inbox,fields=fields).execute(num_retries=0)
        except Exception:pass
    after=drive.files().get(fileId=sid,fields=fields).execute(num_retries=0)
    if after.get('id')!=sid or after.get('parents')!=[processed] or after.get('trashed'):
        raise StateError('pdf_intake_archive_move_outcome_unknown')
    if sha256(context.source(sid)).hexdigest()!=source_hash:raise StateError('pdf_intake_archive_source_changed')
    verified=context.proof.archive(sid,source_hash)
    if verified['archive_allowed'] is not True or verified['summary_digest']!=proof['summary_digest']:
        raise StateError('pdf_intake_archive_history_changed')
    latest=context.store.load()
    if {k:r for k,r in latest['pages'].items() if k in pages}!=pages:
        raise StateError('pdf_intake_archive_current_changed')
    if pages:
        for k in pages:del latest['pages'][k]
        latest['generation']+=1;context.store.save(latest)
    return True
