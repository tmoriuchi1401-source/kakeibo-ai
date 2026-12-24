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
AUTOMATIC_LINK='receipt-native-pdf-purchase-link-v1'


def require(value):
    if not value:raise StateError('receipt_normal_pdf_unknown_no_retry')


def normal_context(runtime,*,financial=True):
    """Planning retains the hosted owner/STOP fences without money rights.

    Every effect caller keeps the default financial requirement. A readonly
    runtime must have both native and owner apply disabled; this does not
    create a permit, claim a request or enable the receiver.
    """
    from .receipt_purpose_owner import NativePurposeServices
    from .receipt_hosted_writer import NativeReceiptWriter,ProductionReceiptAuthority,ReviewOnlyReceiptAuthority
    from .receipt_hosted_review import OwnerReviewPort
    require(type(financial)is bool)
    state=runtime.owner.store.value['receipt_hosted_v1']
    write_mode=(runtime.native_apply is True and runtime.owner.financial_apply is True
        and state['financial_write_enabled']is True)
    read_mode=(financial is False and runtime.native_apply is False and runtime.owner.financial_apply is False
        and state['financial_write_enabled']is False)
    require((write_mode or read_mode)
        and runtime.legacy_migration is False and state['enabled'] is True and state['stopped'] is False
        and type(state['financial_write_enabled'])is bool and 'review_only_plan' not in state
        and type(runtime.writer) is NativeReceiptWriter and (type(runtime.writer.authority) is ProductionReceiptAuthority
            or read_mode and type(runtime.writer.authority)is ReviewOnlyReceiptAuthority)
        and type(runtime.review) is OwnerReviewPort and type(runtime.purpose_services) is NativePurposeServices
        and runtime.writer.db.sid==runtime.owner.store.spreadsheet_id)
    runtime.writer.authority.check()
    require(runtime.owner.store.transport.read()==runtime.owner.store.payload)


def has_unit_review(runtime,uid):
    return any(r.get('native_ref',{}).get('key')==uid
        for r in runtime.owner.store.value['receipt_hosted_v1']['requests'].values())


def link_existing_unit(runtime,runner,key,uid,original):
    """Untouched native Unit -> existing purchase planner/writer, spending +0."""
    from .pdf_intake_runner import ledger_source_id
    from .pdf_review_fields import original_uri
    from .receipt_item_review import fields,evaluate
    from .receipt_purchase_link import existing_purchase,MODE
    from .receipt_plan.models import ReceiptResult
    from uuid import uuid4
    normal_context(runtime);require(not has_unit_review(runtime,uid))
    record=runner.store.load()['pages'][key];page=record['page'];unit=record['units'][uid]
    if unit['intent']is not None:raise StateError('pdf_registered_reconciliation_required')
    require(page['automatic_classification']=='normal'and page['observation_complete']and not page['clearly_sensitive']
        and record['status']not in {'analysis_started','privacy_observation_changed'}and unit['intent']is None
        and unit['posting_authority']is None and not unit['candidate'].get('ui_projected')
        and not unit['candidate'].get('posting')and not unit['candidate'].get('confirmation_journal'))
    candidate=unit['candidate'];identity=candidate['record']['legacy']['identity'];manifest=candidate['manifest']
    require(identity['receipt_unit_id']==uid and manifest['page_key']==key and manifest['source']==page['source']
        and identity['source_file_id']==original['source_id']==page['source']['source_file_id']
        and identity['source_content_hash']==original['sha256']==page['source']['source_content_hash']
        and identity['page_number']==page['page_number']and identity['stable_page_identity']==page['stable_page_identity'])
    validation=evaluate(candidate['record'],fields(candidate['record']),runner.db.categories())
    if validation['status']!='ready_to_confirm':return None
    parsed=ReceiptResult.model_validate(validation['parsed'])
    if existing_purchase(runner.db,parsed)is None:return None
    if runner.unit_limit is not None and runner.written>=runner.unit_limit:return dict(status='unit_limit',write=0)
    source=dict(original,source_id=ledger_source_id(uid),classification='normal',transaction_kind='purchase')
    uri=original_uri(original['source_id'],page['page_number']);plan=runtime.writer.prepare(parsed,source,uri,receipt_uri=uri,pdf_purchase_only=True)
    # The existing writer uses tuple row pairs; the native registry persists
    # JSON arrays. Pin the exact wire representation before reserving it.
    plan=json.loads(json.dumps(plan,ensure_ascii=False))
    require(plan.get('mode')==MODE and [t for t,row in plan['rows']]==['レシート','取込データ']
        and plan['rows'][0][1][5]==uri and plan['parsed']==validation['parsed'])
    return apply_purchase_link(runtime,runner,key,uid,original,record,plan,str(uuid4()))


