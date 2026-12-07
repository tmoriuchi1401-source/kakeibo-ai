"""Default-OFF kind answers to the existing native PDF registry.

Uses the existing owner/ScriptLock, common production parent and registry CAS.
A kind answer is never an AI grant, a grouping decision or a posting grant.
Analyzed/owned Units are preserved; changing their page kind needs reconciliation.
"""
from copy import deepcopy
import json
from .drive_run_state import StateError
from .page_receipt_model import digest
from .pdf_intake_authority import validate_page,review_identity,page_key

SCHEMA='receipt-pdf-metadata-application-v1'
KEY='review_pdf_metadata_application'


def require(value):
    if not value:raise StateError('receipt_pdf_metadata_unknown_no_retry')


def checked_config(value):
    require(type(value) is dict and set(value)=={'schema','approval_reference'} and value['schema']==SCHEMA
        and type(value['approval_reference']) is str and 0<len(value['approval_reference'])<=1000)
    return deepcopy(value)


def configuration(env):
    try:value=json.loads(env.get('GOOGLE_RECEIPT_OWNER_TOKEN_JSON','null'))
    except (ValueError,TypeError):raise StateError('receipt_pdf_metadata_unknown_no_retry') from None
    if type(value) is not dict or KEY not in value:return None
    require(not any(k in value for k in ('review_only_plan','review_normal_cutover','review_manual_posting',
        'review_pdf_posting','review_column_cutover','review_column_restore','review_validation_reconciliation',
        'review_draft_reconciliation','review_source_binding_installation','review_shared_source_intake_reconciliation'))
        and value.get('review_shared_source_migration',False) is False)
    return checked_config(value[KEY])


def change(before,chosen):
    """Pure native update; no permission is minted and no Unit is regenerated."""
    page=validate_page(before['page'])
    require(chosen in {'general_receipt','medical','payroll','unknown'})
    if before['status'] in {'analysis_started','privacy_observation_changed','partial_or_unknown'}:
        raise StateError('receipt_pdf_metadata_unknown_no_retry')
    from .pdf_intake_registry import TERMINAL
    if any(unit['status'] not in TERMINAL|{'units_observed','needs_review','needs_human_completion'}
            or unit['intent'] is not None and unit['intent'].get('status')!='complete'
            for unit in before['units'].values()):
        raise StateError('receipt_pdf_metadata_unknown_no_retry')
    if chosen=='general_receipt' and (page['automatic_classification'] in {'medical','payroll'}
            or page['human_page_kind'] in {'medical','payroll'} or page['clearly_sensitive']):
        raise ValueError('pdf_sensitive_kind_cannot_be_generalized')
    # Retain a prior sensitive decision even through an intermediate UNKNOWN;
    # otherwise medical -> unknown -> general would erase the sticky boundary.
    if page['human_page_kind'] in {'medical','payroll'} and chosen!=page['human_page_kind']:
        raise ValueError('pdf_sensitive_native_kind_reconciliation_required')
    # An unchanged answer must not invalidate existing analysis, IDs or claims.
    if page['human_page_kind']==chosen:return deepcopy(before)
    if before['units'] or before['analysis'] or before['authority'] or before['status']!='observed':
        raise ValueError('pdf_existing_native_kind_reconciliation_required')
    after=deepcopy(before);new=after['page']
    new['human_page_kind']=chosen;new['authority_revision']+=1
    new['review_identity']=review_identity(new);validate_page(new)
    require(page_key(new)==page_key(page))
    return after


