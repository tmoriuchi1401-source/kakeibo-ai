"""Evidence-bound completion of old analysis-only reservations.

No age-based release, unknown transport retry, Unit/registration/financial or
original writer. A trusted maintenance packet names completed rejections and
pins ALL current native/registry/accounting state. Every old reservation stays
exactly reconstructable in the existing registry's bounded outcome history.
"""
from copy import deepcopy
import json,re
from .drive_run_state import StateError
from .page_receipt_model import digest
from .pdf_analysis_outcomes import finish_known,CAUSES

KEY='review_known_pdf_analysis_outcomes'
SCHEMA='receipt-known-pdf-analysis-outcomes-v1'


def require(value):
    if not value:raise StateError('pdf_analysis_reconciliation_changed')


def checked(value):
    try:
        require(type(value)is dict and set(value)=={'schema','approval_reference','root_digest','registry_digest','financial_digest','entries'})
        require(value['schema']==SCHEMA and type(value['approval_reference'])is str and 1<=len(value['approval_reference'])<=300)
        require(all(re.fullmatch('[a-f0-9]{64}',value[k])for k in ('root_digest','registry_digest','financial_digest')))
        require(type(value['entries'])is list and 1<=len(value['entries'])<=50)
        for e in value['entries']:
            require(type(e)is dict and set(e)=={'page_key','reservation_digest','run_id','sha','finished_at','cause','evidence_digest'})
            require(all(re.fullmatch('[a-f0-9]{64}',e[k])for k in ('page_key','reservation_digest','evidence_digest'))
                and re.fullmatch('[a-f0-9]{40}',e['sha'])and type(e['run_id'])is int and e['run_id']>0
                and type(e['finished_at'])is int and e['finished_at']>0)
            require(e['cause']in CAUSES)
        require(len({e['page_key']for e in value['entries']})==len(value['entries']))
    except (KeyError,TypeError,ValueError):raise StateError('pdf_analysis_reconciliation_changed')from None
    return deepcopy(value)


def configuration(env):
    try:
        owner=json.loads(env.get('GOOGLE_RECEIPT_OWNER_TOKEN_JSON','null'))
    except (TypeError,ValueError):raise StateError('pdf_analysis_reconciliation_changed')from None
    return checked(owner[KEY])if type(owner)is dict and KEY in owner else None


def reconcile(store,root,packet,*,financial_digest,verify_source,guard,apply=False):
    packet=checked(packet);guard();before=store.load()
    require(digest(root)==packet['root_digest']and digest(before)==packet['registry_digest']and financial_digest()==packet['financial_digest'])
    state=root['receipt_hosted_v1'];require(state['financial_write_enabled']is True and not state['stopped'])
    proposed=deepcopy(before);sources=set()
    for entry in packet['entries']:
        record=before['pages'][entry['page_key']];page=record['page'];sid=page['source']['source_file_id']
        require(digest(record)==entry['reservation_digest']and record['status']=='analysis_started'and not record['analysis']and not record['units'])
        pages=[p for p in before['pages'].values()if p['page']['source']['source_file_id']==sid]
        require(len(pages)==page['source']['page_count']and {p['page']['page_number']for p in pages}==set(range(1,len(pages)+1)))
        require(all(p['page']['source']==page['source']and p['page']['automatic_classification']=='normal'
            and p['page']['observation_complete']and not p['page']['clearly_sensitive']
            and p['page'].get('human_page_kind')not in {'medical','payroll','unknown'}
            and p['status']!='privacy_observation_changed'for p in pages))
        require(all(u.get('intent')is None or u['intent'].get('status')=='complete'for p in pages for u in p['units'].values()))
        provenance={k:entry[k]for k in ('run_id','sha','evidence_digest')}
        proposed['pages'][entry['page_key']]=finish_known(record,entry['cause'],entry['finished_at'],provenance=provenance)
        sources.add(sid)
    for sid in sorted(sources):verify_source(sid)
    guard();require(store.load()==before and financial_digest()==packet['financial_digest'])
    if not apply:return dict(reconciled=0,eligible=len(packet['entries']),registry_write=0)
    proposed['generation']+=1;store.save(proposed)
    require(store.load()==proposed)
    return dict(reconciled=len(packet['entries']),registry_write=1,financial_write=0,original_operations=0,
        old_reservations_archived=True,unproven_UNKNOWN_pages_unchanged=True)


def execute(env,settings,native,metadata,authority,packet):
    from .pdf_intake_production import Context
    from .google_clients import read_only_sheets_service
    from .receipt_parent_recovery import financial_observation
    from .receipt_source_identity import pdf_original
    from .receipt_hosted_writer import ProductionReceiptAuthority
    from .drive_receipts import receipt_intake_exclusions
    require(type(authority)is ProductionReceiptAuthority)
    authority.check();context=Context(env,settings,None,writable=True,remote_proof=False)
    excluded=set(receipt_intake_exclusions(env.get('RECEIPT_INTAKE_EXCLUDED_SOURCE_IDS')))
    def guard():
        authority.check();require(native.transport.read()==native.payload)
    def verify(sid):
        require(sid not in excluded)
        pages=[r for r in context.store.load()['pages'].values()if r['page']['source']['source_file_id']==sid]
        source=pages[0]['page']['source']
        candidates=[v['source']for v in native.value.get('receipt_source_identity_baselines_v1',{}).values()
            if v['source']['source_id']==sid and v['source']['sha256']==source['source_content_hash']and v['source']['classification']=='unknown']
        require(len(candidates)==1)
        original=pdf_original(native.value,candidates[0]);metadata(original,context.config['registry']['inbox_id'])
    return reconcile(context.store,native.value,packet,
        financial_digest=lambda:financial_observation(settings,read_only_sheets_service())['financial_sha256'],
        verify_source=verify,guard=guard,apply=True)
