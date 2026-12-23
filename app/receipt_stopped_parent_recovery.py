"""Stopped, zero-business-effect preflight reconciliation; no receiver resume.

Use the existing owner/operator, immutable archive and exact parent release.
Ordinary guards remain unchanged. The private evidence packet must be approved
separately; observing or completing capacity controls supplies no such approval.
"""
import base64,json,re
from copy import deepcopy
from hashlib import sha256
from types import SimpleNamespace
from .drive_run_state import StateError
from .page_receipt_model import digest
from .receipt_parent_recovery import execution_guard,configuration,financial_observation
from .production_ledger import ProductionLedger,validate_ledger
from .receipt_storage import metadata_wire,MAX_TEXT_UNITS

SCHEMA='receipt-stopped-preflight-parent-reconciliation-v1'
HISTORY='receipt_stopped_preflight_parent_history'
OBS=('financial_sha256','financial_metadata_sha256','ui_sha256','registry_sha256','sources_sha256','receiver_sha256')


def require(value):
    if not value:raise StateError('receipt_stopped_parent_reconciliation_changed')


def checked(record):
    fields={'schema','approval_reference','mode','dispatch_floor','failed_run','failed_sha','failed_event','failure_boundary',
        'confirmed_no_business_effects','failure_evidence_sha256','parent_sha256','parent_attempt',
        'initial_parent_exact_b64','native_file_id','native_sha256','manifest_digest',
        'capacity_record_digest','capacity_operation_digest','case_count','evidence_reference',*OBS}
    require(type(record)is dict and set(record)==fields and record['schema']==SCHEMA
        and record['confirmed_no_business_effects']is True
        and record['failure_boundary']=='native_preflight_before_business_effects'
        and record['failed_event']in {'schedule','workflow_dispatch'}
        and record['mode']in {'preview','apply'}and type(record['dispatch_floor'])is int and record['dispatch_floor']>=0
        and type(record['approval_reference'])is str and 1<=len(record['approval_reference'])<=500
        and type(record['failed_run'])is int and record['failed_run']>0
        and type(record['case_count'])is int and 1<=record['case_count']<=511)
    excluded={'schema','approval_reference','mode','dispatch_floor','failed_run','failed_sha','failed_event','failure_boundary',
        'confirmed_no_business_effects','parent_attempt','initial_parent_exact_b64','native_file_id','case_count'}
    require(all(type(record[k])is str and re.fullmatch('[a-f0-9]{64}',record[k])for k in fields-excluded))
    require(type(record['failed_sha'])is str and re.fullmatch('[a-f0-9]{40}',record['failed_sha'])
        and type(record['parent_attempt'])is str and re.fullmatch('[a-f0-9]{32}',record['parent_attempt'])
        and type(record['native_file_id'])is str and re.fullmatch('[A-Za-z0-9_-]{10,150}',record['native_file_id']))
    require(type(record['initial_parent_exact_b64'])is str and len(record['initial_parent_exact_b64'])<=88000)
    try:raw=base64.b64decode(record['initial_parent_exact_b64'],validate=True)
    except ValueError:raise StateError('receipt_stopped_parent_reconciliation_changed')from None
    require(len(raw)<=65536 and record['evidence_reference']==digest({k:v for k,v in record.items()if k!='evidence_reference'}))
    return deepcopy(record)