def check_intent(record,request,rid):
    from .receipt_review_purposes import check_case,validate_snapshot
    from .pdf_intake_registry import validate,SCHEMA as REGISTRY
    try:
        require(type(record) is dict and set(record)=={'schema','phase','config','entry','row','binding',
            'registry_anchor','before','after','source_binding_digest'} and record['schema']==SCHEMA
            and record['phase'] in {'started','applying','verified','complete'} and 'posting' not in request)
        checked_config(record['config']);entry=record['entry'];row=record['row'];check_case(entry)
        require(entry['kind']=='pdf_metadata' and entry['purpose']=='METADATA_REVIEW' and not entry['hold_reason']
            and entry['request_id']==rid and request['kind']==entry['kind'] and request['purpose']==entry['purpose']
            and request['case_id']==entry['case_id'] and request['entry_digest']==digest(entry)
            and request['native_ref']==entry['native_ref'] and type(row) is list and len(row)==10
            and row[:5]==[rid,entry['case_id'],entry['source']['source_id'],entry['source']['version'],entry['source']['sha256']]
            and row[7:9]==['検証中',''] and digest(json.loads(row[5]))==row[6]==request['snapshot_digest'])
        inputs=validate_snapshot(json.loads(row[5]),entry)
        kinds={'一般（非医療）':'general_receipt','医療':'medical','給与':'payroll','判断不可':'unknown'}
        require(inputs['action']=='種類を確認' and record['after']==change(record['before'],kinds[inputs['kind']]))
        key=entry['native_ref']['key'];before=record['before']
        require(page_key(before['page'])==key and json.loads(entry['native_snapshot_json'])==dict(
            page_key=key,page=before['page'],record_digest=digest(before)))
        for candidate in (before,record['after']):
            validate(dict(schema=REGISTRY,anchor=record['registry_anchor'],generation=0,pages={key:candidate}),record['registry_anchor'])
        b=record['binding']
        require(type(b) is dict and set(b)=={'script_id','deployment_id','owner_email','spreadsheet_id','folder_id'}
            and all(type(v) is str and v for v in b.values()) and len(record['source_binding_digest'])==64)
        require((record['phase']=='complete' and request['state']=='complete' and request['phase']=='registration'
            and request['result']['state']=='検証済み・未記帳' and request['result']['issues']==[])
            or (record['phase']!='complete' and request['state']=='started' and request['phase']=='registration' and 'result' not in request))
        return record
    except (KeyError,TypeError,ValueError,AttributeError):raise StateError('receipt_pdf_metadata_unknown_no_retry') from None


def context(runtime,entry,row):
    from .receipt_hosted_review import OwnerReviewPort
    from .receipt_hosted_writer import NativeReceiptWriter,ProductionReceiptAuthority
    from .receipt_reimport_production import ReimportStore
    from .receipt_purpose_owner import NativePurposeServices
    from .receipt_pdf_review import PDFReviews
    from .receipt_review_layout import supported_status
    from .receipt_normal_pdf_posting import source_fingerprint
    config=checked_config(runtime.pdf_metadata_application);store=runtime.owner.store;port=runtime.review
    require(type(store) is ReimportStore and type(port) is OwnerReviewPort and type(runtime.writer) is NativeReceiptWriter
        and type(runtime.writer.authority) is ProductionReceiptAuthority and type(runtime.purpose_services) is NativePurposeServices
        and type(runtime.native_apply) is bool and runtime.owner.financial_apply is runtime.native_apply
        and runtime.legacy_migration is False and entry['kind']=='pdf_metadata' and not entry['hold_reason'])
    state=store.value['receipt_hosted_v1'];request=state['requests'][entry['request_id']]
    require(state['enabled'] is True and state['stopped'] is False and 'review_only_plan' not in state
        and type(state['financial_write_enabled']) is bool and (not state['financial_write_enabled'] or runtime.native_apply)
        and request['state']=='started' and request['phase']=='registration' and request['entry_digest']==digest(entry)
        and request['snapshot_digest']==row[6] and store.transport.read()==store.payload)
    runtime.writer.authority.check();status=port.status();binding=port.binding
    require(status.get('enabled') is True and status.get('stopped') is False and supported_status(status)
        and status.get('financial_write_count')==0 and status.get('processing_count')==1
        and binding['script_id']==port.script_id and binding['deployment_id']==port.deployment_id
        and binding['owner_email']==store.value['manifest']['owner_email']
        and status.get('binding')=={k:v for k,v in binding.items() if k!='deployment_id'}
        and port.read(entry['request_id'])==dict(entry=entry,row=row))
    service=runtime.purpose_services._get('pdf');require(type(service) is PDFReviews)
    fingerprint=source_fingerprint(runtime,entry)
    bound=runtime.purpose_services._source_bindings(entry)
    if bound is not None:require(all(status.get(k)==v for k,v in bound.receiver_binding().items()))
    if 'application' in request:
        record=check_intent(request['application'],request,entry['request_id'])
        require(record['config']==config and record['binding']==binding and record['registry_anchor']==service.store.anchor
            and record['source_binding_digest']==fingerprint)
    return config,service,fingerprint


