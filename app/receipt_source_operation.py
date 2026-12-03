"""Existing Cloud/owner/lock path for fixed source metadata and native preview.

No financial Apply, original bytes/actions, new resource/authentication or retry.
The temporary installation config is separate from enabling bounded migration.
"""
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import json,re

from .drive_run_state import StateError
from .page_receipt_model import digest
from .receipt_reimport_production import encoded
from . import receipt_shared_sources as s

SCHEMA='receipt-native-source-operation-v1'
HISTORY='receipt_native_source_installation_history'
OBSERVATIONS={'financial_sha256','financial_metadata_sha256','ui_sha256','other_sheets_sha256','originals_sha256','script_peer_sha256'}


def require(value):
    if not value:raise StateError('receipt_native_source_operation_changed')


def pointer(value):
    require(type(value) is dict and set(value)=={'schema','native_file_id','digest'} and value['schema']==s.KEY
        and type(value['native_file_id']) is str and re.fullmatch('[A-Za-z0-9_-]{10,150}',value['native_file_id'])
        and type(value['digest']) is str and re.fullmatch('[a-f0-9]{64}',value['digest']))
    return value


def configuration(env):
    try:info=json.loads(env.get('GOOGLE_RECEIPT_OWNER_TOKEN_JSON','null'))
    except (ValueError,TypeError):raise StateError('receipt_native_source_operation_changed') from None
    if type(info) is not dict:return None
    install=info.get('review_source_binding_installation');migrate=info.get('review_shared_source_migration',False)
    require(type(migrate) is bool)
    if install is None:return dict(mode='migrate',pointer=pointer(info.get('review_shared_sources'))) if migrate else None
    require(not migrate and 'review_shared_sources' not in info and not any(k in info for k in (
        'review_column_cutover','review_column_restore','review_manual_posting','review_validation_reconciliation','review_draft_reconciliation')))
    require(type(install) is dict and set(install)=={'schema','native_file_id','review_spreadsheet_id','plan','approval_reference'}
        and install['schema']==SCHEMA and all(type(install[k]) is str and re.fullmatch('[A-Za-z0-9_-]{10,150}',install[k])
            for k in ('native_file_id','review_spreadsheet_id'))
        and type(install['approval_reference']) is str and 1<=len(install['approval_reference'])<=1000)
    plan=install['plan'];require(type(plan) is dict)
    s.validate_plan(plan,plan.get('actor_email'),plan.get('service_account_email'))
    require(len(plan.get('owned_bindings',[]))==4 and len(encoded(install))<50000)
    return dict(mode='install',record=deepcopy(install))


def selected_configuration(env):
    if (env.get('GITHUB_EVENT_NAME')!='workflow_dispatch' or env.get('MANUAL_SCOPE')!='drive_receipts'
            or env.get('MANUAL_MODE') not in {'preview','apply'}):return None
    return configuration(env)


def execution_request(env):
    require(env.get('GITHUB_EVENT_NAME')=='workflow_dispatch' and env.get('GITHUB_RUN_ATTEMPT')=='1'
        and env.get('GITHUB_ACTOR')==env.get('GITHUB_TRIGGERING_ACTOR')==env.get('GITHUB_REPOSITORY','').split('/')[0]
        and env.get('MANUAL_SCOPE')=='drive_receipts' and env.get('MANUAL_MODE') in {'preview','apply'}
        and env.get('RUNNER_DEBUG')!='1' and env.get('RECEIPT_HOSTED_REVIEW_BINDING'))


def guard_history(root):
    records=root.get(HISTORY,{})
    require(type(records) is dict)
    for key,record in records.items():
        if (type(key) is not str or not re.fullmatch('[a-f0-9]{64}',key) or type(record) is not dict
                or record.get('schema')!=SCHEMA or record.get('operation_id')!=key or record.get('phase')!='complete'
                or type(record.get('completion')) is not dict or record['completion'].get('verified') is not True):
            raise StateError('receipt_hosted_unknown_no_retry')
        try:
            require(set(record)=={'schema','operation_id','plan_digest','native_file_id','review_spreadsheet_id','phase','started','completion'})
            started=record['started'];done=record['completion'];plan=root[s.KEY]
            require(set(started)=={'before_native_sha256','observations','approval_reference'}
                and set(done)=={'verified','pointer','installed_native_sha256'}
                and set(started['observations'])==OBSERVATIONS
                and all(type(v) is str and re.fullmatch('[a-f0-9]{64}',v) for v in
                    [started['before_native_sha256'],done['installed_native_sha256'],*started['observations'].values()])
                and pointer(done['pointer'])==dict(schema=s.KEY,native_file_id=record['native_file_id'],digest=record['plan_digest'])
                and plan['digest']==record['plan_digest']
                and digest(dict(schema=SCHEMA,native_file_id=record['native_file_id'],review_spreadsheet_id=record['review_spreadsheet_id'],
                    plan=plan,approval_reference=started['approval_reference']))==key)
        except (KeyError,TypeError,StateError):raise StateError('receipt_hosted_unknown_no_retry') from None