def parent_proposal(raw,binding,record):
    record=checked(record);require(sha256(raw).hexdigest()==record['parent_sha256'])
    value=validate_ledger(raw,binding);initial=validate_ledger(base64.b64decode(record['initial_parent_exact_b64']),binding)
    require(all(v['phase']=='ready'and not v['attempt']and not v['error']for v in initial['sources'].values()))
    expected=deepcopy(initial['sources']['receipts']);expected.update(phase='pending',attempt=record['parent_attempt'],error='source_execution_failed')
    require(value['sources']['receipts']==expected)
    changed=0
    for source,item in value['sources'].items():
        if source=='receipts':continue
        old=initial['sources'][source]
        require(item['phase']=='ready'and not item['attempt']and not item['error'])
        require({k for k in item if item[k]!=old[k]}<={'last_success','counts','duration_seconds'})
        changed+=item!=old
    # Each source is executed at most once by the existing orchestrator. Pin
    # the actual unrelated completions; never discard or auto-refresh them.
    require(value['generation']==initial['generation']+2*(changed+1))
    class Memory:
        def __init__(self):self.raw=raw
        def read(self):return self.raw
        def write(self,value):self.raw=value
    memory=Memory();ProductionLedger(memory,binding).release_after_reconciliation('receipts',
        observed_digest=record['parent_sha256'],evidence_reference=record['evidence_reference'])
    return memory.raw


def preflight(native,record):
    from . import receipt_review_capacity_cutover as capacity,receipt_capacity_derived_steps as steps
    from .receipt_hosted import ReceiptOwner,BUSY
    record=checked(record)
    require(native.storage_enabled and native.transport.binding.file_id==record['native_file_id']
        and sha256(native.payload).hexdigest()==record['native_sha256']
        and digest(native.value['manifest'])==record['manifest_digest'])
    operation=native.value[capacity.HISTORY][record['capacity_record_digest']]
    require(digest(operation)==record['capacity_operation_digest']and operation['phase']=='verified'
        and digest(operation['config'])==record['capacity_record_digest'])
    verified=steps.guard_record(operation,complete=False)
    require(verified['readback'].get('verified')is True and operation['readback']==verified['readback']
        and type(operation['cases'])is int and operation['cases']==record['case_count'])
    # Validate every unrelated native fence with the same ordinary owner. Only
    # this fully verified paused UI lifecycle is projected in memory. Actual
    # Root phase/flags remain unchanged and no financial authority is issued.
    projected=deepcopy(native.value);op=projected[capacity.HISTORY][record['capacity_record_digest']]
    op['phase']='complete';op['derived_steps']['phase']='complete'
    state=ReceiptOwner(SimpleNamespace(value=projected),financial_apply=False).read()
    require(state['financial_write_enabled']is False and state['stopped']is False and 'review_only_plan'not in state)
    require(not any(r['state']in BUSY for r in state['records'].values())
        and not any(r['state']=='started'for r in state['requests'].values()))
    return operation


def original_view(native,record):
    """Read back a saved archive by reconstructing its exact preceding wire."""
    archive=native.value.get(HISTORY,{}).get(record['evidence_reference'])
    if archive is None:return native
    require(type(archive)is dict and set(archive)=={'schema','record','original_parent_exact_b64',
        'expected_parent_after_sha256','operator','history_previously_present','financial_write_reached','automatic_resume'}
        and archive['schema']==SCHEMA and archive['record']==record and archive['financial_write_reached']is False
        and archive['automatic_resume']is False and type(archive['history_previously_present'])is bool)
    operator_check(archive['operator'])
    prior=deepcopy(native.value);prior[HISTORY].pop(record['evidence_reference'])
    if not archive['history_previously_present']:require(not prior[HISTORY]);prior.pop(HISTORY)
    return SimpleNamespace(value=prior,payload=metadata_wire(prior,native.payload),
        storage_enabled=native.storage_enabled,transport=native.transport)


def operator_check(operator):
    require(type(operator)is dict and set(operator)=={'run_id','sha','attempt'}and type(operator['run_id'])is int
        and operator['run_id']>0 and type(operator['attempt'])is int and operator['attempt']==1
        and type(operator['sha'])is str and re.fullmatch('[a-f0-9]{40}',operator['sha']))


