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
from . import receipt_parent_bank_chain as bank_chain

SCHEMA='receipt-stopped-preflight-parent-reconciliation-v2'
CHAIN_SCHEMA='receipt-stopped-preflight-parent-reconciliation-v3'
HISTORY='receipt_stopped_preflight_parent_history'
OBS=('financial_sha256','financial_metadata_sha256','ui_sha256','registry_sha256','sources_sha256','receiver_sha256')


def require(value):
    if not value:raise StateError('receipt_stopped_parent_reconciliation_changed')


def checked(record):
    fields={'schema','approval_reference','mode','dispatch_floor','failed_run','failed_sha','failed_event','failure_boundary',
        'confirmed_no_business_effects','failure_evidence_sha256','parent_sha256','parent_attempt',
        'initial_parent_exact_b64','native_file_id','native_sha256','manifest_digest',
        'capacity_record_digest','capacity_operation_digest','case_count','evidence_reference',
        'paused_record_digest','resumption_count','parent_binding',*OBS}
    require(type(record)is dict and record.get('schema') in (SCHEMA,CHAIN_SCHEMA))
    if record['schema']==CHAIN_SCHEMA:
        fields.add('bank_chain')
    require(set(record)==fields
        and record['confirmed_no_business_effects']is True
        and record['failure_boundary']=='native_preflight_before_business_effects'
        and type(record['failed_event'])is str and record['failed_event']in {'schedule','workflow_dispatch'}
        and type(record['mode'])is str and record['mode']in {'preview','apply'}and type(record['dispatch_floor'])is int and record['dispatch_floor']>=0
        and type(record['approval_reference'])is str and 1<=len(record['approval_reference'])<=500
        and type(record['failed_run'])is int and record['failed_run']>0
        and type(record['case_count'])is int and 1<=record['case_count']<=511
        and type(record['resumption_count'])is int and 0<=record['resumption_count']<=64)
    excluded={'schema','approval_reference','mode','dispatch_floor','failed_run','failed_sha','failed_event','failure_boundary',
        'confirmed_no_business_effects','parent_attempt','initial_parent_exact_b64','native_file_id','case_count',
        'resumption_count','parent_binding','bank_chain'}
    require(all(type(record[k])is str and re.fullmatch('[a-f0-9]{64}',record[k])for k in fields-excluded))
    require(type(record['failed_sha'])is str and re.fullmatch('[a-f0-9]{40}',record['failed_sha'])
        and type(record['parent_attempt'])is str and re.fullmatch('[a-f0-9]{32}',record['parent_attempt'])
        and type(record['native_file_id'])is str and re.fullmatch('[A-Za-z0-9_-]{10,150}',record['native_file_id']))
    require(type(record['initial_parent_exact_b64'])is str and len(record['initial_parent_exact_b64'])<=88000)
    try:raw=base64.b64decode(record['initial_parent_exact_b64'],validate=True)
    except ValueError:raise StateError('receipt_stopped_parent_reconciliation_changed')from None
    require(len(raw)<=65536 and record['evidence_reference']==digest({k:v for k,v in record.items()if k!='evidence_reference'}))
    parent_binding(record)
    return deepcopy(record)


def parent_binding(record):
    from .drive_run_state import StateBinding
    value=record['parent_binding']
    require(type(value)is dict and set(value)=={'spreadsheet_id','folder_id','file_id'}
        and all(type(v)is str and re.fullmatch('[A-Za-z0-9_-]{10,150}',v)for v in value.values())
        and value['file_id']not in {value['spreadsheet_id'],record['native_file_id']})
    return StateBinding('production_run',**value)


def parent_proposal(raw,binding,record):
    record=checked(record);require(sha256(raw).hexdigest()==record['parent_sha256'])
    require(binding==parent_binding(record))
    chain=record.get('bank_chain')
    anchor=raw if chain is None else bank_chain.anchor(chain)
    verify_failed_boundary(anchor,binding,record)
    if chain is not None:
        bank_chain.verify_chain(chain,raw,binding)
    class Memory:
        def __init__(self):self.raw=raw
        def read(self):return self.raw
        def write(self,value):self.raw=value
    memory=Memory();ProductionLedger(memory,binding).release_after_reconciliation('receipts',
        observed_digest=record['parent_sha256'],evidence_reference=record['evidence_reference'])
    return memory.raw


