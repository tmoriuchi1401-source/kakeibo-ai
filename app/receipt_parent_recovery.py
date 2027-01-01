"""Evidence-bound operator repair via existing store/archive/release contracts.

No replay, financial client, native intent reset, new file, or automatic resume.
The private record must be separately approved and installed in the existing
owner configuration. Ordinary review registration cannot create this record.
"""
import base64
from copy import deepcopy
from hashlib import sha256
import json
import re

from .drive_run_state import StateError
from .page_receipt_model import digest
from .production_ledger import ProductionLedger,validate_ledger
from .receipt_reimport_production import encoded
from .receipt_execution_diagnostics import mark

HISTORY='receipt_parent_reconciliation_history'
SCHEMA='receipt-parent-reconciliation-v1'
TABLES=frozenset({'支出明細','収入明細','レシート','取込データ','要確認','カテゴリ','商品マスタ'})


def require(value,code):
    if not value:raise StateError(code)


def configuration(env):
    info=json.loads(env.get('GOOGLE_RECEIPT_OWNER_TOKEN_JSON','null'))
    return info.get('receipt_parent_reconciliation') if type(info) is dict else None


def validate_record(record):
    fields={'schema','failed_run','failed_sha','parent_sha256','parent_attempt','native_sha256',
        'manifest_digest','financial_sha256','financial_metadata_sha256','ui_sha256','sources',
        'plan_digest','confirmed_no_business_effects','evidence_reference'}
    require(type(record) is dict and set(record)==fields,'receipt_reconciliation_record_invalid')
    require(record['schema']==SCHEMA and record['confirmed_no_business_effects'] is True
        and type(record['failed_run']) is int and record['failed_run']>0
        and isinstance(record['failed_sha'],str) and re.fullmatch('[a-f0-9]{40}',record['failed_sha'])
        and isinstance(record['parent_attempt'],str) and re.fullmatch('[a-f0-9]{32}',record['parent_attempt']),
        'receipt_reconciliation_record_invalid')
    for key in fields-{'schema','failed_run','failed_sha','parent_attempt','sources','confirmed_no_business_effects'}:
        require(isinstance(record[key],str) and re.fullmatch('[a-f0-9]{64}',record[key]),'receipt_reconciliation_record_invalid')
    require(type(record['sources']) is list and len(record['sources'])==2,'receipt_reconciliation_record_invalid')
    for source in record['sources']:
        require(type(source) is dict and set(source)=={'id','version','sha256Checksum','mimeType','size','parents','owners','trashed'}
            and source['trashed'] is False
            and all(isinstance(source[k],str) for k in ('id','version','sha256Checksum','mimeType','size'))
            and re.fullmatch('[A-Za-z0-9_-]{10,150}',source['id'])
            and re.fullmatch('[a-f0-9]{64}',source['sha256Checksum'])
            and re.fullmatch('[1-9][0-9]*',source['version'])
            and re.fullmatch('[1-9][0-9]*',source['size']) and int(source['size'])<=5*1024*1024
            and source['mimeType'] in {'image/jpeg','image/png','application/pdf'}
            and type(source['parents']) is list and len(source['parents'])==1
            and isinstance(source['parents'][0],str)
            and type(source['owners']) is list and len(source['owners'])==1
            and type(source['owners'][0]) is dict and set(source['owners'][0])=={'emailAddress'}
            and isinstance(source['owners'][0]['emailAddress'],str),'receipt_reconciliation_record_invalid')
    require(len({s['id'] for s in record['sources']})==len({s['sha256Checksum'] for s in record['sources']})==2,
        'receipt_reconciliation_record_invalid')
    require(record['evidence_reference']==digest({k:v for k,v in record.items() if k!='evidence_reference'}),
        'receipt_reconciliation_evidence_changed')
    return record