def single_dispatch(env,record,github):
    """A replay fence, not authentication: the existing owner guard is required.

    Bind this exact private packet to the sole new manual production dispatch
    after its captured floor. A fresh manual run cannot repeat an unanswered
    archive write even when its postimage is not yet visible.
    """
    rows=github.get('actions/workflows/kakeibo-production.yml/runs?event=workflow_dispatch&per_page=100')
    require(type(rows)is dict and type(rows.get('workflow_runs'))is list and type(rows.get('total_count'))is int
        and 0<=len(rows['workflow_runs'])<=min(100,rows['total_count']))
    runs=rows['workflow_runs'];floor=record['dispatch_floor']
    require(all(type(r)is dict and type(r.get('id'))is int and r['id']>0 for r in runs)
        and len({r['id']for r in runs})==len(runs))
    require(rows['total_count']==len(runs)or bool(runs)and min(r['id']for r in runs)<=floor)
    newer=[r for r in runs if r['id']>floor]
    require(len(newer)==1 and str(newer[0]['id'])==env.get('GITHUB_RUN_ID')
        and newer[0]['event']=='workflow_dispatch'and newer[0]['head_sha']==env.get('GITHUB_SHA')
        and type(newer[0]['run_attempt'])is int and newer[0]['run_attempt']==1)