def verify_failed_boundary(raw,binding,record):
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


def preflight(native,record):
    from . import receipt_review_capacity_cutover as capacity,receipt_capacity_derived_steps as steps
    from .receipt_hosted import ReceiptOwner,BUSY
    record=checked(record)
    require(native.storage_enabled and native.transport.binding.file_id==record['native_file_id']
        and sha256(native.payload).hexdigest()==record['native_sha256']
        and digest(native.value['manifest'])==record['manifest_digest'])
    # Read-only reconciliation must reproduce precise preceding physical
    # bytes, rather than silently canonicalizing a differently encoded Root.
    require(metadata_wire(native.value,native.payload)==native.payload)
    operation=native.value[capacity.HISTORY][record['capacity_record_digest']]
    require(digest(operation)==record['capacity_operation_digest']and operation['phase']=='verified'
        and digest(operation['config'])==record['capacity_record_digest'])
    verified=steps.guard_record(operation,complete=False)
    require(verified['readback'].get('verified')is True and operation['readback']==verified['readback']
        and type(operation['cases'])is int and operation['cases']==record['case_count'])
    from . import receipt_capacity_financial_pause as pause
    paused=native.value.get(pause.KEY,{}).get(record['paused_record_digest'])
    require(type(paused)is dict and paused.get('phase')=='paused'
        and digest(paused['record'])==record['paused_record_digest']
        and paused['record']['capacity_configuration']==operation['config']
        and paused['record']['native_file_id']==record['native_file_id']
        and len(verified['resumptions'])==record['resumption_count']
        and native.spreadsheet_id==record['parent_binding']['spreadsheet_id'])
    pause.checked(paused['record'])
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
    archive_checked(archive,record)
    prior=deepcopy(native.value);prior[HISTORY].pop(record['evidence_reference'])
    if not archive['history_previously_present']:require(not prior[HISTORY]);prior.pop(HISTORY)
    return SimpleNamespace(value=prior,payload=metadata_wire(prior,native.payload),
        storage_enabled=native.storage_enabled,transport=native.transport,spreadsheet_id=native.spreadsheet_id)


def archive_checked(archive,record):
    record=checked(record)
    require(type(archive)is dict and set(archive)=={'schema','record','original_parent_exact_b64',
        'expected_parent_after_sha256','operator','history_previously_present','financial_write_reached','automatic_resume'}
        and archive['schema']==record['schema'] and archive['record']==record and archive['financial_write_reached']is False
        and archive['automatic_resume']is False and type(archive['history_previously_present'])is bool)
    operator_check(archive['operator'])
    require(type(archive['original_parent_exact_b64'])is str and len(archive['original_parent_exact_b64'])<=88000)
    try:raw=base64.b64decode(archive['original_parent_exact_b64'],validate=True)
    except ValueError:raise StateError('receipt_stopped_parent_reconciliation_changed')from None
    proposed=parent_proposal(raw,parent_binding(record),record)
    require(sha256(proposed).hexdigest()==archive['expected_parent_after_sha256'])
    return archive


