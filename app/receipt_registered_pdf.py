"""Existing owner-Script registration -> existing native item evidence.

This is validation evidence, never an OIDC identity, AI capability or financial
grant. The caller claimed the SAME registration, or observes its completed
zero-write validation without claiming/replaying it. No native save,
authority issue, original bytes, writer, network credential or retry is added.
"""
from dataclasses import asdict
from datetime import datetime
import json

from .drive_run_state import StateError
from .page_receipt_model import digest


def require(value):
    if not value:raise StateError('pdf_native_registered_owner_evidence_changed')


def validate(runtime,rid,entry,claimed):
    from .receipt_hosted_review import OwnerReviewPort
    from .receipt_reimport_production import ReimportStore
    from .receipt_purpose_owner import NativePurposeServices,SCHEMA
    from .receipt_pdf_review import PDFReviews
    from .receipt_review_layout import supported_status
    from .receipt_review_purposes import check_case,validate_snapshot
    from .receipt_item_confirmation import ConfirmedItems
    from . import receipt_item_review as native
    check_case(entry)
    require(entry['kind']=='pdf_accounting' and entry['purpose']=='ACCOUNTING_POST' and not entry['hold_reason'])
    store=runtime.owner.store;port=runtime.review;services=runtime.purpose_services
    require(type(store) is ReimportStore and type(port) is OwnerReviewPort and type(services) is NativePurposeServices)
    require(type(runtime.native_apply) is bool and store.transport.read()==store.payload)
    state=store.value['receipt_hosted_v1'];request=state['requests'].get(rid)
    require(state['enabled'] is True and state['stopped'] is False
        and type(state['financial_write_enabled']) is bool
        and (state['financial_write_enabled'] is False or runtime.native_apply is True)
        and type(request) is dict and request.get('schema')==SCHEMA and request.get('state') in {'started','complete'}
        and request.get('phase')=='registration' and request.get('kind')==entry['kind'] and 'posting' not in request
        and request.get('entry_digest')==digest(entry) and request.get('native_ref')==entry['native_ref']
        and request.get('case_id')==entry['case_id'] and entry['request_id']==rid)
    require(type(claimed) is list and len(claimed)==10)
    if request['state']=='started':
        require(claimed[7:9]==['検証中',''] and 'result' not in request)
    else:
        from .receipt_hosted import ReceiptOwner
        ReceiptOwner(store,financial_apply=runtime.native_apply).read() # Observations retain every owner fence.
        result=request.get('result')
        require(type(result) is dict and result.get('state')=='検証済み・未記帳' and result.get('issues')==[]
            and result.get('posting_authority') is False and result.get('financial_write_count')==0
            and result.get('request_id')==rid and result.get('purpose')==entry['purpose']
            and result.get('snapshot_digest')==request['snapshot_digest']
            and claimed[7]=='検証済み・未記帳' and json.loads(claimed[8])==result)
    snapshot=json.loads(claimed[5]);validate_snapshot(snapshot,entry)
    require(claimed[:5]==[rid,entry['case_id'],entry['source']['source_id'],entry['source']['version'],entry['source']['sha256']]
        and digest(snapshot)==claimed[6]==request['snapshot_digest'])
    binding=getattr(port,'binding',None)
    require(type(binding) is dict and set(binding)=={'script_id','deployment_id','owner_email','spreadsheet_id','folder_id'}
        and binding['script_id']==port.script_id and binding['deployment_id']==port.deployment_id
        and binding['owner_email']==store.value['manifest']['owner_email'])
    def fresh_receiver():
        status=port.status()
        require(type(status) is dict and status.get('enabled') is True and status.get('stopped') is False
            and status.get('financial_write_count')==0 and supported_status(status)
            and status.get('binding')=={k:v for k,v in binding.items() if k!='deployment_id'}
            and port.read(rid)==dict(entry=entry,row=claimed) and store.transport.read()==store.payload)
    fresh_receiver()
    service=services._get('pdf');require(type(service) is PDFReviews)
    observed=service.observe(entry)
    first=service.validate(snapshot,entry)
    proposal=first.get('native_proposal');require(type(proposal) is dict and proposal.get('posting_authority') is False)
    record=service.store.load()['pages'][observed['page_key']]['units'][observed['unit_id']]['candidate']['record']
    categories=service.read_categories()
    current=native.check_snapshot(proposal['snapshot'],native.card(record,categories=categories))
    try:
        registered=datetime.fromisoformat(claimed[9].replace('Z','+00:00'))
        require(registered.tzinfo is not None);verified_at=int(registered.timestamp());require(verified_at>0)
    except (TypeError,ValueError,AttributeError):
        raise StateError('pdf_native_registered_owner_evidence_changed') from None
    evidence=dict(method='existing_owner_script_frozen_registration_v1',request_id=rid,
        script_id=port.script_id,deployment_id=port.deployment_id,entry_digest=digest(entry),
        registration_snapshot_digest=claimed[6],native_snapshot_digest=digest(proposal['snapshot']),
        native_ref=entry['native_ref'],actor_id=digest(binding['owner_email']),verified_at=verified_at)
    confirmation=ConfirmedItems(rid,record['digest'],digest(proposal['snapshot']),digest(current),
        digest(record['legacy']['identity']),evidence['actor_id'],verified_at,digest(evidence))
    result=service.validate(snapshot,entry,confirmation=confirmation)
    services.observe(entry);fresh_receiver()
    require(result['posting_authority'] is False and result['financial_write_count']==0 and result['native_apply'] is False
        and result['ai_authority'] is False and result['source_action_authority'] is False)
    result['native_proposal']['registration_evidence']=dict(evidence=evidence,confirmation=asdict(confirmation),
        financial_authority=False,ai_authority=False)
    return result
