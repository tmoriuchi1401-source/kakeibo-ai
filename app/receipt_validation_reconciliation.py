"""Explicit proof-bound completion of a claimed, ZERO-WRITE manual validation.

The normal owner still rejects every started request. This operator cannot
claim again, remint a nonce, clear existing STOP, invoke AI/financial writers or
release a parent ledger. Its fixed private record requires separate approval.
"""
from copy import deepcopy
from hashlib import sha256
import json,re

from .drive_run_state import StateError
from .page_receipt_model import digest
from .receipt_reimport_production import encoded
from . import receipt_review_purposes as p
from .receipt_execution_diagnostics import mark

SCHEMA='receipt-validation-reconciliation-v1'
HISTORY='receipt_validation_reconciliation_history'

def require(value):
    if not value:raise StateError('receipt_validation_reconciliation_changed')

def configuration(env):
    info=json.loads(env.get('GOOGLE_RECEIPT_OWNER_TOKEN_JSON','null'))
    return info.get('review_validation_reconciliation') if type(info) is dict else None

def validate_record(record):
    from .receipt_purpose_owner import check_request
    fields={'schema','failed_run','native_file_id','native_sha256','parent_sha256','financial_sha256','financial_metadata_sha256',
        'ui_sha256','sources','entry','before_request','original_row','claimed_row','result','evidence_reference'}
    require(type(record) is dict and set(record)==fields and record['schema']==SCHEMA
        and type(record['evidence_reference']) is str and 1<=len(record['evidence_reference'])<=1000)
    require(all(type(record[k]) is str and re.fullmatch('[a-f0-9]{64}',record[k]) for k in
        ('native_sha256','parent_sha256','financial_sha256','financial_metadata_sha256','ui_sha256')))
    require(type(record['native_file_id']) is str and re.fullmatch('[A-Za-z0-9_-]{10,150}',record['native_file_id']))
    failed=record['failed_run'];require(type(failed) is dict and set(failed)=={'id','sha','attempt'}
        and type(failed['id']) is int and failed['id']>0 and type(failed['attempt']) is int and failed['attempt']==1
        and type(failed['sha']) is str and re.fullmatch('[a-f0-9]{40}',failed['sha']))
    entry=p.check_case(record['entry']);require(entry['kind']=='legacy_manual' and not entry['hold_reason'])
    old,claimed=record['original_row'],record['claimed_row'];rid=entry['request_id']
    for row in (old,claimed):
        require(type(row) is list and len(row)==10 and all(type(x) is str and len(x)<=40000 for x in row)
            and row[:5]==[rid,entry['case_id'],entry['source']['source_id'],entry['source']['version'],entry['source']['sha256']]
            and re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z',row[9]))
    snapshot=json.loads(old[5]);p.validate_snapshot(snapshot,entry)
    require(snapshot['inputs']['kind']=='一般（非医療）' and digest(snapshot)==old[6]
        and old[:7]==claimed[:7] and old[7:9]==['受付済み',''] and claimed[7:9]==['検証中',''])
    before=record['before_request'];check_request(before,rid)
    require(before['state']=='started' and before['phase']=='registration' and before['case_id']==entry['case_id']
        and before['entry_digest']==digest(entry) and before['native_ref']==entry['native_ref'] and before['snapshot_digest']==old[6])
    result=dict(request_id=rid,snapshot_digest=old[6],purpose=entry['purpose'],state='検証済み・未記帳',
        issues=[],posting_authority=False,financial_write_count=0)
    require(record['result']==result and type(record['result']['financial_write_count']) is int
        and type(record['sources']) is list and 1<=len(record['sources'])<=2)
    sources=[s for s in record['sources'] if s.get('id')==entry['source']['source_id']]
    require(len(sources)==1 and sources[0]['version']==entry['source']['version']
        and sources[0]['sha256Checksum']==entry['source']['sha256'] and sources[0]['trashed'] is False
        and len(encoded(record))<=60000)
    return record

def preflight(native,record):
    """A separate typed operator boundary; ordinary UNKNOWN handling stays exact."""
    from .receipt_hosted import KEY
    validate_record(record);require(sha256(native.payload).hexdigest()==record['native_sha256']
        and native.transport.binding.file_id==record['native_file_id'])
    state=native.value[KEY];rid=record['entry']['request_id']
    require(set(state)=={'schema','enabled','financial_write_enabled','records','requests','stopped','review_only_plan'}
        and state['schema']==KEY and state['enabled'] is True and state['financial_write_enabled'] is False and state['stopped'] is False
        and state['records']=={} and state['requests'].get(rid)==record['before_request']
        and all(r.get('state')!='started' for key,r in state['requests'].items() if key!=rid)
        and record['entry'] in state['review_only_plan']['entries'] and digest(record) not in native.value.get(HISTORY,{})
        and all(x.get('phase')=='complete' for x in native.value.get(HISTORY,{}).values()))
    from .receipt_purpose_owner import check_request,check_review_only_plan
    check_review_only_plan(state['review_only_plan'])
    require({s['id'] for s in record['sources']}=={e['source']['source_id'] for e in state['review_only_plan']['entries']})
    for key,request in state['requests'].items():check_request(request,key)
    return state

def prepare_scan(env):
    """GET-only operator preflight in the existing parent, no credential relay.

    The confirmation/medical child intentionally strips owner credentials and
    retains its ordinary UNKNOWN guard. Only the typed exact operator can
    produce this existing runner-local empty scan. The receipt owner child
    repeats authority/preimage checks before any effect.
    """
    from .receipt_source_operation import selected_configuration as source_config,prepare_scan as source_scan
    if source_config(env) is not None:return source_scan(env)
    from .receipt_review_column_cutover import selected_configuration as column_config,prepare_scan as column_scan
    if column_config(env) is not None:return column_scan(env)
    record=configuration(env)
    if record is None:return None
    validate_record(record)
    require(record['parent_sha256']==env.get('RECEIPT_REVIEW_ONLY_PARENT_SHA256')
        and env.get('RECEIPT_SCAN_PLAN') and env.get('RECEIPT_HOSTED_REVIEW_BINDING'))
    from .receipt_confirmation_production import open_context
    _,native,_,_=open_context(env,False);preflight(native,record)
    from pathlib import Path
    path=Path(env['RECEIPT_SCAN_PLAN'])
    path.write_text(json.dumps(dict(sources=[],multipage_sources=[],hosted_receipts=True,review_only=True)),encoding='utf-8')
    path.chmod(0o600)
    return dict(found=0,written=0,medical_pending=0,medical_detected=0,blocked=0,review_rows=0)

def reconcile(native,record,*,guard,observe,validate,port,apply):
    from .receipt_hosted import KEY,ReceiptOwner
    mark('native');preflight(native,record);guard()
    expected={k:record[k] for k in ('financial_sha256','financial_metadata_sha256','ui_sha256','sources')}
    require(observe(False)==expected and validate()==record['result']);guard()
    require(observe(False)==expected)
    if not apply:return dict(found=1,written=0,needs_review=1,unchanged=0,failure=0)
    key=digest(record);value=deepcopy(native.value)
    value.setdefault(HISTORY,{})[key]=dict(phase='started',record=deepcopy(record))
    require(len(encoded(value))+len(encoded(record['claimed_row']))+1024<=1000000)
    mark('state_install');guard();native.save(value)
    mark('owner');answer=port.reconcile_validation('apply',record,native.transport.binding.file_id,sha256(encoded(value)).hexdigest())
    require(type(answer) is dict and set(answer)=={'record_digest','request_id','row','financial_write_count'}
        and answer['record_digest']==key and answer['request_id']==record['entry']['request_id'] and answer['financial_write_count']==0)
    row=answer['row'];require(type(row) is list and len(row)==10 and row[:7]==record['claimed_row'][:7]
        and row[7]=='検証済み・未記帳' and json.loads(row[8])==record['result']
        and re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z',row[9]))
    actual=observe(True);require({k:v for k,v in actual.items() if k!='ui_sha256'}=={k:v for k,v in expected.items() if k!='ui_sha256'})
    require(validate()==record['result']);guard()
    value=deepcopy(native.value);request=value[KEY]['requests'][record['entry']['request_id']]
    require(request==record['before_request']);request.update(state='complete',result=deepcopy(record['result']))
    value[HISTORY][key].update(phase='complete',finished_row=deepcopy(row))
    mark('readback');native.save(value);ReceiptOwner(native).read();guard()
    require(port.reconcile_validation('finish',record,native.transport.binding.file_id,sha256(encoded(value)).hexdigest())==
        dict(record_digest=key,request_id=record['entry']['request_id'],verified=True,financial_write_count=0))
    actual=observe(False);require({k:v for k,v in actual.items() if k!='ui_sha256'}=={k:v for k,v in expected.items() if k!='ui_sha256'});guard()
    return dict(found=1,written=0,needs_review=1,unchanged=0,failure=0)

def run_from_environment(settings,env):
    from .receipt_hosted import production_authority,pdf_source_unowned
    from .receipt_hosted_writer import ReviewOnlyReceiptAuthority
    from .receipt_confirmation_production import open_context
    from .receipt_hosted_review import open_registration_observer,_open_port
    from .receipt_purpose_owner import open_services,review_only_configuration
    from .google_clients import read_only_drive_service,read_only_sheets_service
    from .receipt_parent_recovery import observation
    record=validate_record(configuration(env))
    require(env.get('GITHUB_EVENT_NAME')=='workflow_dispatch' and env.get('GITHUB_RUN_ATTEMPT')=='1'
        and env.get('GITHUB_ACTOR')==env.get('GITHUB_TRIGGERING_ACTOR')==env.get('GITHUB_REPOSITORY','').split('/')[0]
        and env.get('RUNNER_DEBUG')!='1')
    authority=production_authority(settings,env);require(type(authority) is ReviewOnlyReceiptAuthority)
    def guard():
        authority.check();require(sha256(authority.ledger.transport.read()).hexdigest()==record['parent_sha256'])
    guard();_,native,_,verify=open_context(env,True);preflight(native,record)
    manifest=native.value['manifest'];folder=manifest['folder_id'];entry=record['entry']
    require(review_only_configuration(env)==native.value['receipt_hosted_v1']['review_only_plan']
        and all(s['parents']==[folder] and s['owners']==[{'emailAddress':manifest['owner_email']}] for s in record['sources']))
    observer=open_registration_observer(env,manifest,settings.spreadsheet_id,folder);port,_=_open_port(env,manifest,settings.spreadsheet_id,folder)
    services=open_services(settings,native,verify,env)
    def validate():
        require(pdf_source_unowned(settings,env,entry['source']) is True)
        result=services.validate(json.loads(record['original_row'][5]),entry);services.observe(entry)
        require(result['state']=='検証済み・未記帳' and result['issues']==[]
            and type(result['financial_write_count']) is int and result['financial_write_count']==0)
        return dict(record['result'])
    reader=read_only_drive_service();sheets=read_only_sheets_service()
    return reconcile(native,record,guard=guard,observe=lambda stopped:observation(settings,env,record,reader,sheets,observer,expected_stop=stopped),
        validate=validate,port=port,apply=True)
