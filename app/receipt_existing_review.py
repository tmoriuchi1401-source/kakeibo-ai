"""Selected existing expense/money record -> financial-OFF review intake.

No selection UI, automatic import of old requests, native apply or writer is
added. Existing daily selection still needs its approved upstream connection;
a JSON target never supplies posting authority.
"""
from copy import deepcopy
import re

from .drive_run_state import StateError
from .page_receipt_model import digest
from . import receipt_review_purposes as p

SCHEMA='receipt-correction-target-v1'
MONEY_SCHEMA='receipt-money-target-v1'


def require(value):
    if not value:raise StateError('review_existing_target_changed')


def context(runtime,name='corrections'):
    from .receipt_hosted_writer import NativeReceiptWriter,ProductionReceiptAuthority
    from .receipt_purpose_owner import NativePurposeServices
    require(name in {'corrections','money'} and type(runtime.native_apply) is bool and runtime.legacy_migration is False
        and runtime.owner.financial_apply is runtime.native_apply
        and type(runtime.writer) is NativeReceiptWriter
        and type(runtime.writer.authority) is ProductionReceiptAuthority
        and type(runtime.purpose_services) is NativePurposeServices and runtime.review is not None)
    runtime.writer.authority.check()
    state=runtime.owner.read()
    require((state['financial_write_enabled'] is False or runtime.native_apply is True)
        and 'review_only_plan' not in state)
    return state,runtime.purpose_services._get(name)


def correction_target(runtime,expense_id):
    """Read-only selection evidence from the existing fixed-ID/category reader."""
    require(type(expense_id) is str and 1<=len(expense_id)<=500)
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
    reused=existing_case(runtime,state,case_id,ref,'correction')
    if reused is not None:return reused
    entry=p.make_correction_case(service,selected['expense_id'])
    require(entry['native_ref']==ref and not entry['hold_reason'])
    return stage(runtime,deepcopy(entry),selected_correction=True)


def existing_case(runtime,state,case_id,ref,kind):
    existing=[r for r in state['requests'].values() if r.get('case_id')==case_id]
    if existing:
        # Focus the existing case without replacing drafts or minting another
        # stored UUID. A changed native snapshot needs explicit reconciliation.
        require(all(r.get('kind')==kind and r.get('native_ref')==ref for r in existing))
        for rid,request in state['requests'].items():
            if request.get('case_id')!=case_id:continue
            stored=runtime.review.lookup_case(case_id,rid)
            p.check_case(stored)
            require(stored['request_id']==rid and stored['native_ref']==ref and stored['kind']==kind
                and digest(stored)==request['entry_digest'])
        runtime.writer.authority.check()
        require(runtime.owner.store.transport.read()==runtime.owner.store.payload)
        return dict(case_id=case_id,status='already_staged',financial_write_count=0)
    return None


def money_target(runtime,key,*,related_id='',expense_ids=()):
    """Existing native previews define choices; candidate IDs grant no write."""
    from .amazon_money_review import ACTIONS,ERRORS
    from .amazon_money import MoneyError
    require(type(key) is str and 1<=len(key)<=500 and type(related_id) is str
        and type(expense_ids) in {list,tuple} and len(expense_ids)<=100
        and all(type(x) is str and x for x in expense_ids) and len(set(expense_ids))==len(expense_ids))
    _,service=context(runtime,'money');ids=sorted(expense_ids)
    option=lambda action:dict(action=action,related_id=related_id if action=='refund_link' else '',expense_ids=ids if action=='link' else [])
    seed={'保留':option('hold')};before=p.observe_money(service,key,seed)
    def preview(value):
        token='REQ-'+digest(['unified-money-preview-v1',key,value])[:32]
        result=service.prepare(token,key,value['action'],related_id=value['related_id'],expense_ids=value['expense_ids'],preview=True)
        require(result.get('state')=='preview_only' and result.get('money_id')==key and result.get('action')==value['action'])
    choices={}
    for label,action in ACTIONS.items():
        if action=='link' and not ids or action=='refund_link' and not related_id:continue
        try:preview(option(action))
        except MoneyError as error:
            if str(error) not in ERRORS:raise
            continue
        choices[label]=option(action)
    labels={action:label for label,action in ACTIONS.items()}
    require(choices and (not ids or labels['link'] in choices) and (not related_id or labels['refund_link'] in choices))
    observed=p.observe_money(service,key,choices)
    require(all(observed[k]==before[k] for k in ('record','document_digest','active_requests')))
    for value in choices.values():preview(value)
    require(p.observe_money(service,key,choices)==observed)
    runtime.writer.authority.check();require(runtime.owner.store.transport.read()==runtime.owner.store.payload)
    return dict(schema=MONEY_SCHEMA,money_id=key,native_ref=dict(namespace='money',key=key,snapshot_digest=digest(observed)),
        candidate_targets=dict(related_id=related_id,expense_ids=ids),choices=deepcopy(choices))


def start_money(runtime,selected):
    from .receipt_purpose_owner import stage
    require(type(selected) is dict and set(selected)=={'schema','money_id','native_ref','candidate_targets','choices'}
        and selected['schema']==MONEY_SCHEMA and type(selected['candidate_targets']) is dict
        and set(selected['candidate_targets'])=={'related_id','expense_ids'})
    fresh=money_target(runtime,selected['money_id'],**selected['candidate_targets']);require(fresh==selected)
    state,service=context(runtime,'money');ref=fresh['native_ref']
    case_id='native:'+digest(['money',selected['money_id'],p.KINDS['money'][1]])[:40]
    reused=existing_case(runtime,state,case_id,ref,'money')
    if reused is not None:return reused
    entry=p.make_money_case(service,selected['money_id'],fresh['choices'])
    require(entry['native_ref']==ref and not entry['hold_reason'])
    return stage(runtime,entry,selected_money=True)