def prepare(runtime,rid,entry,row,validation):
    if runtime.pdf_metadata_application is None or entry['kind']!='pdf_metadata' or validation['issues'] or validation['state']!='検証済み・未記帳':return None
    config,service,fingerprint=context(runtime,entry,row);service.observe(entry)
    key=entry['native_ref']['key'];before=service.store.load()['pages'][key]
    after=change(before,validation['native_proposal']['human_page_kind'])
    # A historical binding names its exact old native snapshot. Do not silently
    # rebind it after a changed kind; an unchanged answer preserves that identity.
    if after!=before and runtime.purpose_services._source_bindings(entry) is not None:
        raise ValueError('pdf_shared_kind_native_reconciliation_required')
    record=dict(schema=SCHEMA,phase='started',config=config,entry=deepcopy(entry),row=deepcopy(row),binding=deepcopy(runtime.review.binding),
        registry_anchor=service.store.anchor,before=before,after=after,source_binding_digest=fingerprint)
    check_intent(record,runtime.owner.store.value['receipt_hosted_v1']['requests'][rid],rid)
    return record


def apply(runtime,rid,state,record):
    entry,row=record['entry'],record['row'];config,service,fingerprint=context(runtime,entry,row)
    require(config==record['config'] and fingerprint==record['source_binding_digest'] and runtime.review.binding==record['binding']
        and service.store.anchor==record['registry_anchor'] and 'application' not in state['requests'][rid])
    key=entry['native_ref']['key'];before=service.store.load();require(before['pages'][key]==record['before'])
    state['requests'][rid]['application']=deepcopy(record);runtime.owner.save(state)
    # The existing opener supplies the SAME conditional native registry only.
    from .receipt_pdf_posting import open_runner
    from .receipt_hosted_writer import ReadOnlyFinancialDB
    native=service.store
    if record['after']!=record['before']:
        runner=open_runner(service,ReadOnlyFinancialDB(runtime.writer.db),apply=True);native=runner.store
    require(native is service.store and native.anchor==record['registry_anchor'] and native.load()==before)
    config,_,fingerprint=context(runtime,entry,row)
    require(config==record['config'] and fingerprint==record['source_binding_digest'])
    state['requests'][rid]['application']['phase']='applying';runtime.owner.save(state)
    context(runtime,entry,row);require(native.load()==before)
    after=deepcopy(before)
    if record['after']!=record['before']:
        after['pages'][key]=deepcopy(record['after']);after['generation']+=1
        native.save(after)  # Strong If-Match and independent exact readback.
    require(native.load()==after)
    context(runtime,entry,row)
    state['requests'][rid]['application']['phase']='verified';runtime.owner.save(state)


def completed_projection(entry,previous,native):
    """Recognize only the exact proven after-image; never restage an old answer."""
    if entry['kind']!='pdf_metadata' or not previous:return False
    try:
        for request in previous:
            record=request.get('application')
            if type(record) is not dict or record.get('schema')!=SCHEMA:return False
            check_intent(record,request,record['entry']['request_id'])
            if record['phase']!='complete' or record['entry']['case_id']!=entry['case_id']:return False
            key=entry['native_ref']['key'];after=record['after']
            if native['pages'].get(key)!=after:return False
            if entry['source']!=record['entry']['source']:return False
            if json.loads(entry['native_snapshot_json'])!=dict(page_key=key,page=after['page'],record_digest=digest(after)):return False
        return True
    except (KeyError,TypeError,ValueError,StateError):return False