def preflight(native,config):
    from .receipt_hosted import ReceiptOwner
    state=ReceiptOwner(native).read();require(state['financial_write_enabled'] is False)
    if config['mode']=='install':
        record=config['record'];plan=record['plan']
        require(native.transport.binding.file_id==record['native_file_id'] and native.spreadsheet_id!=record['review_spreadsheet_id']
            and native.value['manifest']['owner_email']==plan['actor_email'] and s.KEY not in native.value and not native.value.get(HISTORY))
    else:
        ref=pointer(config['pointer']);plan=native.value.get(s.KEY)
        require(native.transport.binding.file_id==ref['native_file_id'] and type(plan) is dict and plan.get('digest')==ref['digest'])
        s.validate_plan(plan,native.value['manifest']['owner_email'],plan.get('service_account_email'))
    return plan


def prepare_scan(env):
    config=selected_configuration(env)
    if config is None:return None
    execution_request(env);require(env.get('RECEIPT_REVIEW_ONLY_PARENT_SHA256') and env.get('RECEIPT_SCAN_PLAN'))
    from .receipt_confirmation_production import open_context
    _,native,_,_=open_context(env,False);preflight(native,config)
    path=Path(env['RECEIPT_SCAN_PLAN'])
    path.write_text(json.dumps(dict(sources=[],multipage_sources=[],hosted_receipts=True,review_only=True,source_operation=SCHEMA)),encoding='utf-8');path.chmod(0o600)
    return dict(found=0,written=0,medical_pending=0,medical_detected=0,blocked=0,review_rows=0)


def proposed_services(settings,native,env,plan,port):
    from .google_clients import read_only_drive_service,read_only_sheets_service
    from .sheets import SheetsDB
    from .receipt_hosted_writer import ReadOnlyFinancialDB
    from .receipt_confirmation import ReceiptConfirmation
    from .receipt_intake_review import IntakeReviews
    from .receipt_pdf_review import open_reviews
    from .receipt_purpose_owner import NativePurposeServices
    reader=read_only_drive_service()
    def identities():
        reply=port.session.get('https://www.googleapis.com/drive/v3/about',params=dict(fields='user(emailAddress)'),timeout=30,allow_redirects=False)
        require(reply.status_code==200)
        return dict(actor_email=reply.json()['user']['emailAddress'],service_account_email=reader.about().get(fields='user(emailAddress)').execute(num_retries=0)['user']['emailAddress'])
    def owner(sid):
        reply=port.session.get('https://www.googleapis.com/drive/v3/files/'+sid,params=dict(fields=s.FIELDS),timeout=30,allow_redirects=False)
        require(reply.status_code==200);return reply.json()
    sa=lambda sid:reader.files().get(fileId=sid,fields=s.FIELDS).execute(num_retries=0)
    bound=s.SharedSourceBindings(read_installed=lambda:deepcopy(plan),expected_digest=plan['digest'],actor_email=plan['actor_email'],service_account_email=plan['service_account_email'],
        read_identities=identities,owner_metadata=owner,sa_metadata=sa,native_file_id=native.transport.binding.file_id)
    def denied(*_):raise StateError('receipt_native_source_original_bytes_forbidden')
    legacy=ReceiptConfirmation(native,ReadOnlyFinancialDB(SheetsDB(settings.spreadsheet_id,service=read_only_sheets_service())),denied)
    pdf=open_reviews(env,settings);pdf.shared_sources=bound
    return NativePurposeServices(medical=legacy,intake=IntakeReviews(legacy,shared_sources=bound),pdf=pdf,sources=bound),bound


def check_status(status):
    from .receipt_review_layout import supported_status
    require(supported_status(status) and status.get('source_binding_operator',{}).get('schema')==SCHEMA
        and status['source_binding_operator'].get('peer_properties_sha256')
        and status.get('processing_count')==0)