def reconcile(*,record,native,parent,binding,observe,guard,apply,operator,before_send=None):
    from .bank_pending_recovery import ReleaseOnlyTransport
    record=checked(record);require(type(apply)is bool and record['mode']==('apply'if apply else'preview'));operator_check(operator);guard()
    key=record['evidence_reference'];history=native.value.get(HISTORY,{})
    require(type(history)is dict)
    existing=history.get(key)
    if existing is None:
        preflight(native,record);raw=parent.read();proposed=parent_proposal(raw,binding,record)
        archive=dict(schema=SCHEMA,record=record,original_parent_exact_b64=base64.b64encode(raw).decode(),
            expected_parent_after_sha256=sha256(proposed).hexdigest(),operator=deepcopy(operator),
            history_previously_present=HISTORY in native.value,financial_write_reached=False,automatic_resume=False)
        replacement=deepcopy(native.value);replacement.setdefault(HISTORY,{})[key]=archive
        wire=metadata_wire(replacement,native.payload)
        require(len(wire.decode('utf8').encode('utf-16-le'))//2<=MAX_TEXT_UNITS and len(wire)-len(native.payload)<=65536)
    else:
        preflight(original_view(native,record),record)
        raw=base64.b64decode(existing['original_parent_exact_b64'],validate=True);proposed=parent_proposal(raw,binding,record)
        require(sha256(proposed).hexdigest()==existing['expected_parent_after_sha256'])
        # A successful repeat is read-only. Archive-only or unknown parent
        # delivery is held; this endpoint never resends an uncertain release.
        require(parent.read()==proposed)
        replacement=native.value;wire=native.payload
    expected={k:record[k]for k in OBS};require(observe()==expected);guard()
    require(native.transport.read()==native.payload and parent.read()==(proposed if existing else raw)and observe()==expected)
    if existing is not None or not apply:
        return dict(success=True,mode='verified_read_only'if existing else'preview',parent_write_requests=0,
            native_archive_write_requests=0,financial_write_requests=0,AI_requests=0,receiver_stopped=True,automatic_resume=False)
    require(callable(before_send));before_send()
    from .receipt_posted_completion import root_write_transport
    native.transport=root_write_transport(native.transport,wire)
    native.save(replacement,preserve_hosted=True)
    require(native.payload==wire and native.transport.read()==wire and native.value[HISTORY][key]==archive)
    guard();require(observe()==expected and parent.read()==raw and native.transport.read()==wire);before_send()
    ledger=ProductionLedger(ReleaseOnlyTransport(parent,sha256(proposed).hexdigest()),binding)
    require(ledger.payload==raw)
    ledger.release_after_reconciliation('receipts',observed_digest=record['parent_sha256'],evidence_reference=record['evidence_reference'])
    guard();require(parent.read()==proposed and native.transport.read()==wire and observe()==expected)
    return dict(success=True,mode='reconciled_stopped_preflight',parent_write_requests=1,native_archive_write_requests=1,
        financial_write_requests=0,AI_requests=0,receiver_stopped=True,old_attempt_archived=True,automatic_resume=False)


def run_from_environment(env,*,apply):
    from .receipt_confirmation_production import open_context
    from .receipt_purpose_owner import review_source_folder
    from .receipt_hosted_review import open_registration_observer,_open_port
    from .receipt_review_capacity_restore import archive_plan
    from . import receipt_review_capacity_cutover as capacity,receipt_review_column_cutover as columns
    from .google_clients import read_only_drive_service,read_only_sheets_service,drive_service
    from .drive_run_state import StateBinding,DriveStateTransport
    from .receipt_reimport_production import ReimportStore
    from .pdf_intake_production import open_ownership_registry
    from .receipt_source_identity import FIELDS,observation
    from .aupay_card_window_preview import GitHub
    record=checked(configuration(env));require(env.get('MANUAL_SCOPE')=='receipt_confirmation'
        and env.get('MANUAL_MODE')==record['mode']==('apply'if apply else'preview'))
    github=GitHub(env);guard=lambda:execution_guard(env,record,github,failed_event=record['failed_event']);guard()
    settings,native,_,_=open_context(env,False);operation=preflight(original_view(native,record),record)
    folder=review_source_folder(settings,native,env);owner=open_registration_observer(env,native.value['manifest'],settings.spreadsheet_id,folder)
    port,_=_open_port(env,native.value['manifest'],settings.spreadsheet_id,folder)
    config=operation['config'];archive=capacity.backup.load(config['backup'],owner=native.value['manifest']['owner_email'],
        account=native.value['manifest']['sa_email'],folder=env['KAKEIBO_STATE_FOLDER_ID'])
    plan=archive_plan(archive,settings.spreadsheet_id);capacity.check_plan(plan,archive,config)
    binding=StateBinding('production_run',settings.spreadsheet_id,env['KAKEIBO_STATE_FOLDER_ID'],env['KAKEIBO_RUN_LEDGER_FILE_ID'])
    parent=DriveStateTransport(read_only_drive_service(),binding);sheets=read_only_sheets_service()
    def observe():
        before=owner.catalog();entries=[json.loads(row[4])for row in before['valueRanges'][0].get('values',[])[1:]]
        require(len(entries)==record['case_count'])
        status=owner.registration_status(entries[0]['request_id'])
        require(status['stopped']is True and status['registration_enabled']is False and status['backend_enabled']is False)
        proof=capacity.independent_readback(owner,plan,False,True);require(proof==operation['readback'])
        book,grid=columns.read_grid(owner);metadata={}
        for sid in sorted({e['source']['source_id']for e in entries if e.get('source')}):
            response=port.session.get('https://www.googleapis.com/drive/v3/files/'+sid,params=dict(fields=FIELDS),timeout=35,allow_redirects=False)
            require(response.status_code==200);metadata[sid]=observation(response.json())
        require(owner.catalog()==before)
        return dict(financial_observation(settings,sheets),registry_sha256=digest(open_ownership_registry(env,settings).load()),
            ui_sha256=digest(dict(book=book,grid=grid,catalog=before)),sources_sha256=digest(metadata),receiver_sha256=digest(status))
    if apply:
        writer=drive_service();parent=DriveStateTransport(writer,binding)
        native=ReimportStore(DriveStateTransport(writer,native.transport.binding),native.expected_digest,settings.spreadsheet_id)
    return reconcile(record=record,native=native,parent=parent,binding=binding,observe=observe,guard=guard,apply=apply,
        operator=dict(run_id=int(env['GITHUB_RUN_ID']),sha=env['GITHUB_SHA'],attempt=1),
        before_send=lambda:single_dispatch(env,record,github))
