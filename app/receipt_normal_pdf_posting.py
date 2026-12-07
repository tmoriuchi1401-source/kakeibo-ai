"""Normal registered PDF completion through existing PageIntake and writer.

No per-case Secret, new writer/tax/identity issuer, source operation or retry.
The historical fixed-scope PDF entry and its financial-OFF contract stay intact.
"""
from copy import deepcopy
import json
import re
from .drive_run_state import StateError
from .page_receipt_model import digest
from . import receipt_pdf_posting as native_posting

SCHEMA='receipt-normal-pdf-posting-intent-v1'
SCOPE='receipt-normal-pdf-owner-scope-v1'


def require(value):
    if not value:raise StateError('receipt_normal_pdf_unknown_no_retry')


def normal_context(runtime):
    from .receipt_purpose_owner import NativePurposeServices
    from .receipt_hosted_writer import NativeReceiptWriter,ProductionReceiptAuthority
    from .receipt_hosted_review import OwnerReviewPort
    state=runtime.owner.store.value['receipt_hosted_v1']
    require(runtime.native_apply is True and runtime.owner.financial_apply is True
        and runtime.legacy_migration is False and state['enabled'] is True and state['stopped'] is False
        and state['financial_write_enabled'] is True and 'review_only_plan' not in state
        and type(runtime.writer) is NativeReceiptWriter and type(runtime.writer.authority) is ProductionReceiptAuthority
        and type(runtime.review) is OwnerReviewPort and type(runtime.purpose_services) is NativePurposeServices
        and runtime.writer.db.sid==runtime.owner.store.spreadsheet_id)
    runtime.writer.authority.check()
    require(runtime.owner.store.transport.read()==runtime.owner.store.payload)


def source_fingerprint(runtime,entry):
    from .receipt_pdf_review import PDFReviews
    from .receipt_shared_sources import SharedSourceBindings
    service=runtime.purpose_services._get('pdf');require(type(service) is PDFReviews)
    bound=service.shared_sources
    if bound is not None and bound.contains_source(entry['source']['source_id']):
        require(type(bound) is SharedSourceBindings and bound.stage_enabled is False
            and bound.native_file_id==runtime.owner.store.transport.binding.file_id)
        observed=json.loads(entry['native_snapshot_json'])
        require(bound.verify(entry['native_ref'],observed['page']['source'])['source']==entry['source'])
        return bound.expected_digest
    require(service.source(json.loads(entry['native_snapshot_json'])['page']['source'],native_ref=entry['native_ref'])==entry['source'])
    runtime._fresh(entry['source'])
    return digest(dict(mode='existing-normal-owner-source',source=entry['source'],
        native_file_id=runtime.owner.store.transport.binding.file_id,review_binding=runtime.review.binding))


def scope(runtime,plan):
    return dict(schema=SCOPE,native_file_id=runtime.owner.store.transport.binding.file_id,
        entry_digest=digest(plan['entry']),registry_binding_digest=plan['registry_binding_digest'],
        source_binding_digest=plan['source_binding_digest'],review_binding_digest=digest(plan['review_binding']),
        effect=native_posting.effect(plan['native_plan']))


