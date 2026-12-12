"""One newly registered manual Medical request through its EXISTING native writer.

No AI, native hold migration, new writer, original action or retry authority.
"""
from copy import deepcopy
import json
from .drive_run_state import StateError
from .page_receipt_model import digest
from .receipt_confirmation import digest as native_digest

SCHEMA='receipt-medical-posting-intent-v1'


def require(value):
    if not value:raise StateError('receipt_medical_posting_unknown_no_retry')


def result(rid,snapshot,plan,*,complete=False):
    value=dict(request_id=rid,snapshot_digest=snapshot,purpose='ACCOUNTING_POST',
        state='記帳済み' if complete else '記帳照合中',issues=[],posting_authority=False,
        financial_write_count=len(plan['rows']) if complete else None,
        plan_digest=digest(plan))
    if complete:value['exact_readback']=True
    return value


def check_intent(value,request,rid):
    from .receipt_purpose_owner import check_request
    from .receipt_review_purposes import check_case,validate_snapshot
    require(type(value) is dict and value.get('schema')==SCHEMA)
    phase=value.get('phase');base={'schema','phase','before_request','before_row','plan'}
    require(phase in {'writer_started','publishing','complete'} and
        (set(value) in (base,base|{'writing_row'}) if phase=='writer_started' else
         set(value)==base|{'writing_row','native_readback','result'}|({'finished_row'} if phase=='complete' else set())))
    before=value['before_request'];require('posting' not in before);check_request(before,rid)
    require({k:v for k,v in request.items() if k!='posting'}==before and before['state']=='complete'
        and before['kind']=='medical' and before['result']['state']=='検証済み・未記帳' and before['result']['issues']==[])
    plan=value['plan'];require(set(plan)=={'entry','snapshot','before_native','pending_native','applied_native','rows','parsed','categories'})
    entry=plan['entry'];check_case(entry);inputs=validate_snapshot(plan['snapshot'],entry)
    require(entry['kind']=='medical' and not entry['hold_reason'] and entry['source']['classification']=='medical'
        and entry['request_id']==rid and digest(entry)==before['entry_digest'] and entry['native_ref']==before['native_ref']
        and digest(plan['snapshot'])==before['snapshot_digest'] and json.loads(entry['native_snapshot_json'])==plan['before_native'])
    pending=deepcopy(plan['before_native'])
    pending['inputs']=[inputs['date'],inputs['merchant'],inputs['amount'],inputs['category'],inputs['payment'],'医療費を確定','',inputs['note']]
    pending.update(status='pending',plan=deepcopy(plan['rows']),confirmation_hash=native_digest(pending['inputs']),decision_origin='human',receipt_request_id=rid)
    applied=deepcopy(pending);applied['status']='applied'
    require(pending==plan['pending_native'] and applied==plan['applied_native'] and len(plan['rows'])==3
        and [t for t,_ in plan['rows']]==['レシート','支出明細','取込データ'])
    from .receipt_confirmation import parse_medical_inputs
    require(parse_medical_inputs(pending['inputs'],plan['categories']).model_dump()==plan['parsed'])
    parsed=plan['parsed'];source=entry['source']['source_id'];receipt,expense,imported=[r for _,r in plan['rows']]
    require(receipt[:5]==['R-'+source,parsed['date'],parsed['merchant'],parsed['total'],parsed['payment_method']]
        and expense[:11]==['R-'+source+'-01',parsed['date'],parsed['merchant'],parsed['items'][0]['name'],parsed['total'],
            parsed['items'][0]['major_category'],parsed['items'][0]['minor_category'],parsed['payment_method'],'receipt','R-'+source,'receipt:'+source]
        and imported[0]=='receipt:'+source and imported[2:8]==['receipt',source,parsed['date'],parsed['merchant'],parsed['total'],parsed['payment_method']])
    row=value['before_row'];require(row[:5]==[rid,entry['case_id'],entry['source']['source_id'],entry['source']['version'],entry['source']['sha256']]
        and json.loads(row[5])==plan['snapshot'] and row[6]==before['snapshot_digest'] and row[7:9]==['検証中',''])
    if 'writing_row' in value:
        writing=value['writing_row'];require(writing[:7]==row[:7] and writing[7]=='記帳照合中' and json.loads(writing[8])==result(rid,row[6],plan))
    if phase!='writer_started':
        require(value['native_readback']==applied and value['result']==result(rid,row[6],plan,complete=True))
    if phase=='complete':
        finished=value['finished_row'];require(finished[:7]==row[:7] and finished[7]=='記帳済み' and json.loads(finished[8])==value['result'])


