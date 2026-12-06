"""Exact no-effect existing-review failure: archive then release, never replay.

Reuses the receipt-confirmation operator, common concurrency, owner settings,
native v2 store and exact-payload transport. Requires a separate owner approval.
"""
import base64,json,re
from copy import deepcopy
from hashlib import sha256

from .drive_run_state import StateError,StateBinding,DriveStateTransport
from .page_receipt_model import digest
from .production_ledger import ProductionLedger,validate_ledger
from .receipt_reimport_production import encoded,ReimportStore
from .receipt_parent_recovery import require,configuration,execution_guard,financial_observation

SCHEMA='receipt-existing-review-parent-reconciliation-v1'
HISTORY='receipt_existing_review_parent_reconciliation_history'
OBSERVATIONS=('financial_sha256','financial_metadata_sha256','ui_sha256','sources_sha256','manual_sha256')


def validate_record(record):
    fields={'schema','failed_run','failed_sha','parent_sha256','parent_attempt','native_sha256','manifest_digest',
        'initial_parent_exact_b64','failure_evidence_sha256','evidence_reference','case_count',*OBSERVATIONS}
    require(type(record) is dict and set(record)==fields and record['schema']==SCHEMA,'receipt_existing_recovery_record_invalid')
    require(type(record['failed_run']) is int and record['failed_run']>0 and type(record['case_count']) is int and 1<=record['case_count']<=1000
        and type(record['failed_sha']) is str and re.fullmatch('[a-f0-9]{40}',record['failed_sha'])
        and type(record['parent_attempt']) is str and re.fullmatch('[a-f0-9]{32}',record['parent_attempt']),'receipt_existing_recovery_record_invalid')
    for key in fields-{'schema','failed_run','failed_sha','parent_attempt','initial_parent_exact_b64','case_count'}:
        require(type(record[key]) is str and re.fullmatch('[a-f0-9]{64}',record[key]),'receipt_existing_recovery_record_invalid')
    try:
        require(type(record['initial_parent_exact_b64']) is str and len(record['initial_parent_exact_b64'])<=88000,'receipt_existing_recovery_record_invalid')
        base64.b64decode(record['initial_parent_exact_b64'],validate=True)
    except ValueError:raise StateError('receipt_existing_recovery_record_invalid') from None
    require(record['evidence_reference']==digest({k:v for k,v in record.items() if k!='evidence_reference'}),'receipt_existing_recovery_evidence_changed')
    return record


def proposed_parent(raw,binding,record):
    validate_record(record);require(sha256(raw).hexdigest()==record['parent_sha256'],'receipt_existing_recovery_parent_changed')
    current=validate_ledger(raw,binding);initial=validate_ledger(base64.b64decode(record['initial_parent_exact_b64']),binding)
    expected=deepcopy(initial);expected['generation']+=2
    before=initial['sources']['receipts']
    require(before['phase']=='ready' and not before['attempt'] and not before['error']
        and all(v['phase']=='ready' and not v['attempt'] and not v['error'] for v in initial['sources'].values()),'receipt_existing_recovery_parent_changed')
    expected['sources']['receipts'].update(phase='pending',attempt=record['parent_attempt'],error='source_execution_failed')
    require(current==expected,'receipt_existing_recovery_parent_changed')
    class Memory:
        def __init__(self):self.raw=raw
        def read(self):return self.raw
        def write(self,value):self.raw=value
    memory=Memory()
    ProductionLedger(memory,binding).release_after_reconciliation('receipts',observed_digest=record['parent_sha256'],evidence_reference=record['evidence_reference'])
    return memory.raw


def preflight(native,record):
    from .receipt_hosted import ReceiptOwner
    from .receipt_normal_scope import completed
    validate_record(record)
    require(sha256(native.payload).hexdigest()==record['native_sha256'] and digest(native.value['manifest'])==record['manifest_digest']
        and native.storage_enabled,'receipt_existing_recovery_native_changed')
    completed(native.value);state=ReceiptOwner(native).read()
    require(not state['financial_write_enabled'] and not state['stopped'] and 'review_only_plan' not in state
        and not any(r['state']=='started' or r.get('posting',{}).get('phase','complete')!='complete' for r in state['requests'].values())
        and not any(r['state'] not in {'posted','review','held','validated_unposted'} for r in state['records'].values()),'receipt_existing_recovery_unresolved')
    require(HISTORY not in native.value or digest(record) not in native.value[HISTORY],'receipt_existing_recovery_already_archived')


