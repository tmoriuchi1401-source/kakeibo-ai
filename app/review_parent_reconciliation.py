"""Evidence-bound release of one legacy review parent, never replay its work.

Reuse the existing receipt-confirmation operator, shared lock, private archive
and release_after_reconciliation. Ordinary guards and all writers are unchanged.
"""
import base64,json,re
from copy import deepcopy
from hashlib import sha256

from .drive_run_state import StateError
from .page_receipt_model import digest
from .production_ledger import ProductionLedger,validate_ledger
from .receipt_reimport_production import encoded
from .receipt_parent_recovery import require,execution_guard,financial_observation,configuration
from .receipt_execution_diagnostics import mark

SCHEMA='review-apply-parent-reconciliation-v1'
HISTORY='review_apply_parent_reconciliation_history'
SOURCE='review_apply'
OBSERVATIONS=('financial_sha256','financial_metadata_sha256','ui_sha256','sources_sha256','legacy_requests_sha256')


def validate_record(record):
    fields={'schema','failed_run','failed_sha','parent_sha256','parent_attempt','native_sha256',
        'manifest_digest','plan_digest','legacy_rows','evidence_reference','initial_parent_exact_b64','failure_evidence_sha256',*OBSERVATIONS}
    require(type(record) is dict and set(record)==fields and record['schema']==SCHEMA,
        'review_reconciliation_record_invalid')
    require(type(record['failed_run']) is int and record['failed_run']>0 and record['legacy_rows']==2
        and type(record['legacy_rows']) is int and type(record['failed_sha']) is str
        and re.fullmatch('[a-f0-9]{40}',record['failed_sha']) and type(record['parent_attempt']) is str
        and re.fullmatch('[a-f0-9]{32}',record['parent_attempt']),'review_reconciliation_record_invalid')
    for key in fields-{'schema','failed_run','failed_sha','parent_attempt','legacy_rows','initial_parent_exact_b64'}:
        require(type(record[key]) is str and re.fullmatch('[a-f0-9]{64}',record[key]),'review_reconciliation_record_invalid')
    try:
        require(type(record['initial_parent_exact_b64']) is str and len(record['initial_parent_exact_b64'])<=88000,
            'review_reconciliation_record_invalid')
        base64.b64decode(record['initial_parent_exact_b64'],validate=True)
    except ValueError:raise StateError('review_reconciliation_record_invalid') from None
    require(record['evidence_reference']==digest({k:v for k,v in record.items() if k!='evidence_reference'}),
        'review_reconciliation_evidence_changed')
    return record


def proposed_parent(raw,binding,record):
    validate_record(record);require(sha256(raw).hexdigest()==record['parent_sha256'],'review_reconciliation_parent_changed')
    value=validate_ledger(raw,binding);item=value['sources'][SOURCE]
    initial=validate_ledger(base64.b64decode(record['initial_parent_exact_b64']),binding)
    # Preserve the first failed attempt verbatim, even if unrelated scheduled
    # work has completed since. The separately approved current digest remains
    # exact; this does not auto-refresh or derive a replacement approval.
    require(initial['sources'][SOURCE]==item and initial['generation']<=value['generation']
        and all(v['phase']=='ready' and not v['attempt'] and not v['error'] for k,v in initial['sources'].items() if k!=SOURCE),
        'review_reconciliation_initial_attempt_changed')
    require(item['phase']=='pending' and item['attempt']==record['parent_attempt'] and item['error']=='source_execution_failed'
        and all(v['phase']=='ready' and not v['attempt'] and not v['error'] for k,v in value['sources'].items() if k!=SOURCE),
        'review_reconciliation_parent_changed')
    class Memory:
        def __init__(self):self.raw=raw
        def read(self):return self.raw
        def write(self,value):self.raw=value
    memory=Memory()
    ProductionLedger(memory,binding).release_after_reconciliation(SOURCE,observed_digest=record['parent_sha256'],
        evidence_reference=record['evidence_reference'])
    return memory.raw