def proposed_parent(raw,binding,record):
    validate_record(record);require(sha256(raw).hexdigest()==record['parent_sha256'],'receipt_reconciliation_parent_changed')
    parent=validate_ledger(raw,binding);item=parent['sources']['receipts']
    require(item['phase']=='pending' and item['attempt']==record['parent_attempt']
        and item['error']=='source_execution_failed','receipt_reconciliation_parent_changed')
    require(all(r['phase']=='ready' and not r['attempt'] and not r['error'] for k,r in parent['sources'].items() if k!='receipts'),
        'receipt_reconciliation_other_pending')
    class Memory:
        def __init__(self):self.raw=raw
        def read(self):return self.raw
        def write(self,value):self.raw=value
    memory=Memory()
    ProductionLedger(memory,binding).release_after_reconciliation('receipts',
        observed_digest=record['parent_sha256'],evidence_reference=record['evidence_reference'])
    return memory.raw


def reconcile(*,record,parent,binding,native,observe,guard,apply,operator):
    """One immutable archive first, then one exact existing operator release."""
    mark('native');validate_record(record);guard()
    raw=parent.read();proposed=proposed_parent(raw,binding,record)
    require(sha256(native.payload).hexdigest()==record['native_sha256'],'receipt_reconciliation_native_changed')
    require(digest(native.value['manifest'])==record['manifest_digest']
        and 'receipt_hosted_v1' not in native.value
        and all(r.get('phase')=='complete' for r in native.value['records'].values())
        and not any(r.get('status')=='pending' for r in native.value.get('confirmation_items',{}).values()),
        'receipt_reconciliation_native_pending')
    key=digest(record);history=native.value.get(HISTORY,{})
    require(type(history) is dict and key not in history,'receipt_reconciliation_already_started')
    before=observe()
    require(before=={k:record[k] for k in ('financial_sha256','financial_metadata_sha256','ui_sha256','sources')},
        'receipt_reconciliation_snapshot_changed')
    archive=dict(schema=SCHEMA,record_sha256=key,failed_run=record['failed_run'],failed_sha=record['failed_sha'],
        original_parent_exact_b64=base64.b64encode(raw).decode(),expected_parent_after_sha256=sha256(proposed).hexdigest(),
        original_native_sha256=record['native_sha256'],observation=before,operator=operator,
        financial_write_reached=False,automatic_resume=False)
    value=deepcopy(native.value);value[HISTORY]={**history,key:archive}
    require(len(encoded(value))-len(native.payload)<=32768,'receipt_reconciliation_archive_too_large')
    if not apply:
        require(observe()==before and parent.read()==raw and native.transport.read()==native.payload,
            'receipt_reconciliation_snapshot_changed')
        return dict(success=True,mode='preview',parent_write_requests=0,native_archive_write_requests=0,financial_write_requests=0)
    guard();require(parent.read()==raw and observe()==before,'receipt_reconciliation_snapshot_changed')
    # Restrict the existing Drive update capability to the one exact archive.
    from .bank_pending_recovery import ReleaseOnlyTransport
    original_transport=native.transport
    native.transport=ReleaseOnlyTransport(original_transport,sha256(encoded(value)).hexdigest())
    mark('state_install')
    native.save(value) # Existing write/readback; never overwrite any old key/history.
    require(native.value.get(HISTORY,{}).get(key)==archive and native.transport.read()==encoded(value),
        'receipt_reconciliation_archive_unconfirmed')
    guard();require(observe()==before,'receipt_reconciliation_snapshot_changed')
    mark('parent')
    store=ProductionLedger(ReleaseOnlyTransport(parent,sha256(proposed).hexdigest()),binding)
    require(store.payload==raw,'receipt_reconciliation_parent_changed')
    store.release_after_reconciliation('receipts',observed_digest=record['parent_sha256'],evidence_reference=key)
    mark('readback');guard()
    require(parent.read()==proposed and native.transport.read()==encoded(value) and observe()==before,
        'receipt_reconciliation_readback_failed')
    return dict(success=True,mode='reconciled_stop',parent_write_requests=1,native_archive_write_requests=1,
        financial_write_requests=0,old_attempt_archived=True,automatic_resume=False)