def reconcile(*,record,parent,binding,native,observe,guard,apply,operator):
    from .receipt_storage import encode_root
    from .bank_pending_recovery import ReleaseOnlyTransport
    guard();preflight(native,record);raw=parent.read();proposed=proposed_parent(raw,binding,record)
    before=observe();require(before=={k:record[k] for k in OBSERVATIONS},'receipt_existing_recovery_snapshot_changed')
    key=digest(record);archive=dict(schema=SCHEMA,record=deepcopy(record),original_parent_exact_b64=base64.b64encode(raw).decode(),
        expected_parent_after_sha256=sha256(proposed).hexdigest(),operator=operator,financial_write_reached=False,automatic_resume=False)
    value=deepcopy(native.value);value.setdefault(HISTORY,{})[key]=archive
    wire=encoded(encode_root(value))
    if not apply:
        require(observe()==before and parent.read()==raw and native.transport.read()==native.payload,'receipt_existing_recovery_snapshot_changed')
        return dict(success=True,mode='preview',parent_write_requests=0,native_archive_write_requests=0,financial_write_requests=0)
    guard();require(parent.read()==raw and native.transport.read()==native.payload and observe()==before,'receipt_existing_recovery_snapshot_changed')
    native.transport=ReleaseOnlyTransport(native.transport,sha256(wire).hexdigest());native.save(value)
    require(native.transport.read()==wire and native.value[HISTORY][key]==archive,'receipt_existing_recovery_archive_unknown')
    guard();require(observe()==before,'receipt_existing_recovery_snapshot_changed')
    ledger=ProductionLedger(ReleaseOnlyTransport(parent,sha256(proposed).hexdigest()),binding)
    require(ledger.payload==raw,'receipt_existing_recovery_parent_changed')
    ledger.release_after_reconciliation('receipts',observed_digest=record['parent_sha256'],evidence_reference=key)
    guard();require(parent.read()==proposed and native.transport.read()==wire and observe()==before,'receipt_existing_recovery_readback_failed')
    return dict(success=True,mode='reconciled_stop',parent_write_requests=1,native_archive_write_requests=1,financial_write_requests=0,
        old_attempt_archived=True,automatic_resume=False)


def observe(settings,sheets,owner,port,native,record):
    from .receipt_review_column_cutover import read_grid,original_metadata
    from .receipt_normal_scope import completed
    full=financial_observation(settings,sheets);catalog=owner.catalog();book,grid=read_grid(owner)
    entries=[json.loads(r[4]) for r in catalog['valueRanges'][0]['values'][1:]]
    require(len(entries)==record['case_count'] and port.pending()==[],'receipt_existing_recovery_receiver_changed')
    status=port.status();normal=port.normal_scope_status();archive=completed(native.value)
    binding={k:v for k,v in archive['config']['after_binding'].items() if k!='deployment_id'}
    require(status['binding']==normal['binding']==binding and status['enabled'] is True and status['stopped'] is False
        and status['processing_count']==0 and status['financial_write_count']==0 and normal['registration_enabled'] is True
        and normal['backend_enabled'] is True and normal['stopped'] is False,'receipt_existing_recovery_receiver_changed')
    sources={e['source']['source_id']:e['source'] for e in entries if e.get('source')}
    fixed={e['source']['source_id']:e['source'] for e in archive['legacy_plan']['entries']}
    originals=original_metadata(port,sources,fixed,archive['config']['before_binding']['folder_id'],native.value['manifest']['owner_email'])
    manual=sheets.spreadsheets().values().get(spreadsheetId=settings.spreadsheet_id,range="'_手入力受付'!A1:F1000",valueRenderOption='UNFORMATTED_VALUE').execute(num_retries=0).get('values',[])
    require(owner.catalog()==catalog,'receipt_existing_recovery_receiver_changed')
    return dict(**full,ui_sha256=digest(dict(book=book,grid=grid,catalog=catalog,status=status,normal_status=normal)),
        sources_sha256=digest(originals),manual_sha256=digest(manual))


def run_from_environment(env,*,apply):
    record=validate_record(configuration(env))
    require(env.get('MANUAL_SCOPE')=='receipt_confirmation' and env.get('MANUAL_MODE')==('apply' if apply else 'preview'),
        'receipt_existing_recovery_scope_required')
    info=json.loads(env.get('GOOGLE_RECEIPT_OWNER_TOKEN_JSON','null'))
    require(type(info) is dict and not any(k.startswith('review_') and k!='review_shared_sources' for k in info),
        'receipt_existing_recovery_competing_configuration')
    from .aupay_card_window_preview import GitHub
    from .receipt_confirmation_production import open_context
    from .receipt_purpose_owner import review_source_folder
    from .receipt_hosted_review import open_registration_observer,_open_port
    from .google_clients import read_only_drive_service,read_only_sheets_service,drive_service
    github=GitHub(env);guard=lambda:execution_guard(env,record,github)
    guard();settings,native,_,_=open_context(env,False);preflight(native,record)
    folder=review_source_folder(settings,native,env);owner=open_registration_observer(env,native.value['manifest'],settings.spreadsheet_id,folder)
    port,_=_open_port(env,native.value['manifest'],settings.spreadsheet_id,folder)
    binding=StateBinding('production_run',settings.spreadsheet_id,env['KAKEIBO_STATE_FOLDER_ID'],env['KAKEIBO_RUN_LEDGER_FILE_ID'])
    parent=DriveStateTransport(read_only_drive_service(),binding);proposed_parent(parent.read(),binding,record)
    if apply:
        writer=drive_service();parent=DriveStateTransport(writer,binding)
        native=ReimportStore(DriveStateTransport(writer,native.transport.binding),native.expected_digest,settings.spreadsheet_id)
    sheets=read_only_sheets_service()
    return reconcile(record=record,parent=parent,binding=binding,native=native,
        observe=lambda:observe(settings,sheets,owner,port,native,record),guard=guard,apply=apply,
        operator=dict(run_id=int(env['GITHUB_RUN_ID']),sha=env['GITHUB_SHA'],attempt=1))