def preview_entries(services,bound):
    from .receipt_native_migration import inventory,make_entry
    from .receipt_review_layout import expand,to_column,from_column
    from .receipt_review_purposes import make_row
    rows=inventory(services,bound);entries=[]
    for row in rows:
        entry=make_entry(services,bound,row);services.observe(entry)
        logical=expand(make_row(entry),entry);require(from_column(to_column(logical,entry),entry)==logical)
        entries.append(entry)
    return entries


def operate(native,config,review,authority,services,bound,observe,*,apply):
    """Single metadata installation or GET-only preview; never retries a send."""
    from .receipt_hosted import ReceiptOwner
    from .receipt_execution_diagnostics import mark
    plan=preflight(native,config);authority.check();mark('owner');before_status=review.status();check_status(before_status)
    require(type(bound) is s.SharedSourceBindings and bound._plan()==plan and bound.native_file_id==native.transport.binding.file_id)
    if config['mode']=='install':
        require(before_status['source_binding_operator'].get('pointer') is None
            and before_status.get('binding',{}).get('spreadsheet_id')==config['record']['review_spreadsheet_id'])
    else:require(before_status['source_binding_operator'].get('pointer')==config['pointer'])
    before_raw=native.payload;before_value=deepcopy(native.value);mark('native');entries=preview_entries(services,bound)
    before=observe();require(set(before)==OBSERVATIONS and all(type(v) is str and re.fullmatch('[a-f0-9]{64}',v) for v in before.values()))
    require(native.transport.read()==before_raw)
    if not apply:
        require(observe()==before and native.transport.read()==before_raw and review.status()==before_status)
        return dict(found=len(entries),written=0,needs_review=sum(bool(e['hold_reason']) for e in entries),source_bindings_verified=len(s.all_bindings(plan)),native_cases=len(entries))
    require(config['mode']=='install')
    record=config['record'];operation_id=digest(record)
    history=dict(schema=SCHEMA,operation_id=operation_id,plan_digest=plan['digest'],native_file_id=record['native_file_id'],review_spreadsheet_id=record['review_spreadsheet_id'],phase='started',
        started=dict(before_native_sha256=sha256(before_raw).hexdigest(),observations=before,approval_reference=record['approval_reference']))
    value=deepcopy(before_value);value[s.KEY]=deepcopy(plan);value[HISTORY]={operation_id:history}
    require(len(encoded(value))<=1000000);authority.check();mark('state_install');native.save(value)
    installed_raw=native.payload;mark('owner')
    reply=review.install_source_bindings(operation_id,record['native_file_id'],sha256(installed_raw).hexdigest())
    expected=pointer(dict(schema=s.KEY,native_file_id=record['native_file_id'],digest=plan['digest']))
    require(reply==dict(schema=SCHEMA,operation_id=operation_id,pointer=expected,financial_write_count=0))
    mark('readback');after_status=review.status();check_status(after_status)
    require(after_status['source_binding_operator']['pointer']==expected
        and after_status['source_binding_operator']['peer_properties_sha256']==before_status['source_binding_operator']['peer_properties_sha256']
        and all(after_status.get(k)==before_status.get(k) for k in ('binding','enabled','stopped','case_count','request_count','processing_count','financial_write_count'))
        and observe()==before and native.transport.read()==installed_raw)
    authority.check();final=deepcopy(native.value);completed=final[HISTORY][operation_id]
    completed['phase']='complete';completed['completion']=dict(verified=True,pointer=expected,installed_native_sha256=sha256(installed_raw).hexdigest())
    native.save(final);ReceiptOwner(native).read()
    require({k:v for k,v in native.value.items() if k not in {s.KEY,HISTORY}}==before_value)
    return dict(found=len(entries),written=0,needs_review=0,source_bindings_installed=1,financial_write_count=0)


