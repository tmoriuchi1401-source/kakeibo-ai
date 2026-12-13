"""Registered owner kind narrowing; no AI, financial writer or original action.

Default OFF. A separately approved owner configuration, normal-inbox ownership,
the existing common parent and exact live Script registration are required.
Legacy/shared questions and existing native medical cases are not adopted.
"""
from copy import deepcopy
from hashlib import sha256
import json,re

from .drive_run_state import StateError
from .page_receipt_model import digest
from .receipt_confirmation import review_id,medical_waiting_item,closed_intake_item,INTAKE_CLOSED_NO_EFFECT_REASON

SCHEMA='registered-intake-kind-v1'
KEY='review_intake_kind_application'
PHASES={'started','applying','verified','complete'}


def require(value):
    if not value:raise StateError('receipt_intake_application_unknown_no_retry')


def text(value):return json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=True,allow_nan=False)


def checked_config(value):
    require(type(value) is dict and set(value)=={'schema','approval_reference'} and value['schema']==SCHEMA
        and type(value['approval_reference']) is str and 0<len(value['approval_reference'])<=1000)
    return deepcopy(value)


def configuration(env):
    try:info=json.loads(env.get('GOOGLE_RECEIPT_OWNER_TOKEN_JSON','null'))
    except (ValueError,TypeError):raise StateError('receipt_intake_application_unknown_no_retry') from None
    if type(info) is not dict or KEY not in info:return None
    require(not any(k in info for k in ('review_only_plan','review_normal_cutover','review_manual_posting','review_pdf_posting',
        'review_column_cutover','review_column_restore','review_validation_reconciliation','review_draft_reconciliation',
        'review_source_binding_installation','review_shared_source_intake_reconciliation'))
        and info.get('review_shared_source_migration',False) is False)
    return checked_config(info[KEY])


def changes(before,key,kind):
    require(type(before) is dict and before.get('kind')=='intake' and before.get('status')=='waiting'
        and before.get('inputs')==['']*8 and key==review_id('intake',before['source']) and kind in {'医療','対象外','一般（非医療）'}
        and (before['source']['mime_type'] in {'image/png','image/jpeg','image/jpg'}
             or kind=='一般（非医療）' and before['source']['mime_type']=='application/pdf'))
    if kind=='一般（非医療）':
        require(before.get('gate',{}).get('classification') in {'unknown','sensitive_unknown'})
        # Retain the old UNKNOWN observation and empty native inputs verbatim.
        # The authenticated frozen answer remains in the application history;
        # fresh normal intake must still pass its own privacy/ownership gates.
        item=deepcopy(before);item.update(status='closed_machine',reason=INTAKE_CLOSED_NO_EFFECT_REASON)
        return {key:item},None
    if before.get('gate',{}).get('classification')=='payroll' and kind=='医療':raise ValueError('intake_payroll_kind_cannot_be_medical')
    item=deepcopy(before);item['inputs'][7]=kind
    after={key:closed_intake_item(item,kind)};followup=None
    if kind=='医療':
        medical=medical_waiting_item(before['source'],before['folder_id']);mid=review_id('medical',before['source'])
        after[mid]=medical;followup=dict(namespace='receipt_confirmation',key=mid,snapshot_digest=digest(medical))
    return after,followup