def prepare_registered_link(runtime,parsed,uid,page,stamp,original):
    """Same native purchase planner, with the registered Unit's stable stamp."""
    from .receipt_plan.models import ReceiptResult
    from .receipt_hosted_writer import NativeReceiptWriter
    from .pdf_intake_runner import ledger_source_id
    from .pdf_review_fields import original_uri
    from .receipt_purchase_link import MODE
    require(original['source_id']==page['source']['source_file_id']
        and original['sha256']==page['source']['source_content_hash'])
    source=dict(original,source_id=ledger_source_id(uid),classification='normal',transaction_kind='purchase')
    writer=NativeReceiptWriter(runtime.writer.db,runtime.writer.authority,
        clock=lambda:stamp,readers=runtime.writer.readers)
    uri=original_uri(original['source_id'],page['page_number'])
    plan=json.loads(json.dumps(writer.prepare(ReceiptResult.model_validate(parsed),source,uri,receipt_uri=uri,pdf_purchase_only=True),ensure_ascii=False))
    if plan.get('mode')!=MODE:return None
    operations=[dict(table=title,rows=[row for t,row in plan['rows'] if t==title])
        for title in ('レシート','支出明細','取込データ')]
    return dict(operations=operations,digest=digest(operations),total=parsed['total'],receipt_count=1,
        item_count=0,import_count=1,purchase_link=plan)


def post_registered_link(execution,runner,key,uid,record,validation):
    runtime=execution.normal_runtime;require(runtime is not None)
    expected=prepare_registered_link(runtime,validation['parsed'],uid,record['page'],record['units'][uid]['candidate']['prepared_at'],execution.plan['entry']['source'])
    require(expected is not None);execution.authorize(runner,key,uid,record,expected)
    source=execution.plan['entry']['source']
    result=apply_purchase_link(runtime,runner,key,uid,source,record,expected['purchase_link'],execution.request_id,execution=execution)
    require(result['linked_existing'] and result['spending_delta']==0)
    return dict(status='imported',write=1,items=0,total=expected['total'])


def apply_purchase_link(runtime,runner,key,uid,original,record,plan,request_id,*,execution=None):
    """One shared durable native link intent; no retry or new writer."""
    normal_context(runtime)
    unit=record['units'][uid];candidate=unit['candidate'];page=record['page'];source=plan['source']
    require(unit['intent'] is None and unit['posting_authority'] is None
        and (runner.unit_limit is None or runner.written<runner.unit_limit))
    if execution is None:runner.gate().authorize(page)
    else:execution.guard()
    runtime._fresh(original);normal_context(runtime)
    latest=runner.store.load();require(latest['pages'][key]==record)
    intent=dict(schema=AUTOMATIC_LINK,request_id=request_id,source=deepcopy(original),unit_id=uid,candidate_digest=candidate['record']['digest'],
        plan=plan,status='claimed',claimed_at=runner.clock(),posting_binding=None)
    latest['pages'][key]['units'][uid]['intent']=deepcopy(intent);latest['generation']+=1
    try:runner.store.save(latest)
    except Exception:raise StateError('pdf_registered_reconciliation_required')from None
    runner.written+=1
    claimed=deepcopy(latest['pages'][key])
    def guard(current_plan):
        normal_context(runtime);runtime._fresh(original)
        require(current_plan==plan and runner.store.load()['pages'][key]==claimed)
        if execution is None:runner.gate().authorize(page)
        else:execution.guard()
    try:
        result=runtime.writer.apply(plan,verify_intent=guard);guard(plan)
        require(result['exact_readback']is True and result['write_count']==2
            and result['spending_delta']==result['additional_expense_rows']==0
            and runtime.writer.reconcile(plan)[0]=='written')
        latest=runner.store.load();require(latest['pages'][key]==claimed)
        saved=latest['pages'][key]['units'][uid];saved['status']='reconciled_existing';saved['intent']['status']='complete'
        saved['readback']=dict(result,receipt_id='R-'+source['source_id'],import_id='receipt:'+source['source_id'],verified_at=runner.clock())
        latest['generation']+=1;runner.store.save(latest)
        require(runner.store.load()==latest);normal_context(runtime);runtime._fresh(original)
    except Exception:raise StateError('pdf_registered_reconciliation_required')from None
    return dict(status='imported',write=1,linked_existing=True,spending_delta=0,items=len(plan['parsed']['items']),total=plan['parsed']['total'])


def source_fingerprint(runtime,entry):
    from .receipt_pdf_review import PDFReviews
    from .receipt_shared_sources import SharedSourceBindings
    service=runtime.purpose_services._get('pdf');require(type(service) is PDFReviews)
    bound=service.shared_sources
    if bound is not None and bound.contains_source(entry['source']['source_id']):
        require(type(bound) is SharedSourceBindings and bound.stage_enabled is False
            and bound.native_file_id==runtime.owner.store.transport.binding.file_id)
        observed=json.loads(entry['native_snapshot_json'])
        from .receipt_pdf_prepared_items import source_ref
        require(bound.verify(source_ref(entry['native_ref'],observed),observed['page']['source'])['source']==entry['source'])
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
    from .category_navigation import WORKFLOW
    navigation=[s['properties'] for s in value['metadata']['sheets'] if s['properties']['title']==WORKFLOW]
    if navigation:
        require(len(navigation)==1)
        value['category_navigation']=dict(sheetId=navigation[0]['sheetId'],title=WORKFLOW)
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
            from .receipt_inbox_confirmation import metadata_history
            require(closed_intake_metadata(key,item,source) or metadata_history(key,item,source,runtime.inbox_confirmation))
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