def preflight(native,record):
    from .receipt_hosted import ReceiptOwner
    from .receipt_purpose_owner import check_review_only_plan
    validate_record(record);require(sha256(native.payload).hexdigest()==record['native_sha256']
        and digest(native.value['manifest'])==record['manifest_digest'],'review_reconciliation_native_changed')
    state=ReceiptOwner(native).read();plan=check_review_only_plan(state.get('review_only_plan'))
    require(plan['digest']==record['plan_digest'] and len(plan['entries'])==2 and not state['financial_write_enabled'] and not state['stopped']
        and len(state['records'])==2 and all(r['state']=='posted' for r in state['records'].values())
        and len(state['requests'])==2
        and all(r['state']=='complete' and r.get('posting',{}).get('phase')=='complete' for r in state['requests'].values()),
        'review_reconciliation_completed_receipts_required')
    require(type(native.value.get(HISTORY,{})) is dict and digest(record) not in native.value.get(HISTORY,{}),
        'review_reconciliation_already_archived')


def legacy_requests(values,plan):
    """Exact two completed receipt judgments only. No financial planner/writer."""
    from .sheets import HEADERS
    tables={}
    for part in values['UNFORMATTED_VALUE']:
        match=re.fullmatch(r"'(.+)'!A([1-9][0-9]*):[A-Z]+[1-9][0-9]*",part['range'])
        require(match is not None,'review_reconciliation_range_invalid')
        title,start=match[1],int(match[2]);rows=tables.setdefault(title,[])
        while len(rows)<start-1:rows.append([])
        chunk=part.get('values',[]);rows[start-1:start-1+len(chunk)]=deepcopy(chunk)
    require(tables['要確認'][0][:len(HEADERS['要確認'])]==HEADERS['要確認'],'review_reconciliation_schema_changed')
    selected=[r for r in tables['要確認'][1:] if len(r)>11 and str(r[11]).strip()]
    require(len(selected)==2,'review_reconciliation_legacy_requests_changed')
    imports={r[0]:r for r in tables['取込データ'][1:] if r and r[0]}
    bound={e['native_ref']['key']:e for e in plan['entries']};require(len(bound)==2,'review_reconciliation_plan_changed')
    result=[]
    for row in selected:
        iid=row[0];tx=imports.get(iid)
        require(iid in bound and row[11]=='支出として計上' and tx is not None and len(tx)>=12
            and tx[2]=='receipt' and iid=='receipt:'+bound[iid]['source']['source_id']
            and tx[8] in {'解析済','matched_receipt'},'review_reconciliation_legacy_requests_changed')
        result.append(dict(row=row,import_row=tx))
    require(len({r['row'][0] for r in result})==2,'review_reconciliation_legacy_requests_changed')
    return digest(result)


def observe(settings,sheets,owner,port,native):
    from . import receipt_review_column_cutover as columns
    full=financial_observation(settings,sheets,include_values=True)
    plan=native.value['receipt_hosted_v1']['review_only_plan'];catalog=owner.catalog()
    metadata,chunks=columns.read_grid(owner)
    entries=[json.loads(r[4]) for r in catalog['valueRanges'][0]['values'][1:]]
    status=owner.registration_status(catalog['valueRanges'][0]['values'][1][6])
    require(status['registration_enabled'] is True and status['backend_enabled'] is True and status['stopped'] is False,
        'review_reconciliation_receiver_changed')
    sources={e['source']['source_id']:e['source'] for e in entries if e.get('source')}
    fixed={e['source']['source_id']:e['source'] for e in plan['entries']}
    require(all(sources.get(sid)==source for sid,source in fixed.items()),'review_reconciliation_plan_changed')
    # Reuse the cutover's GET-only binding check: fixed manual originals retain
    # strict version/owner/folder gates; historical UI references are preserved.
    sources=columns.original_metadata(port,sources,fixed,native.value['manifest']['folder_id'],
        native.value['manifest']['owner_email'])
    require(owner.catalog()==catalog,'review_reconciliation_receiver_changed')
    return dict(financial_sha256=full['financial_sha256'],financial_metadata_sha256=full['financial_metadata_sha256'],
        ui_sha256=digest(dict(metadata=metadata,grid=chunks,catalog=catalog,status=status)),sources_sha256=digest(sources),
        legacy_requests_sha256=legacy_requests(full['values'],plan))