def check_intent(value,request,rid):
    from .receipt_purpose_owner import check_request
    require(type(value) is dict and value.get('schema')==SCHEMA)
    base={'schema','phase','before_request','before_row','plan','scope'};phase=value.get('phase')
    require(phase in {'writer_started','publishing','complete'} and
        (set(value) in (base,base|{'writing_row'}) if phase=='writer_started' else
         set(value)==base|{'writing_row','readback','result'}|({'finished_row'} if phase=='complete' else set())))
    before=value['before_request'];require('posting' not in before);check_request(before,rid)
    require(before['state']=='complete' and before['kind']=='pdf_accounting' and before['result']['state']=='検証済み・未記帳'
        and before['result']['issues']==[] and {k:v for k,v in request.items() if k!='posting'}==before)
    plan=native_posting.check_bundle(value['plan']);entry=plan['entry'];row=value['before_row'];bound=value['scope']
    require(set(bound)=={'schema','native_file_id','entry_digest','registry_binding_digest','source_binding_digest','review_binding_digest','effect'}
        and bound['schema']==SCOPE and type(bound['native_file_id']) is str
        and re.fullmatch('[A-Za-z0-9_-]{10,150}',bound['native_file_id']) and bound['entry_digest']==digest(entry)
        and bound['registry_binding_digest']==plan['registry_binding_digest'] and bound['source_binding_digest']==plan['source_binding_digest']
        and bound['review_binding_digest']==digest(plan['review_binding']) and bound['effect']==native_posting.effect(plan['native_plan']))
    require(entry['request_id']==rid and digest(entry)==before['entry_digest'] and digest(plan['snapshot'])==before['snapshot_digest']
        and entry['native_ref']==before['native_ref'] and entry['case_id']==before['case_id']
        and row[:5]==[rid,entry['case_id'],entry['source']['source_id'],entry['source']['version'],entry['source']['sha256']]
        and json.loads(row[5])==plan['snapshot'] and row[6]==before['snapshot_digest'] and row[7:9]==['検証中',''])
    if 'writing_row' in value:
        writing=value['writing_row'];require(writing[:7]==row[:7] and writing[7]=='記帳照合中'
            and json.loads(writing[8])==native_posting.writing_result(rid,row[6],plan))
    if phase!='writer_started':
        proof=value['readback'];require(set(proof)=={'plan_digest','native_plan_digest','ledger_digest','registry_digest','exact_readback','write_count'}
            and proof['plan_digest']==plan['digest'] and proof['native_plan_digest']==plan['native_plan']['digest']
            and native_posting._hash(proof['ledger_digest']) and native_posting._hash(proof['registry_digest'])
            and proof['exact_readback'] is True and proof['write_count']==bound['effect']['expense_rows']+2
            and value['result']==native_posting.posted_result(rid,row[6],plan,proof))
    if phase=='complete':
        finished=value['finished_row'];require(finished[:7]==row[:7] and finished[7]=='記帳済み' and json.loads(finished[8])==value['result'])


def initialize_execution(execution,runtime,native,bound_scope,plan,port,bound,authority):
    normal_context(runtime);native_posting.check_bundle(plan)
    require(native is runtime.owner.store and port is runtime.review and authority is runtime.writer.authority
        and bound_scope==scope(runtime,plan) and bound is runtime.purpose_services._get('pdf').shared_sources
        and source_fingerprint(runtime,plan['entry'])==plan['source_binding_digest'])
    execution.native,execution.scope,execution.plan=native,deepcopy(bound_scope),deepcopy(plan)
    execution.port,execution.bound,execution.authority=port,bound,authority
    execution.request_id=plan['entry']['request_id'];execution.claimed_registry_digest=None;execution.expected_claim=None


def execution_guard(execution):
    runtime=execution.normal_runtime;normal_context(runtime)
    request=execution.native.value['receipt_hosted_v1']['requests'][execution.request_id];intent=request['posting']
    check_intent(intent,request,execution.request_id)
    require(intent['schema']==SCHEMA and intent['phase']=='writer_started' and intent['plan']==execution.plan
        and intent['scope']==execution.scope and 'writing_row' in intent
        and execution.port.read(execution.request_id)==dict(entry=execution.plan['entry'],row=intent['writing_row'])
        and execution.plan['confirmation']['actor_id']==digest(execution.native.value['manifest']['owner_email'])
        and source_fingerprint(runtime,execution.plan['entry'])==execution.plan['source_binding_digest'])
    from .receipt_review_layout import supported_status
    status=execution.port.status();binding=execution.port.binding
    require(binding==execution.plan['review_binding'] and status.get('enabled') is True and status.get('stopped') is False
        and status.get('financial_write_count')==0 and supported_status(status)
        and status.get('binding')=={k:v for k,v in binding.items() if k!='deployment_id'})
    if execution.bound is not None and execution.bound.contains_source(execution.plan['entry']['source']['source_id']):
        require(all(status.get(k)==v for k,v in execution.bound.receiver_binding().items()))


def observe_financial(runtime):
    from types import SimpleNamespace
    from .google_clients import read_only_sheets_service
    from .receipt_parent_recovery import financial_observation
    return financial_view(financial_observation(SimpleNamespace(spreadsheet_id=runtime.writer.db.sid),read_only_sheets_service(),include_values=True))