def run_from_environment(settings,env,*,apply):
    from .receipt_hosted import production_authority
    from .receipt_hosted_writer import ReviewOnlyReceiptAuthority
    from .receipt_confirmation_production import open_context
    from .receipt_hosted_review import _open_port,open_registration_observer
    from .receipt_purpose_owner import review_source_folder,review_only_configuration
    from .receipt_parent_recovery import financial_observation
    from .google_clients import read_only_sheets_service
    config=selected_configuration(env);require(config is not None);execution_request(env)
    require(type(apply) is bool and apply==(env['MANUAL_MODE']=='apply'))
    authority=production_authority(settings,env);require(type(authority) is ReviewOnlyReceiptAuthority);authority.check()
    _,native,_,_=open_context(env,apply);plan=preflight(native,config)
    require(review_only_configuration(env)==native.value['receipt_hosted_v1']['review_only_plan'])
    folder=review_source_folder(settings,native,env);port,binding=_open_port(env,native.value['manifest'],settings.spreadsheet_id,folder)
    observer=open_registration_observer(env,native.value['manifest'],settings.spreadsheet_id,folder)
    status=port.status();check_status(status)
    require(status.get('binding')=={k:binding[k] for k in ('script_id','owner_email','spreadsheet_id','folder_id')})
    services,bound=proposed_services(settings,native,env,plan,port);sheets=read_only_sheets_service()
    def observe():
        originals={}
        require(bound.read_identities()==dict(actor_email=bound.actor_email,service_account_email=bound.service_account_email))
        for b in s.all_bindings(plan):
            sid=b['metadata']['id'];owner=s.metadata(bound.owner_metadata(sid));sa=s.metadata(bound.sa_metadata(sid))
            require(owner==sa==b['metadata']);originals[sid]=owner
        grid=observer._get('',dict(ranges=["'確認'"],fields='spreadsheetId,sheets(properties,protectedRanges,data(startRow,startColumn,columnMetadata,rowMetadata,rowData(values(userEnteredValue,userEnteredFormat,dataValidation,note))))'))
        status=port.status();check_status(status)
        book=observer.book_metadata()
        return dict(financial_observation(settings,sheets),ui_sha256=digest(dict(grid=grid,catalog=observer.catalog())),
            other_sheets_sha256=digest([sheet for sheet in book['sheets'] if sheet['properties']['title']!='確認']),
            originals_sha256=digest(originals),script_peer_sha256=status['source_binding_operator']['peer_properties_sha256'])
    if config['mode']=='migrate' and apply:
        require(bound.stage_enabled is False)  # Proposed readers carry no staging authority.
        from .receipt_hosted import open_pipeline
        from .receipt_pipeline import ReceiptPipeline
        from .receipt_hosted_writer import ReadOnlyFinancialDB
        from .sheets import SheetsDB
        runtime=open_pipeline(settings,ReceiptPipeline(ReadOnlyFinancialDB(SheetsDB(settings.spreadsheet_id,service=sheets)),None),[],env)
        from .receipt_native_migration import stage_bound
        def current_ui():
            from .receipt_review_layout import fields
            value=observer._get('/values:batchGet',dict(ranges=["'確認'"],valueRenderOption='FORMULA',dateTimeRenderOption='SERIAL_NUMBER'))
            rows=value['valueRanges'][0].get('values',[]);require(rows and rows[0] and rows[0][0]=='案件ID')
            column=lambda c:[rows[r][c] if r<len(rows) and c<len(rows[r]) else '' for r in range(len(fields()))]
            keys=[(c,k) for c,k in enumerate(rows[0]) if c>0 and k];require(len({k for _,k in keys})==len(keys))
            return column(0),{key:column(c) for c,key in keys}
        before=observe();labels,old_cases=current_ui();before_value=deepcopy(native.value)
        actual=runtime.purpose_services._get('sources');require(type(actual) is s.SharedSourceBindings and actual.stage_enabled)
        count=stage_bound(runtime,actual)
        after=observe();new_labels,new_cases=current_ui()
        require({k:v for k,v in after.items() if k!='ui_sha256'}=={k:v for k,v in before.items() if k!='ui_sha256'}
            and labels==new_labels and all(new_cases.get(k)==v for k,v in old_cases.items())
            and len(new_cases)==len(old_cases)+count)
        from .receipt_reimport_production import ReimportStore
        fresh=ReimportStore(native.transport,native.expected_digest,native.spreadsheet_id)
        require({k:v for k,v in fresh.value.items() if k!='receipt_hosted_v1'}=={k:v for k,v in before_value.items() if k!='receipt_hosted_v1'}
            and {k:v for k,v in fresh.value['receipt_hosted_v1'].items() if k!='requests'}=={k:v for k,v in before_value['receipt_hosted_v1'].items() if k!='requests'}
            and all(fresh.value['receipt_hosted_v1']['requests'].get(k)==v for k,v in before_value['receipt_hosted_v1']['requests'].items()))
        return dict(found=count,written=0,needs_review=count,review=0)
    return operate(native,config,port,authority,services,bound,observe,apply=apply)