def capacity_restore_comparison(value,root,paused):
    """Exclude only this verified archive in the existing comparison copy.

    The financial pause still reconstructs and compares its complete original
    Root. Actual archive bytes are retained in the live Root. This helper is
    not receiver resume, financial authority or a parent-delivery observation.
    """
    from . import receipt_review_capacity_cutover as capacity,receipt_capacity_derived_steps as steps
    history=root.get(HISTORY,{})
    require(type(history)is dict and len(history)<=64)
    matches=[]
    for key,archive in history.items():
        require(type(archive)is dict and type(archive.get('record'))is dict)
        record=checked(archive['record']);require(key==record['evidence_reference'])
        archive_checked(archive,record)
        if record['paused_record_digest']==digest(paused['record']):matches.append((key,archive,record))
    require(len(matches)<=1)
    if not matches:return value
    key,archive,record=matches[0];config=paused['record']['capacity_configuration'];ckey=digest(config)
    require(record['capacity_record_digest']==ckey and record['manifest_digest']==digest(root['manifest'])
        and record['native_file_id']==paused['record']['native_file_id']
        and record['parent_binding']['spreadsheet_id']==root['manifest']['spreadsheet_id']
        and root['receipt_hosted_v1']['financial_write_enabled']is False)
    operation=root[capacity.HISTORY][ckey];current=steps.guard_record(operation,complete=True)
    require(record['resumption_count']<=len(current['resumptions']))
    before=deepcopy(operation);before['phase']='verified';before['derived_steps']['phase']='running'
    before['derived_steps']['resumptions']=before['derived_steps']['resumptions'][:record['resumption_count']]
    require(digest(before)==record['capacity_operation_digest'])
    require(value.get(HISTORY)==history)
    value=deepcopy(value)
    value[HISTORY].pop(key)
    if not archive['history_previously_present']:
        require(not value[HISTORY]);value.pop(HISTORY)
    return value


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