def check_intent(record,request,rid):
    """Pure durable fence validation; an archived record is never a grant."""
    from .receipt_review_purposes import check_case,validate_snapshot
    try:
        require(type(record) is dict and set(record)=={'schema','phase','config','request_id','entry_json','registration_json',
            'binding','before_native_sha256','after_items_json','followup_ref'} and record['schema']==SCHEMA
            and record['phase'] in PHASES and record['request_id']==rid and 'posting' not in request)
        checked_config(record['config'])
        entry=json.loads(record['entry_json']);row=json.loads(record['registration_json']);check_case(entry)
        require(entry['kind']=='intake' and entry['purpose']=='METADATA_REVIEW' and not entry['hold_reason']
            and request['kind']==entry['kind'] and request['purpose']==entry['purpose'] and request['case_id']==entry['case_id']
            and request['entry_digest']==digest(entry) and request['native_ref']==entry['native_ref']
            and entry['request_id']==rid and type(row) is list and len(row)==10
            and row[:5]==[rid,entry['case_id'],entry['source']['source_id'],entry['source']['version'],entry['source']['sha256']]
            and row[7:9]==['検証中',''] and digest(json.loads(row[5]))==row[6]==request['snapshot_digest'])
        inputs=validate_snapshot(json.loads(row[5]),entry);before=json.loads(entry['native_snapshot_json'])
        require(inputs['action']=='種類を確認' and inputs['kind'] in {'医療','対象外','一般（非医療）'})
        after,followup=changes(before,entry['native_ref']['key'],inputs['kind'])
        require(json.loads(record['after_items_json'])==after and record['followup_ref']==followup
            and re.fullmatch('[a-f0-9]{64}',record['before_native_sha256']))
        binding=record['binding']
        require(type(binding) is dict and set(binding)=={'script_id','deployment_id','owner_email','spreadsheet_id','folder_id'}
            and all(type(binding[k]) is str and re.fullmatch('[A-Za-z0-9_-]{10,150}',binding[k]) for k in binding if k!='owner_email')
            and type(binding['owner_email']) is str and '@' in binding['owner_email'] and binding['folder_id']==before['folder_id'])
        require((record['phase']=='complete' and request['state']=='complete' and request['phase']=='registration'
            and request['result']['state']=='検証済み・未記帳' and request['result']['issues']==[])
            or (record['phase']!='complete' and request['state']=='started' and request['phase']=='registration' and 'result' not in request))
        return record
    except (KeyError,TypeError,ValueError,AttributeError):raise StateError('receipt_intake_application_unknown_no_retry') from None


def context(runtime,entry,row):
    from .receipt_hosted_review import OwnerReviewPort
    from .receipt_hosted_writer import NativeReceiptWriter,ProductionReceiptAuthority
    from .receipt_reimport_production import ReimportStore
    from .receipt_purpose_owner import NativePurposeServices
    from .receipt_intake_review import IntakeReviews
    from .receipt_review_layout import supported_status
    from .receipt_review_purposes import validate_snapshot
    config=checked_config(runtime.intake_application);store=runtime.owner.store;port=runtime.review
    require(type(store) is ReimportStore and type(port) is OwnerReviewPort and type(runtime.writer) is NativeReceiptWriter
        and type(runtime.writer.authority) is ProductionReceiptAuthority and type(runtime.purpose_services) is NativePurposeServices
        and type(runtime.native_apply) is bool and runtime.owner.financial_apply is runtime.native_apply
        and runtime.legacy_migration is False and entry['kind']=='intake'
        and entry['purpose']=='METADATA_REVIEW' and not entry['hold_reason'])
    state=store.value['receipt_hosted_v1'];rid=entry['request_id'];request=state['requests'][rid]
    require(state['enabled'] is True and state['stopped'] is False
        and type(state['financial_write_enabled']) is bool
        and (state['financial_write_enabled'] is False or runtime.native_apply is True)
        and 'review_only_plan' not in state and request['state']=='started' and request['phase']=='registration'
        and request['entry_digest']==digest(entry) and request['snapshot_digest']==row[6]
        and store.transport.read()==store.payload)
    runtime.writer.authority.check()
    status=port.status();binding=getattr(port,'binding',None)
    require(type(binding) is dict and status.get('enabled') is True and status.get('stopped') is False
        and status.get('financial_write_count')==0 and status.get('processing_count')==1 and supported_status(status)
        and binding.get('script_id')==port.script_id and binding.get('deployment_id')==port.deployment_id
        and binding.get('owner_email')==store.value['manifest']['owner_email']
        and status.get('binding')=={k:v for k,v in binding.items() if k!='deployment_id'}
        and port.read(rid)==dict(entry=entry,row=row))
    service=runtime.purpose_services._get('intake')
    require(type(service) is IntakeReviews and service.service.store is store
        and runtime.purpose_services._source_bindings(entry) is None)
    before=json.loads(entry['native_snapshot_json']);key=entry['native_ref']['key'];source=before['source']
    require(binding['folder_id']==before['folder_id'] and service.source(key,before)==entry['source'])
    runtime._fresh(entry['source'])
    require(runtime.source_owner_check is not None and runtime.source_owner_check(source) is False
        and runtime.pdf_owner_check is not None and runtime.pdf_owner_check(source) is True)
    historical=list(store.value['manifest']['sources'])+list(state['records'].values())
    require(source['source_id'] not in store.value['records'] and not any(
        old.get('source',old).get('source_id')==source['source_id'] or old.get('source',old).get('sha256')==source['sha256'] for old in historical))
    validate_snapshot(json.loads(row[5]),entry)
    return config,service,before