def financial_ranges(meta):
    """The exact bounded partitions used by the seven-table observation."""
    props={s['properties']['title']:s['properties'] for s in meta['sheets']}
    require(TABLES<=props.keys(),'receipt_reconciliation_snapshot_changed')
    ranges=[]
    def column(n):
        text=''
        while n:n,r=divmod(n-1,26);text=chr(65+r)+text
        return text
    for title in sorted(TABLES):
        g=props[title]['gridProperties'];width=g['columnCount'];require(1<=width<=112 and 1<=g['rowCount']<=100000,'receipt_reconciliation_read_bound')
        step=49000//width
        for start in range(1,g['rowCount']+1,step):ranges.append(f"'{title}'!A{start}:{column(width)}{min(g['rowCount'],start+step-1)}")
    require(len(ranges)<=100,'receipt_reconciliation_read_bound')
    return ranges


def financial_observation(settings,sheets,*,include_values=False):
    """Existing bounded seven-table values/formulas/metadata, GET-only."""
    meta=sheets.spreadsheets().get(spreadsheetId=settings.spreadsheet_id,
        fields='spreadsheetId,properties,sheets(properties)').execute(num_retries=0)
    ranges=financial_ranges(meta);values={}
    for render in ('FORMULA','UNFORMATTED_VALUE'):
        values[render]=[]
        for offset in range(0,len(ranges),8):
            values[render]+=sheets.spreadsheets().values().batchGet(spreadsheetId=settings.spreadsheet_id,
                ranges=ranges[offset:offset+8],valueRenderOption=render,dateTimeRenderOption='SERIAL_NUMBER').execute(num_retries=0)['valueRanges']
    observation=dict(financial_sha256=digest(values),financial_metadata_sha256=digest(meta))
    return dict(observation,values=values,metadata=meta) if include_values else observation


def observation(settings,env,record,reader,sheets,owner,*,expected_stop=False):
    """Only GETs and the existing read-only owner status RPC."""
    financial=financial_observation(settings,sheets)
    require(financial['financial_metadata_sha256']==record['financial_metadata_sha256'],'receipt_reconciliation_snapshot_changed')
    # The owner review book deliberately need not be shared with the financial
    # service account. Reuse its existing owner transport, GET-only here.
    grid=owner.review_grid();book_metadata=owner.book_metadata();catalog=owner.catalog()
    rows=catalog['valueRanges'][0].get('values',[])
    require(len(rows)>1 and len(rows[1])==7,'receipt_reconciliation_receiver_changed')
    status=owner.registration_status(rows[1][6])
    require(status.get('registration_enabled') is False and status.get('backend_enabled') is False
        and status.get('stopped') is expected_stop,'receipt_reconciliation_receiver_not_off')
    sources=[]
    for source in record['sources']:
        sid=source['id'];require(re.fullmatch('[A-Za-z0-9_-]{10,150}',sid),'receipt_reconciliation_source_changed')
        fields='id,version,sha256Checksum,mimeType,size,parents,trashed,owners(emailAddress)'
        a=reader.files().get(fileId=sid,fields=fields).execute(num_retries=0)
        require(a==source and not a.get('trashed') and 0<int(a['size'])<=5*1024*1024,'receipt_reconciliation_source_changed')
        data=reader.files().get_media(fileId=sid).execute(num_retries=0)
        require(sha256(data).hexdigest()==source['sha256Checksum']
            and reader.files().get(fileId=sid,fields=fields).execute(num_retries=0)==a,'receipt_reconciliation_source_changed')
        sources.append(a)
    return dict(**financial,
        ui_sha256=digest(dict(grid=grid,catalog=catalog,metadata=book_metadata)),sources=sources)


