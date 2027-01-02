"""Existing review-only hosted owner adapter; no financial or AI client."""
import json
from . import receipt_pdf_draft_refresh as p,receipt_pdf_draft_refresh_operator as operator
from . import receipt_pdf_draft_refresh_readback as readback,receipt_review_capacity_cutover as capacity
from .receipt_review_capacity_restore import current,source_digest


def run(settings,env,native,config,selected,*,authority,observer,port,observe,verify_source,apply):
    p.preflight(native,config,selected);authority.check()
    before,catalog,history=current(observer,after=True)
    target = selected.get('target_request_id')
    entries = [json.loads(row[4]) for row in catalog[1:]]
    if target is not None:
        entries = [entry for entry in entries if entry.get('request_id') == target]
        p.require(len(entries) == 1)
    from .receipt_purpose_owner import open_services
    service=open_services(settings,native,verify_source,env)._get('pdf')
    from .receipt_pdf_review import PDFReviews
    p.require(type(service)is PDFReviews);service.item_capacity=p.layout.MAX_ITEMS
    targets=[];owned=edited=deferred=0
    for entry in entries:
        if entry.get('kind')!='pdf_accounting'or entry.get('hold_reason')not in p.TECHNICAL:continue
        request=native.value['receipt_hosted_v1']['requests'].get(entry['request_id'])
        if type(request)is not dict or request.get('state')!='draft'or request.get('phase')!='intake':
            owned+=1;continue
        observed=p.observation(before,entry)
        if entry['hold_reason']==p.PREPARED_HOLD:
            from .receipt_pdf_prepared_items import fields as prepared_fields
            matched=[record for record in service.store.load()['pages'].values()if entry['native_ref']['key']in record['units']]
            if len(matched)!=1:owned+=1;continue
            record=matched[0];uid=entry['native_ref']['key']
            try:prepared_fields(uid,record['units'][uid],record['page'],service.read_categories())
            except p.StateError:owned+=1;continue
            if observed['formula_inputs']:edited+=1;continue
            try:p.preserved_row(entry,entry,observed['row'])
            except p.StateError:edited+=1;continue
        elif not observed['untouched']:edited+=1;continue
        if len(targets)>=32:deferred+=1;continue
        targets.append(p.prepare(service,entry,request,observed,capacity=p.layout.MAX_ITEMS))
    if not targets:
        p.require(target is None)
        return dict(found=0,written=0,needs_review=owned+edited+deferred,review_rows=0,unchanged=0,failure=0)
    batch=p.bundle(targets,config,selected,catalog_rows=catalog,request_rows=history,
        source_digest=source_digest(capacity.source_guard(before)))
    def status(enabled,stopped):
        value=observer.registration_status(targets[0]['entry']['request_id'])
        return value['registration_enabled']is enabled and value['backend_enabled']is enabled and value['stopped']is stopped
    result=operator.run(native,batch,capture=lambda:source_digest(capacity.source_guard(current(observer,after=True)[0])),
        observe=observe,guard=authority.check,port=port,
        verify=lambda value,on,stop:readback.independent(observer,value,before,catalog,history,on,stop),
        status=status,apply=apply)
    result['needs_review']+=owned+edited+deferred
    return result
