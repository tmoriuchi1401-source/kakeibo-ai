"""Normal scan's new native questions -> the existing unified review owner.

The parent hands over exact native references, not approvals or legacy inputs.
This adapter is financial-OFF and cannot activate a review-only migration plan.
"""
from copy import deepcopy
import re

from .drive_run_state import StateError
from .page_receipt_model import digest


def require(value):
    if not value:raise StateError('receipt_scan_question_changed')


BACKLOG='receipt_scan_question_backlog_v1'


def references(before, after, folder_id, *, limit=3):
    """Only questions newly created by this scan; never adopt old UI choices."""
    from .receipt_confirmation import review_id
    require(type(before) is dict and type(after) is dict)
    result=[]
    for key,item in after.items():
        if key in before:continue
        require(type(item) is dict and item.get('kind') in {'medical','intake'}
            and item.get('status')=='waiting' and item.get('inputs')==['']*8
            and item.get('folder_id')==folder_id and review_id(item['kind'],item['source'])==key)
        result.append(dict(kind=item['kind'],native_ref=dict(namespace='receipt_confirmation',key=key,
            snapshot_digest=digest(item)),source=deepcopy(item['source']),folder_id=folder_id))
    require(limit in (3,None) and (limit is None or len(result)<=limit))
    return result


def backlog(root):
    rows=root.get(BACKLOG,[])
    require(type(rows) is list)
    keys=set()
    for row in rows:
        require(type(row) is dict and set(row)=={'kind','native_ref','source','folder_id'}
            and row['kind'] in {'medical','intake'} and type(row['native_ref']) is dict)
        ref=row['native_ref']
        require(set(ref)=={'namespace','key','snapshot_digest'} and ref['namespace']=='receipt_confirmation'
            and type(ref['key']) is str and ref['key'] not in keys
            and type(ref['snapshot_digest']) is str and re.fullmatch('[a-f0-9]{64}',ref['snapshot_digest']))
        require(type(row['source']) is dict and set(row['source'])=={'source_id','sha256','version','mime_type'}
            and type(row['folder_id']) is str)
        keys.add(ref['key'])
    return deepcopy(rows)


def _save_backlog(store,rows,guard):
    backlog({BACKLOG:rows});guard()
    require(store.transport.read()==store.payload)
    root=deepcopy(store.value)
    if rows:root[BACKLOG]=deepcopy(rows)
    else:root.pop(BACKLOG,None)
    store.save(root,preserve_hosted=True)


def enqueue(store,rows,guard):
    """Only newly observed references; never enumerate/adopt old questions."""
    pending=backlog(store.value);known={r['native_ref']['key']:r for r in pending}
    for row in rows:
        key=row['native_ref']['key']
        if key in known:require(known[key]==row)
        else:pending.append(deepcopy(row));known[key]=row
    if pending!=backlog(store.value):_save_backlog(store,pending,guard)


def stage_queued(runtime,folder_id,window,*,case_pacer=None):
    """Reuse single-case checked handoffs after accounting; retain budget deferrals."""
    written=0;first=True
    while backlog(runtime.owner.store.value) and window.can_start('projection'):
        row=backlog(runtime.owner.store.value)[0]
        if not first and case_pacer is not None:
            case_pacer()
            if not window.can_start('projection'):break
        written+=stage(runtime,[row],folder_id)
        if first and case_pacer is not None:case_pacer()
        first=False
        # A lost intake reply never reaches this acknowledgement. The ordinary
        # started/UNKNOWN owner fence prevents a subsequent automatic resend.
        pending=backlog(runtime.owner.store.value);require(pending[0]==row)
        _save_backlog(runtime.owner.store,pending[1:],runtime.writer.authority.check)
    return dict(staged=written,deferred=len(backlog(runtime.owner.store.value)))