def financial_view(observation):
    """Normal accounting footprint: the SAME seven tables and book properties.

    A concurrent family intake can grow its nonfinancial queue grid. That is
    outside receipt accounting. Historical fixed-scope observations and their
    comparator remain untouched; no financial-table property is excluded.
    """
    from .receipt_parent_recovery import TABLES
    require(observation['financial_sha256']==digest(observation['values'])
        and observation['financial_metadata_sha256']==digest(observation['metadata']))
    value=deepcopy(observation)
    value['metadata']['sheets']=[s for s in value['metadata']['sheets'] if s['properties']['title'] in TABLES]
    require(len(value['metadata']['sheets'])==len(TABLES)
        and {s['properties']['title'] for s in value['metadata']['sheets']}==TABLES)
    value['financial_metadata_sha256']=digest(value['metadata'])
    return value


def post_claimed(runtime,rid,state,entry,claimed,validation_result,validation):
    normal_context(runtime)
    from .receipt_confirmation import closed_intake_metadata
    source=entry['source'];native=runtime.owner.store
    require(not any(s['source_id']==source['source_id'] or s['sha256']==source['sha256'] for s in native.value['manifest']['sources'])
        and not any(r['source']['source_id']==source['source_id'] or r['source']['sha256']==source['sha256'] for r in state['records'].values()))
    for key,item in native.value.get('confirmation_items',{}).items():
        if item['source']['source_id']==source['source_id'] or item['source']['sha256']==source['sha256']:
            require(closed_intake_metadata(key,item,source))
    db=runtime.writer.db;service=runtime.purpose_services._get('pdf')
    plan=native_posting.prepare(runtime,entry,db=db,observe_financial=lambda:observe_financial(runtime),normal_claimed=claimed)
    require(plan['confirmation']==validation['native_proposal']['registration_evidence']['confirmation'])
    bound_scope=scope(runtime,plan);request=state['requests'][rid]
    request.update(state='complete',result=deepcopy(validation_result))
    intent=dict(schema=SCHEMA,phase='writer_started',before_request=deepcopy(request),before_row=deepcopy(claimed),plan=plan,scope=bound_scope)
    def save():
        request['posting']=deepcopy(intent);check_intent(intent,request,rid);runtime.owner.save(state)
    normal_context(runtime);save()
    writing=runtime.review.writing(rid,claimed,native_posting.writing_result(rid,claimed[6],plan));intent['writing_row']=writing;save()
    runner=native_posting.open_runner(service,db,apply=True)
    execution=native_posting.RegisteredPDFExecution(native,bound_scope,plan,port=runtime.review,bound=service.shared_sources,
        authority=runtime.writer.authority,normal_runtime=runtime)
    execution.guard();answer=runner.post_registered(execution,apply=True)
    expected=bound_scope['effect']
    require(answer==dict(status='imported',write=1,items=expected['expense_rows'],total=expected['total']))
    from .pdf_intake_runner import exact_readback,ledger_snapshot
    execution.guard();native_posting.verify_financial(plan,observe_financial(runtime))
    require(exact_readback(db,plan['native_plan'],plan['before_ledger_digest'])=='complete')
    proof=dict(plan_digest=plan['digest'],native_plan_digest=plan['native_plan']['digest'],ledger_digest=digest(ledger_snapshot(db)),
        registry_digest=digest(runner.store.load()),exact_readback=True,write_count=expected['expense_rows']+2)
    intent.update(phase='publishing',readback=proof,result=native_posting.posted_result(rid,claimed[6],plan,proof));save()
    normal_context(runtime);require(source_fingerprint(runtime,entry)==plan['source_binding_digest'])
    finished=runtime.review.finish(rid,writing,intent['result'])
    normal_context(runtime);require(runtime.review.read(rid)==dict(entry=entry,row=finished)
        and digest(runner.store.load())==proof['registry_digest'] and source_fingerprint(runtime,entry)==plan['source_binding_digest']
        and exact_readback(db,plan['native_plan'],plan['before_ledger_digest'])=='complete')
    native_posting.verify_financial(plan,observe_financial(runtime))
    intent.update(phase='complete',finished_row=finished);save()
    return deepcopy(intent['result'])