def execution_guard(env,record,github,*,failed_event='workflow_dispatch'):
    """Fresh main/run/concurrency checks inside the existing common lock."""
    from .production_flow import verify_execution_boundary
    require(failed_event in {'workflow_dispatch','schedule'},'receipt_reconciliation_failed_run_changed')
    head=env.get('GITHUB_SHA','');verify_execution_boundary(env,head)
    repository='tmoriuchi1401-source/kakeibo-ai'
    path='.github/workflows/kakeibo-production.yml'
    require(env.get('RUNNER_ENVIRONMENT')=='github-hosted' and env.get('RUNNER_OS')=='Linux'
        and env.get('GITHUB_EVENT_NAME')=='workflow_dispatch' and env.get('GITHUB_RUN_ATTEMPT')=='1'
        and env.get('GITHUB_ACTOR')==env.get('GITHUB_TRIGGERING_ACTOR')==repository.split('/')[0]
        and env.get('WORKFLOW_SHA')==head and env.get('WORKFLOW_REF')==repository+'/'+path+'@refs/heads/main'
        and env.get('KAKEIBO_LEGACY_DISABLED')=='true' and env.get('RUNNER_DEBUG')!='1',
        'receipt_reconciliation_execution_boundary')
    require(github.get('git/ref/heads/main')['object']['sha']==head,'receipt_reconciliation_main_changed')
    current=github.get('actions/runs/'+env['GITHUB_RUN_ID'])
    require(current['head_sha']==head and current['path']==path and current['run_attempt']==1
        and current['event']=='workflow_dispatch' and current['status']=='in_progress'
        and current['actor']['login']==current['triggering_actor']['login']==repository.split('/')[0],
        'receipt_reconciliation_run_changed')
    failed=github.get('actions/runs/'+str(record['failed_run']))
    require(failed['head_sha']==record['failed_sha'] and failed['path']==path and failed['run_attempt']==1
        and failed['event']==failed_event and failed['status']=='completed' and failed['conclusion']=='failure',
        'receipt_reconciliation_failed_run_changed')
    for status in ('in_progress','queued','waiting','pending','requested'):
        query='actions/runs?status='+status+'&per_page=100'
        runs=github.get(query)
        # Search counts can lag the returned page. Reobserve only an incomplete
        # inventory, never a visible competitor or a failed HTTP request.
        def shaped(value):
            return (type(value)is dict and type(value.get('total_count'))is int and value['total_count']>=0
                and type(value.get('workflow_runs'))is list)
        if shaped(runs) and runs['total_count']!=len(runs['workflow_runs']):
            require(all(str(r['id'])==env['GITHUB_RUN_ID'] or r['path']=='.github/workflows/synthetic-tests.yml'
                for r in runs['workflow_runs']),'receipt_reconciliation_competing_run')
            runs=github.get(query)
        require(shaped(runs) and runs['total_count']==len(runs['workflow_runs'])<=100,
            'receipt_reconciliation_inventory_incomplete')
        require(all(str(r['id'])==env['GITHUB_RUN_ID'] or r['path']=='.github/workflows/synthetic-tests.yml'
                for r in runs['workflow_runs']),'receipt_reconciliation_competing_run')


def historical_review_folder(record,manifest):
    """Fixed original ownership, independent of today's ordinary intake inbox.

    This grants only the existing read-only observer. Normal receipt intake
    keeps its current-inbox binding and every existing authority/STOP guard.
    """
    validate_record(record)
    folder=manifest.get('folder_id');owner=manifest.get('owner_email')
    require(digest(manifest)==record['manifest_digest'] and isinstance(folder,str)
        and re.fullmatch('[A-Za-z0-9_-]{10,150}',folder)
        and isinstance(owner,str) and owner
        and all(s['parents']==[folder] and s['owners']==[{'emailAddress':owner}] for s in record['sources']),
        'receipt_reconciliation_original_folder_changed')
    return folder


def run_from_environment(env,*,apply):
    """Keep operator failures observable without publishing raw exceptions."""
    mark('context')
    try:return _run_from_environment(env,apply=apply)
    except Exception as error:
        from .receipt_execution_diagnostics import failure
        print(json.dumps(dict(success=False,error='receipt_parent_reconciliation_stopped',
            receipt_diagnostic=failure(error),partial_or_unknown=True,automatic_retry=False,financial_write_requests=0),sort_keys=True))
        raise SystemExit(1) from None