def reconcile(*,record,parent,binding,native,observe,guard,apply,operator):
    mark('native');validate_record(record);guard();preflight(native,record)
    raw=parent.read();proposed=proposed_parent(raw,binding,record);before=observe()
    require(before=={k:record[k] for k in OBSERVATIONS},'review_reconciliation_snapshot_changed')
    key=digest(record);archive=dict(schema=SCHEMA,record=deepcopy(record),original_parent_exact_b64=base64.b64encode(raw).decode(),
        expected_parent_after_sha256=sha256(proposed).hexdigest(),operator=operator,financial_write_reached=False,automatic_resume=False)
    value=deepcopy(native.value);value.setdefault(HISTORY,{})[key]=archive
    require(len(encoded(value))<=1000000 and len(encoded(value))-len(native.payload)<=32768,'review_reconciliation_archive_too_large')
    if not apply:
        require(observe()==before and parent.read()==raw and native.transport.read()==native.payload,'review_reconciliation_snapshot_changed')
        return dict(success=True,mode='preview',parent_write_requests=0,native_archive_write_requests=0,financial_write_requests=0)
    guard();require(parent.read()==raw and observe()==before,'review_reconciliation_snapshot_changed')
    from .bank_pending_recovery import ReleaseOnlyTransport
    native.transport=ReleaseOnlyTransport(native.transport,sha256(encoded(value)).hexdigest())
    mark('state_install');native.save(value)
    require(native.transport.read()==encoded(value) and native.value[HISTORY][key]==archive,'review_reconciliation_archive_unconfirmed')
    guard();require(observe()==before,'review_reconciliation_snapshot_changed')
    mark('parent');ledger=ProductionLedger(ReleaseOnlyTransport(parent,sha256(proposed).hexdigest()),binding)
    require(ledger.payload==raw,'review_reconciliation_parent_changed')
    ledger.release_after_reconciliation(SOURCE,observed_digest=record['parent_sha256'],evidence_reference=key)
    mark('readback');guard();require(parent.read()==proposed and native.transport.read()==encoded(value) and observe()==before,
        'review_reconciliation_readback_failed')
    return dict(success=True,mode='reconciled_stop',parent_write_requests=1,native_archive_write_requests=1,
        financial_write_requests=0,old_attempt_archived=True,automatic_resume=False)


def run_from_environment(env,*,apply):
    record=validate_record(configuration(env))
    require(env.get('MANUAL_SCOPE')=='receipt_confirmation' and env.get('MANUAL_MODE')==('apply' if apply else 'preview'),
        'review_reconciliation_scope_required')
    from .aupay_card_window_preview import GitHub
    from .receipt_confirmation_production import open_context
    from .receipt_purpose_owner import review_only_configuration,review_source_folder
    from .receipt_hosted_review import open_registration_observer,_open_port
    from .google_clients import read_only_drive_service,read_only_sheets_service,drive_service
    from .drive_run_state import StateBinding,DriveStateTransport
    from .receipt_reimport_production import ReimportStore
    github=GitHub(env)
    guard=lambda:execution_guard(env,record,github,failed_event='schedule')
    guard();settings,native,_,_=open_context(env,False);preflight(native,record)
    require(review_only_configuration(env)==native.value['receipt_hosted_v1']['review_only_plan'],'review_reconciliation_plan_changed')
    mark('owner');folder=review_source_folder(settings,native,env)
    owner=open_registration_observer(env,native.value['manifest'],settings.spreadsheet_id,folder)
    port,_=_open_port(env,native.value['manifest'],settings.spreadsheet_id,folder)
    binding=StateBinding('production_run',settings.spreadsheet_id,env['KAKEIBO_STATE_FOLDER_ID'],env['KAKEIBO_RUN_LEDGER_FILE_ID'])
    parent=DriveStateTransport(read_only_drive_service(),binding);proposed_parent(parent.read(),binding,record)
    if apply:
        writer=drive_service();parent=DriveStateTransport(writer,binding)
        native=ReimportStore(DriveStateTransport(writer,native.transport.binding),native.expected_digest,settings.spreadsheet_id)
    sheets=read_only_sheets_service()
    return reconcile(record=record,parent=parent,binding=binding,native=native,observe=lambda:observe(settings,sheets,owner,port,native),
        guard=guard,apply=apply,operator=dict(run_id=int(env['GITHUB_RUN_ID']),sha=env['GITHUB_SHA'],attempt=1))