def checked(runtime, rows, folder_id):
    """Fresh native and normal-inbox checks, before the first owner/UI write."""
    from .receipt_confirmation import ReceiptConfirmation,review_id
    from .receipt_purpose_owner import NativePurposeServices
    from .receipt_hosted_writer import NativeReceiptWriter,ProductionReceiptAuthority
    from .receipt_reimport_production import ReimportStore
    from .receipt_intake_review import IntakeReviews
    from .receipt_review_purposes import make_medical_case
    require(type(rows) is list and len(rows)<=3 and type(folder_id) is str
        and re.fullmatch('[A-Za-z0-9_-]{10,150}',folder_id))
    require(type(runtime.owner.store) is ReimportStore and runtime.legacy_migration is False
        and type(runtime.native_apply) is bool and runtime.owner.financial_apply is runtime.native_apply
        and type(runtime.writer) is NativeReceiptWriter
        and type(runtime.writer.authority) is ProductionReceiptAuthority
        and type(runtime.purpose_services) is NativePurposeServices and runtime.review is not None)
    state=runtime.owner.read()
    require('review_only_plan' not in state and (state['financial_write_enabled'] is False or runtime.native_apply is True))
    runtime.writer.authority.check()
    result=[];keys=set();sources=set()
    for row in rows:
        require(type(row) is dict and set(row)=={'kind','native_ref','source','folder_id'}
            and row['kind'] in {'medical','intake'} and row['folder_id']==folder_id)
        ref=row['native_ref']
        require(type(ref) is dict and set(ref)=={'namespace','key','snapshot_digest'}
            and ref['namespace']=='receipt_confirmation' and type(ref['key']) is str
            and type(ref['snapshot_digest']) is str and re.fullmatch('[a-f0-9]{64}',ref['snapshot_digest']))
        require(type(row['source']) is dict and set(row['source'])=={'source_id','sha256','version','mime_type'})
        service=runtime.purpose_services._get('medical' if row['kind']=='medical' else 'intake')
        if row['kind']=='intake':
            require(type(service) is IntakeReviews);service=service.service
        require(type(service) is ReceiptConfirmation)
        fresh=ReimportStore(service.store.transport,service.store.expected_digest,service.store.spreadsheet_id)
        item=fresh.value.get('confirmation_items',{}).get(ref['key'])
        require(type(item) is dict and item['kind']==row['kind'] and item['source']==row['source']
            and item['status']=='waiting' and item['inputs']==['']*8 and item['folder_id']==folder_id
            and digest(item)==ref['snapshot_digest'] and review_id(item['kind'],item['source'])==ref['key'])
        require(ref['key'] not in keys and item['source']['source_id'] not in sources)
        keys.add(ref['key']);sources.add(item['source']['source_id'])
        sid=item['source']['source_id'];hashed=item['source']['sha256']
        native=runtime.owner.store.value
        historical=[r.get('source',r) for r in native.get('manifest',{}).get('sources',[])]
        historical += [r.get('source',{}) for r in state['records'].values()]
        require(sid not in native.get('records',{}) and not any(
            old.get('source_id')==sid or old.get('sha256')==hashed for old in historical))
        require(runtime.source_owner_check is not None and runtime.source_owner_check(item['source']) is False
            and runtime.pdf_owner_check is not None and runtime.pdf_owner_check(item['source']) is True)
        # Fixed historical/shared bindings use their separately approved path.
        # The ordinary verifier must prove the current inbox owner and version.
        metadata=service.verify_source(item['source'],folder_id)
        require(type(metadata) is dict and metadata.get('version')==item['source']['version'])
        entry=(make_medical_case(service,ref['key']) if row['kind']=='medical'
            else runtime.purpose_services._get('intake').make_case(ref['key']))
        require(entry['native_ref']==ref and not entry['hold_reason']
            and runtime.purpose_services._source_bindings(entry) is None)
        existing=[r for r in state['requests'].values() if r.get('case_id')==entry['case_id']]
        if existing:
            require(all(r.get('native_ref')==ref and r.get('kind')==row['kind'] for r in existing))
            continue  # Preserve every old UUID; never re-intake a delivered case.
        runtime.purpose_services.observe(entry)
        result.append(entry)
    require(runtime.owner.store.transport.read()==runtime.owner.store.payload)
    return result


def stage(runtime, rows, folder_id, *, case_pacer=None):
    from .receipt_purpose_owner import stage as stage_native
    entries=checked(runtime,rows,folder_id)
    for index,entry in enumerate(entries):
        if index and case_pacer is not None:case_pacer()
        stage_native(runtime,entry,ordinary_question=True)
        if index==0 and case_pacer is not None:case_pacer()
    return len(entries)