def prepare(runtime,rid,entry,row,validation):
    if runtime.intake_application is None or entry['kind']!='intake' or validation['issues'] or validation['state']!='検証済み・未記帳':return None
    from .receipt_review_purposes import validate_snapshot
    inputs=validate_snapshot(json.loads(row[5]),entry)
    if inputs['action']!='種類を確認' or inputs['kind'] not in {'医療','対象外','一般（非医療）'}:return None
    # General only retires a kind question. A PDF still needs fresh privacy,
    # page/Unit ownership and grouping in the unchanged normal intake.
    if (json.loads(entry['native_snapshot_json'])['source']['mime_type']=='application/pdf'
            and inputs['kind']!='一般（非医療）'):return None
    config,service,before=context(runtime,entry,row)
    require(service.observe(entry['native_ref']['key'])==before)
    source=before['source'];key=entry['native_ref']['key']
    require(not any(k!=key and (item['source']['source_id']==source['source_id'] or item['source']['sha256']==source['sha256'])
        for k,item in runtime.owner.store.value.get('confirmation_items',{}).items()))
    after,followup=changes(before,key,inputs['kind'])
    record=dict(schema=SCHEMA,phase='started',config=config,request_id=rid,entry_json=text(entry),registration_json=text(row),
        binding=deepcopy(runtime.review.binding),before_native_sha256=sha256(runtime.owner.store.payload).hexdigest(),
        after_items_json=text(after),followup_ref=followup)
    check_intent(record,runtime.owner.store.value['receipt_hosted_v1']['requests'][rid],rid)
    return record


def apply(runtime,rid,state,record):
    """Reserve then save exactly once; every uncertain phase keeps started."""
    entry=json.loads(record['entry_json']);row=json.loads(record['registration_json']);store=runtime.owner.store
    config,service,before=context(runtime,entry,row);require(config==record['config'])
    require(service.observe(entry['native_ref']['key'])==before and 'application' not in state['requests'][rid])
    request=state['requests'][rid];request['application']=deepcopy(record);runtime.owner.save(state)
    context(runtime,entry,row);require(service.observe(entry['native_ref']['key'])==before)
    after=json.loads(record['after_items_json']);require(all(k==entry['native_ref']['key'] or k not in store.value.get('confirmation_items',{}) for k in after))
    request['application']['phase']='applying';whole=deepcopy(store.value);whole['receipt_hosted_v1']=deepcopy(state)
    whole.setdefault('confirmation_items',{}).update(deepcopy(after));store.save(whole)
    context(runtime,entry,row)
    from .receipt_reimport_production import ReimportStore
    fresh=ReimportStore(store.transport,store.expected_digest,store.spreadsheet_id)
    require(fresh.payload==store.payload and all(fresh.value['confirmation_items'].get(k)==v for k,v in after.items()))
    request['application']['phase']='verified';runtime.owner.save(state)


def stage_followups(runtime,*,case_pacer=None):
    """A new medical case can be handed off after a proven completed kind answer.

    Recovery stages only that new case; it never repeats the old registration,
    native kind save or a possibly delivered intake.
    """
    if runtime.intake_application is None:return 0
    checked_config(runtime.intake_application)
    state=runtime.owner.read();result=0
    for rid,request in list(state['requests'].items()):
        record=request.get('application')
        if record is None:continue
        check_intent(record,request,rid);ref=record['followup_ref']
        if ref is None:continue
        existing=[r for r in runtime.owner.store.value['receipt_hosted_v1']['requests'].values() if r.get('native_ref')==ref]
        if existing:
            require(all(r.get('kind')=='medical' for r in existing));continue
        entry=json.loads(record['entry_json']);before=json.loads(entry['native_snapshot_json'])
        if case_pacer is None:
            from .sheets import SheetsReadPacer
            case_pacer=SheetsReadPacer(interval=61)
        # Reuse the common owner's quota cooldown, with fresh native/authority
        # checks after waiting; never retry an uncertain intake command.
        case_pacer();case_pacer()
        from .receipt_scan_questions import stage
        rows=[dict(kind='medical',native_ref=deepcopy(ref),source=deepcopy(before['source']),folder_id=before['folder_id'])]
        result+=stage(runtime,rows,before['folder_id'])
        if result:return result  # At most one new medical case per invocation.
    return result