def post_claimed(runtime,rid,state,entry,claimed,validation_result,validation):
    from .receipt_purpose_owner import NativePurposeServices
    from .receipt_hosted_writer import NativeReceiptWriter,ProductionReceiptAuthority
    from .receipt_confirmation import ReceiptConfirmation
    require(runtime.native_apply is True and runtime.owner.financial_apply is True and runtime.legacy_migration is False
        and state['financial_write_enabled'] is True and 'review_only_plan' not in state
        and type(runtime.writer) is NativeReceiptWriter and type(runtime.writer.authority) is ProductionReceiptAuthority
        and type(runtime.purpose_services) is NativePurposeServices and runtime.purpose_services._source_bindings(entry) is None)
    service=runtime.purpose_services._get('medical');require(type(service) is ReceiptConfirmation and service.store is runtime.owner.store)
    key=entry['native_ref']['key'];old=deepcopy(service.items[key]);snapshot=json.loads(claimed[5])
    require(old==json.loads(entry['native_snapshot_json']) and old['status']=='waiting' and old['inputs']==['']*8)
    # Recompute with the SAME native parser/planner immediately before intent.
    # Preserve the two server-generated plan timestamps; fresh business/source
    # checks still recompute the entire plan and require exact equality.
    stamps=(validation['native_plan'][0][1][7],validation['native_plan'][-1][1][1])
    current=runtime.purpose_services.validate(snapshot,entry,medical_plan_timestamps=stamps)
    require(current==validation)
    pending=deepcopy(old);pending['inputs']=deepcopy(validation['native_inputs'])
    pending.update(status='pending',plan=deepcopy(validation['native_plan']),confirmation_hash=native_digest(pending['inputs']),decision_origin='human',receipt_request_id=rid)
    applied=deepcopy(pending);applied['status']='applied'
    plan=dict(entry=deepcopy(entry),snapshot=snapshot,before_native=old,pending_native=pending,applied_native=applied,rows=deepcopy(validation['native_plan']),parsed=deepcopy(validation['parsed']),categories=deepcopy(service.db.categories()))
    request=state['requests'][rid];request.update(state='complete',result=deepcopy(validation_result))
    intent=dict(schema=SCHEMA,phase='writer_started',before_request=deepcopy(request),before_row=deepcopy(claimed),plan=plan)
    authority=runtime.writer.authority;expected_native=old

    def guard():
        authority.check();runtime._fresh(entry['source'])
        require(runtime.owner.store.transport.read()==runtime.owner.store.payload
            and service.items[key]==expected_native and state['enabled'] is True and state['stopped'] is False
            and service.db.categories()==plan['categories']
            and state['financial_write_enabled'] is True
            and runtime.review.read(rid)==dict(entry=entry,row=intent.get('writing_row',claimed)))

    def save():
        request['posting']=deepcopy(intent);check_intent(intent,request,rid);runtime.owner.save(state)

    guard();save()
    writing=runtime.review.writing(rid,claimed,result(rid,claimed[6],plan));intent['writing_row']=writing;save();guard()
    service.save_item(key,deepcopy(pending));expected_native=pending;guard()
    # This is the unchanged native accounting method, with an owner callback.
    service._write_accounting_plan(key,deepcopy(pending),before_write=guard)
    expected_native=applied;guard();require(service._complete(plan['rows']))
    intent.update(phase='publishing',native_readback=deepcopy(service.items[key]),result=result(rid,claimed[6],plan,complete=True));save();guard()
    finished=runtime.review.finish(rid,writing,intent['result'])
    require(runtime.review.read(rid)==dict(entry=entry,row=finished));authority.check();runtime._fresh(entry['source'])
    require(service.items[key]==applied and service._complete(plan['rows']) and runtime.owner.store.transport.read()==runtime.owner.store.payload)
    intent.update(phase='complete',finished_row=finished);save()
    return deepcopy(intent['result'])
