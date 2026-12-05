"""Selected existing expense -> the same financial-OFF review intake.

No selection UI, automatic import of old requests, native apply or writer is
added. The existing daily-history selection must be connected and approved
separately; a JSON target never supplies posting authority.
"""
from copy import deepcopy
import re

from .drive_run_state import StateError
from .page_receipt_model import digest
from . import receipt_review_purposes as p

SCHEMA='receipt-correction-target-v1'


def require(value):
    if not value:raise StateError('review_existing_target_changed')


def context(runtime):
    from .receipt_hosted_writer import NativeReceiptWriter,ProductionReceiptAuthority
    from .receipt_purpose_owner import NativePurposeServices
    require(runtime.native_apply is False and runtime.legacy_migration is False
        and type(runtime.writer) is NativeReceiptWriter
        and type(runtime.writer.authority) is ProductionReceiptAuthority
        and type(runtime.purpose_services) is NativePurposeServices and runtime.review is not None)
    runtime.writer.authority.check()
    state=runtime.owner.read()
    require(state['financial_write_enabled'] is False and 'review_only_plan' not in state)
    return state,runtime.purpose_services._get('corrections')


def correction_target(runtime,expense_id):
    """Read-only selection evidence from the existing fixed-ID/category reader."""
    require(type(expense_id) is str and 1<=len(expense_id)<=200)
    _,service=context(runtime)
    observed=p.observe_correction(service,expense_id)
    runtime.writer.authority.check()
    require(runtime.owner.store.transport.read()==runtime.owner.store.payload)
    return dict(schema=SCHEMA,expense_id=expense_id,
        native_ref=dict(namespace='corrections',key=expense_id,snapshot_digest=digest(observed)))


def start_correction(runtime,selected):
    from .receipt_purpose_owner import stage
    require(type(selected) is dict and set(selected)=={'schema','expense_id','native_ref'} and selected['schema']==SCHEMA)
    ref=selected['native_ref']
    require(type(ref) is dict and set(ref)=={'namespace','key','snapshot_digest'}
        and ref['namespace']=='corrections' and ref['key']==selected['expense_id']
        and type(ref['snapshot_digest']) is str and re.fullmatch('[a-f0-9]{64}',ref['snapshot_digest']))
    require(correction_target(runtime,selected['expense_id'])==selected)
    state,service=context(runtime)
    case_id='native:'+digest(['corrections',selected['expense_id'],p.KINDS['correction'][1]])[:40]
    existing=[r for r in state['requests'].values() if r.get('case_id')==case_id]
    if existing:
        # Focus the existing case without replacing drafts or minting another
        # stored UUID. A changed native snapshot needs explicit reconciliation.
        require(all(r.get('kind')=='correction' and r.get('native_ref')==ref for r in existing))
        for rid,request in state['requests'].items():
            if request.get('case_id')!=case_id:continue
            stored=runtime.review.lookup_case(case_id,rid)
            p.check_case(stored)
            require(stored['request_id']==rid and stored['native_ref']==ref and stored['kind']=='correction'
                and digest(stored)==request['entry_digest'])
        runtime.writer.authority.check()
        require(runtime.owner.store.transport.read()==runtime.owner.store.payload)
        return dict(case_id=case_id,status='already_staged',financial_write_count=0)
    entry=p.make_correction_case(service,selected['expense_id'])
    require(entry['native_ref']==ref and not entry['hold_reason'])
    return stage(runtime,deepcopy(entry),selected_correction=True)