def _run_from_environment(env,*,apply):
    """Receipt-confirmation operator branch; no source rerun or financial client."""
    selected=configuration(env)
    from . import receipt_stopped_parent_recovery as stopped_preflight
    if type(selected)is dict and selected.get('schema') in (stopped_preflight.SCHEMA,stopped_preflight.CHAIN_SCHEMA):
        return stopped_preflight.run_from_environment(env,apply=apply)
    from . import receipt_capacity_receiver_resume as receiver_resume
    if type(selected)is dict and selected.get('schema')==receiver_resume.SCHEMA:
        return receiver_resume.run_from_environment(env,apply=apply)
    from . import receipt_pdf_intake_recovery as pdf_intake
    if type(selected) is dict and selected.get('schema')in {pdf_intake.SCHEMA,pdf_intake.OBSERVED}:
        return pdf_intake.run_from_environment(env,apply=apply)
    from . import receipt_pdf_analysis_recovery as pdf_analysis
    if type(selected) is dict and selected.get('schema')in {pdf_analysis.SCHEMA,pdf_analysis.ZERO,pdf_analysis.METADATA_PROGRESS,pdf_analysis.INTAKE_PROGRESS}:
        return pdf_analysis.run_from_environment(env,apply=apply)
    from . import receipt_posted_completion as posted_completion
    if type(selected) is dict and selected.get('schema')in {posted_completion.SCHEMA,posted_completion.DELIVERED,posted_completion.ORDINARY}:
        return posted_completion.run_from_environment(env,apply=apply)
    from . import receipt_analyzed_recovery as analyzed_recovery
    if type(selected) is dict and selected.get('schema')in {analyzed_recovery.SCHEMA,analyzed_recovery.UNWRITTEN}:
        return analyzed_recovery.run_from_environment(env,apply=apply)
    from . import receipt_existing_parent_recovery as existing_recovery
    if type(selected) is dict and selected.get('schema')in {existing_recovery.SCHEMA,existing_recovery.FENCED}:
        return existing_recovery.run_from_environment(env,apply=apply)
    from . import review_parent_reconciliation as review_recovery
    if type(selected) is dict and selected.get('schema')==review_recovery.SCHEMA:
        return review_recovery.run_from_environment(env,apply=apply)
    record=validate_record(selected)
    from .aupay_card_window_preview import GitHub
    from .receipt_purpose_owner import review_only_configuration
    from .receipt_confirmation_production import open_context
    from .receipt_hosted_review import open_registration_observer
    from .google_clients import drive_service,read_only_drive_service,read_only_sheets_service
    from .drive_run_state import DriveStateTransport,StateBinding
    from .receipt_reimport_production import ReimportStore
    plan=review_only_configuration(env)
    require(plan is not None and plan['digest']==record['plan_digest'],'receipt_reconciliation_plan_changed')
    require({(s['id'],s['sha256Checksum'],s['version'],s['mimeType']) for s in record['sources']}==
        {(e['source']['source_id'],e['source']['sha256'],e['source']['version'],e['source']['mime_type']) for e in plan['entries']},
        'receipt_reconciliation_original_plan_changed')
    github=GitHub(env)
    def guard():execution_guard(env,record,github)
    guard()
    settings,native,_,_=open_context(env,False) # Existing ACL/manifest verification; no writable Sheets service.
    reader=read_only_drive_service();sheets=read_only_sheets_service()
    mark('owner')
    owner=open_registration_observer(env,native.value['manifest'],settings.spreadsheet_id,
        historical_review_folder(record,native.value['manifest']))
    binding=StateBinding('production_run',settings.spreadsheet_id,env['KAKEIBO_STATE_FOLDER_ID'],env['KAKEIBO_RUN_LEDGER_FILE_ID'])
    readonly_parent=DriveStateTransport(reader,binding)
    proposed_parent(readonly_parent.read(),binding,record)
    if apply:
        writer=drive_service() # Used only behind exact-payload capabilities below.
        native=ReimportStore(DriveStateTransport(writer,native.transport.binding),native.expected_digest,settings.spreadsheet_id)
        parent=DriveStateTransport(writer,binding)
    else:parent=readonly_parent
    return reconcile(record=record,parent=parent,binding=binding,native=native,
        observe=lambda:observation(settings,env,record,reader,sheets,owner),guard=guard,apply=apply,
        operator=dict(run_id=int(env['GITHUB_RUN_ID']),sha=env['GITHUB_SHA'],attempt=1))