def reconcile(*,record,native,parent,binding,observe,guard,apply,operator,before_send=None,verify_bank_runs=None):
    from .bank_pending_recovery import ReleaseOnlyTransport
    record=checked(record);require(type(apply)is bool and record['mode']==('apply'if apply else'preview'));operator_check(operator);guard()
    key=record['evidence_reference'];history=native.value.get(HISTORY,{})
    require(type(history)is dict)
    existing=history.get(key)
    if existing is None:
        preflight(native,record);raw=parent.read();proposed=parent_proposal(raw,binding,record)
        if 'bank_chain' in record:
            require(callable(verify_bank_runs))
            verify_bank_runs(record['bank_chain'],binding)
        archive=dict(schema=record['schema'],record=record,original_parent_exact_b64=base64.b64encode(raw).decode(),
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
    require(parent.read()==raw and native.transport.read()==native.payload)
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


def catalog_entries(catalog,plan,case_count):
    """Preserve complete catalog history; count planned case columns."""
    require(type(case_count)is int and len(plan['cases'])==case_count
        and type(catalog)is dict and type(catalog.get('valueRanges'))is list and len(catalog['valueRanges'])>=2
        and catalog['valueRanges'][0].get('values',[])==plan['catalog_rows']
        and catalog['valueRanges'][1].get('values',[])==plan['request_rows'])
    return [json.loads(row[4])for row in plan['catalog_rows'][1:]]


def open_observation(env,settings,native,operation,case_count,*,keep_stopped):
    """Existing owner/SA readers and backup, shared by metadata operators."""
    from .receipt_purpose_owner import review_source_folder
    from .receipt_hosted_review import open_registration_observer,_open_port
    from .receipt_review_capacity_restore import archive_plan
    from . import receipt_review_capacity_cutover as capacity,receipt_review_column_cutover as columns
    from .google_clients import read_only_sheets_service
    from .pdf_intake_production import open_ownership_registry
    from .receipt_source_identity import HISTORICAL_MAINTENANCE_FIELDS,historical_maintenance_observation
    folder=review_source_folder(settings,native,env);owner=open_registration_observer(env,native.value['manifest'],settings.spreadsheet_id,folder)
    port,binding=_open_port(env,native.value['manifest'],settings.spreadsheet_id,folder)
    config=operation['config'];archive=capacity.backup.load(config['backup'],owner=native.value['manifest']['owner_email'],
        account=native.value['manifest']['sa_email'],folder=env['KAKEIBO_STATE_FOLDER_ID'])
    require(binding['spreadsheet_id']==config['spreadsheet_id'])
    plan=archive_plan(archive,config['spreadsheet_id']);capacity.check_plan(plan,archive,config)
    require(len(plan['cases'])==case_count and plan['cases'])
    probe=plan['cases'][0]['entry']['request_id'];sheets=read_only_sheets_service()
    def receiver():return owner.registration_status(probe)
    def observe():
        before=owner.catalog();entries=catalog_entries(before,plan,case_count);status=receiver()
        require(all(type(status.get(k))is bool for k in ('stopped','registration_enabled','backend_enabled'))
            and status['registration_enabled']is status['backend_enabled'])
        if keep_stopped:require(status['stopped']and not status['registration_enabled']and not status['backend_enabled'])
        proof=capacity.independent_readback(owner,plan,status['registration_enabled'],status['stopped'])
        require(proof==operation['readback'])
        book,grid=columns.read_grid(owner);metadata={};sources={}
        for entry in entries:
            source=entry.get('source')
            if source:sources.setdefault(source['source_id'],[]).append(source)
        for sid,catalog_sources in sorted(sources.items()):
            response=port.session.get('https://www.googleapis.com/drive/v3/files/'+sid,
                params=dict(fields=HISTORICAL_MAINTENANCE_FIELDS),timeout=35,allow_redirects=False)
            require(response.status_code==200)
            current=historical_maintenance_observation(response.json(),
                owner_email=native.value['manifest']['owner_email'],catalog_sources=catalog_sources)
            require(current['id']==sid);metadata[sid]=current
        require(owner.catalog()==before)
        return dict(financial_observation(settings,sheets),registry_sha256=digest(open_ownership_registry(env,settings).load()),
            ui_sha256=digest(dict(book=book,grid=grid,catalog=before)),sources_sha256=digest(metadata),receiver_sha256=digest(status))
    return dict(owner=owner,port=port,plan=plan,observe=observe,receiver=receiver,
        load_backup=lambda ref:capacity.backup.load(ref,owner=native.value['manifest']['owner_email'],
            account=native.value['manifest']['sa_email'],folder=env['KAKEIBO_STATE_FOLDER_ID']),
        verify=lambda p,on,stop:capacity.independent_readback(owner,p,on,stop))


def run_from_environment(env,*,apply):
    from .receipt_confirmation_production import open_context
    from .google_clients import read_only_drive_service,drive_service
    from .drive_run_state import StateBinding,DriveStateTransport
    from .receipt_reimport_production import ReimportStore
    from .aupay_card_window_preview import GitHub
    record=checked(configuration(env));require(env.get('MANUAL_SCOPE')=='receipt_confirmation'
        and env.get('MANUAL_MODE')==record['mode']==('apply'if apply else'preview'))
    github=GitHub(env);guard=lambda:execution_guard(env,record,github,failed_event=record['failed_event']);guard()
    settings,native,_,_=open_context(env,False);operation=preflight(original_view(native,record),record)
    view=open_observation(env,settings,native,operation,record['case_count'],keep_stopped=True)
    binding=StateBinding('production_run',settings.spreadsheet_id,env['KAKEIBO_STATE_FOLDER_ID'],env['KAKEIBO_RUN_LEDGER_FILE_ID'])
    parent=DriveStateTransport(read_only_drive_service(),binding)
    if apply:
        writer=drive_service();parent=DriveStateTransport(writer,binding)
        native=ReimportStore(DriveStateTransport(writer,native.transport.binding),native.expected_digest,settings.spreadsheet_id)
    return reconcile(record=record,native=native,parent=parent,binding=binding,observe=view['observe'],guard=guard,apply=apply,
        operator=dict(run_id=int(env['GITHUB_RUN_ID']),sha=env['GITHUB_SHA'],attempt=1),
        before_send=lambda:single_dispatch(env,record,github),
        verify_bank_runs=lambda chain,binding:verify_scheduled_bank_runs(github,record,chain,binding))


def verify_scheduled_bank_runs(github,record,chain,binding):
    failed=github.get(f'actions/runs/{record["failed_run"]}')
    require(bank_chain.timestamp(failed['updated_at']) <= bank_chain.timestamp(chain['anchor_at']))
    bank_chain.verify_runs(chain,binding,github)
