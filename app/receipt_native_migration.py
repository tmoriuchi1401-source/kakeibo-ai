"""Bounded staging of fixed native references through the existing owner.

No ordinary inbox admission, legacy judgment application, financial authority,
AI, source action or replay. Every old native input/history remains upstream.
"""
from copy import deepcopy

from .drive_run_state import StateError
from .page_receipt_model import digest
from . import receipt_review_purposes as p

STAGE_LIMIT=2


def inventory(services,bound):
    """Resolve keys from native inventories, never from a column or a prefix."""
    from .receipt_shared_sources import SharedSourceBindings,all_bindings
    from .receipt_pdf_review import PDFReviews
    from .receipt_purpose_owner import NativePurposeServices,observe_pdf
    from .receipt_intake_review import IntakeReviews
    from .pdf_intake_registry import TERMINAL
    if type(services) is not NativePurposeServices or type(bound) is not SharedSourceBindings:
        raise StateError('review_purpose_native_connection_unavailable')
    rows=[];legacy_rows=None
    for binding in all_bindings(bound._plan()):
        for stored in binding['native_refs']:
            ref={k:stored[k] for k in ('namespace','key','snapshot_digest')};key=ref['key']
            if ref['namespace']=='receipt_confirmation':
                service=services._get('intake')
                if type(service) is not IntakeReviews:raise StateError('review_purpose_native_connection_unavailable')
                old=service.service.items.get(key)
                if type(old) is not dict or old.get('kind') not in {'medical','intake'}:
                    raise StateError('review_purpose_native_snapshot_changed')
                observed=deepcopy(old);source=old['source'];kind=old['kind']
                if legacy_rows is None:legacy_rows=service.service.ui_rows()
                ui=legacy_rows.get(key)
                if (ui is None or ui[1][7:15]!=old['inputs']
                        or ui[1][:2]+ui[1][3:7]!=old.get('presentation')):
                    raise StateError('review_purpose_native_snapshot_changed')
            else:
                service=services._get('pdf')
                if type(service) is not PDFReviews:raise StateError('review_purpose_native_connection_unavailable')
                registry=service.store.load()['pages'];units=[(pk,r) for pk,r in registry.items() if key in r['units']]
                candidates=(['pdf_structure'] if any(r['page']['source']['source_file_id']==key for r in registry.values()) else [])
                candidates+=(['pdf_metadata'] if key in registry else [])+(['pdf_accounting'] if units else [])
                if len(candidates)!=1:raise StateError('review_purpose_native_snapshot_changed')
                kind=candidates[0];observed=observe_pdf(service.store,kind,key)
                source=observed['source'] if kind=='pdf_structure' else observed['page']['source']
                if kind=='pdf_accounting' and units[0][1]['units'][key]['status'] in TERMINAL:
                    # Its full native digest is still checked below. Retain
                    # completed Units without issuing a fresh registration.
                    kind='completed'
            if (digest(observed)!=ref['snapshot_digest'] or digest(source)!=stored['source_digest']
                    or (source.get('source_id') or source.get('source_file_id'))!=binding['metadata']['id']):
                raise StateError('review_purpose_native_snapshot_changed')
            if kind=='completed':continue
            purpose=p.KINDS[kind][1];case_id='native:'+digest([ref['namespace'],key,purpose])[:40]
            rows.append(dict(kind=kind,native_ref=ref,case_id=case_id))
    if len({r['case_id'] for r in rows})!=len(rows):raise StateError('review_purpose_native_snapshot_changed')
    order={'medical':0,'intake':1,'pdf_structure':2,'pdf_metadata':3,'pdf_accounting':4}
    return sorted(rows,key=lambda r:(order[r['kind']],r['case_id']))


def make_entry(services,bound,row):
    from .receipt_purpose_owner import make_pdf_case
    key=row['native_ref']['key'];kind=row['kind']
    if kind=='medical':entry=p.make_medical_case(services._get('medical'),key,source_binding=bound)
    elif kind=='intake':entry=services._get('intake').make_case(key)
    else:entry=make_pdf_case(services._get('pdf'),kind,key)
    if entry['native_ref']!=row['native_ref'] or entry['case_id']!=row['case_id']:
        raise StateError('review_purpose_native_snapshot_changed')
    return entry


def stage_bound(runtime,bound,*,case_pacer=None):
    from .receipt_purpose_owner import stage
    state=runtime.owner.read()
    if (not bound.stage_enabled or runtime.legacy_migration is not True or runtime.native_apply
            or state['financial_write_enabled']):raise StateError('review_purpose_migration_requires_financial_off')
    rows=inventory(runtime.purpose_services,bound);pending=[]
    for row in rows:
        existing=[r for r in state['requests'].values() if r.get('case_id')==row['case_id']]
        if existing:
            if any(r.get('schema')!='receipt-native-review-request-v1' or r['native_ref']!=row['native_ref'] or r['kind']!=row['kind'] for r in existing):
                raise StateError('review_purpose_native_snapshot_changed')
            continue  # Reuse all old UUIDs, including validation rearm history.
        pending.append(row)
    for index,row in enumerate(pending[:STAGE_LIMIT]):
        if index and case_pacer is not None:case_pacer()
        stage(runtime,make_entry(runtime.purpose_services,bound,row))
        # Start the existing read-spacing window AFTER the first case's last
        # verification, so a second new case cannot share that burst. Never
        # retry the first command; all second-case guards run after the wait.
        if index==0 and case_pacer is not None:case_pacer()
    return min(len(pending),STAGE_LIMIT)
