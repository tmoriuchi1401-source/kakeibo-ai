"""Pure bounded reconstruction of normal PDF intake metadata; no IO or grants."""
from copy import deepcopy
import json

from .drive_run_state import StateError
from .page_receipt_model import digest
from .receipt_pdf_progress_proof import canonical_view, previous_view


def require(value):
    if not value:raise StateError('receipt_pdf_intake_reconciliation_changed')


def original_root(root, record):
    from .receipt_purpose_owner import check_request
    require(digest(root)==record['native_logical_sha256'])
    before=deepcopy(root);requests=before['receipt_hosted_v1']['requests']
    pending=record['entry']['request_id']
    for rid in record['new_request_ids']:
        require(rid in requests);request=requests.pop(rid);check_request(request,rid)
        require(request['schema']=='receipt-native-review-request-v1' and request['phase']=='intake'
            and request['kind']in {'pdf_accounting','pdf_structure'}
            and request['state']==('started'if rid==pending else'draft')
            and set(request)=={'schema','state','phase','kind','purpose','case_id','native_ref','entry_digest','snapshot_digest'})
    require(digest(before)==record['before_native_logical_sha256'])
    old_cases={r.get('case_id')for r in requests.values()}
    old_refs={(r.get('kind'),r.get('native_ref',{}).get('key'))for r in requests.values()}
    for rid in record['new_request_ids']:
        request=root['receipt_hosted_v1']['requests'][rid]
        require(request['case_id']not in old_cases and (request['kind'],request['native_ref']['key'])not in old_refs)
    return before


def grouping(view):
    from .receipt_review_layout import foldable_ranges
    sheet_id=view['sheet']['properties']['sheetId']
    book=next(s for s in view['book']['sheets']if s['properties']['sheetId']==sheet_id)
    affected={i for start,end in foldable_ranges()for i in range(start,end)}
    return dict(sheet=deepcopy(view['sheet'].get('rowGroups',[])),book=deepcopy(book.get('rowGroups',[])),
        hidden=[[i,v['hiddenByUser']]for i,v in view['row_metadata']if i in affected and 'hiddenByUser'in v])


def previous_grouping(prior,current,before):
    """Invert only the existing intake's independently predicted expansion."""
    from .receipt_existing_parent_recovery import intake_group_expansion
    from . import receipt_review_layout as layout
    require(type(before)is dict and set(before)=={'sheet','book','hidden'}
        and type(before['hidden'])is list and len(before['hidden'])<=10000)
    hidden={}
    for pair in before['hidden']:
        require(type(pair)is list and len(pair)==2 and type(pair[0])is int and 0<=pair[0]<10000
            and pair[0]not in hidden and (pair[1]is None or type(pair[1])is bool))
        hidden[pair[0]]=pair[1]
    cells={(r,c):v for r,c,v in current['cells']};sid=prior['sheet']['properties']['sheetId']
    expanded=set()
    for name,after in [('sheet',prior['sheet']),('book',next(s for s in prior['book']['sheets']if s['properties']['sheetId']==sid))]:
        old=dict(properties=dict(sheetId=sid),rowGroups=deepcopy(before[name]))
        expanded.update(intake_group_expansion(cells,current['catalog'],old,after,layout))
    rows={i:deepcopy(value)for i,value in prior['row_metadata']}
    for i in expanded:
        row=rows.setdefault(i,{})
        require(row.get('hiddenByUser',False)is False)
        if hidden.get(i)is None:row.pop('hiddenByUser',None)
        else:row['hiddenByUser']=hidden[i]
        if not row:rows.pop(i)
    prior['row_metadata']=[[i,v]for i,v in sorted(rows.items())]
    return prior


def verify(root,registry,book,grid,catalog,record,*,delivered):
    """Keep every old native key, cell, UUID, input, formula and history."""
    from .pdf_intake_registry import RegistryStore,TERMINAL
    from .pdf_intake_authority import canonical
    from .receipt_purpose_owner import observe_pdf
    from .receipt_review_purposes import check_case
    from .receipt_source_operation import verify_intake_view
    from . import receipt_source_identity as identity
    original_root(root,record)
    require(digest(registry)==record['registry_sha256']==record['before_registry_sha256'])
    class Captured:
        def read_versioned(self):return canonical(registry),'"intake-proof-read-only"'
    store=RegistryStore(Captured(),registry['anchor'])
    require(store.load()==registry)
    pending=record['entry']['request_id'];entries={}
    for row in catalog['valueRanges'][0].get('values',[])[1:]:
        require(type(row)is list and len(row)>4)
        entry=json.loads(row[4]);rid=entry['request_id'];require(rid not in entries);entries[rid]=entry
    require(len(entries)==record['case_count']+int(delivered))
    require((pending in entries)is delivered)
    visible=[];sources=set()
    for rid in record['new_request_ids']:
        request=root['receipt_hosted_v1']['requests'][rid]
        entry=record['entry']if rid==pending else entries.get(rid)
        require(type(entry)is dict);check_case(entry)
        require(entry['request_id']==rid and request['entry_digest']==digest(entry)
            and request['snapshot_digest']==entry['baseline_digest'] and entry['native_ref']==request['native_ref']
            and entry['case_id']==request['case_id'] and entry['purpose']==request['purpose']
            and entry['kind']==request['kind'] and entry['source']['classification']in {'normal','unknown'})
        ref=entry['native_ref'];require(ref['namespace']=='pdf_registry')
        observed=observe_pdf(store,entry['kind'],ref['key'])
        require(digest(observed)==ref['snapshot_digest'] and json.loads(entry['native_snapshot_json'])==observed)
        source=observed['source']if entry['kind']=='pdf_structure'else observed['page']['source']
        require(source['source_file_id']==entry['source']['source_id'] and source['source_content_hash']==entry['source']['sha256']
            and identity.lookup(root,entry['source'])is not None)
        historical=[v.get('source',v)for v in root['manifest'].get('sources',[])]
        historical += [v.get('source',{})for v in root['receipt_hosted_v1']['records'].values()]
        require(source['source_file_id']not in root.get('records',{})and not any(
            old.get('source_id')==source['source_file_id']or old.get('sha256')==source['source_content_hash']for old in historical))
        sources.add(source['source_file_id'])
        if entry['kind']=='pdf_accounting':
            unit=registry['pages'][observed['page_key']]['units'][observed['unit_id']]
            require(unit['status']not in TERMINAL and unit['intent']is unit['readback']is unit['posting_authority']is None
                and not any(unit['candidate'].get(k)for k in ('ui_projected','posting','confirmation_journal')))
        if rid!=pending or delivered:
            require(verify_intake_view(catalog,(book,grid),dict(case_id=entry['case_id'],request_id=rid,entry_digest=digest(entry)))==entry)
            visible.append(entry)
    for sid in sources:
        pages=[p for p in registry['pages'].values()if p['page']['source']['source_file_id']==sid]
        require(pages and len(pages)==pages[0]['page']['source']['page_count']
            and {p['page']['page_number']for p in pages}==set(range(1,len(pages)+1))
            and all(p['page']['source']==pages[0]['page']['source'] and p['page']['automatic_classification']=='normal'
                and p['page']['observation_complete']is True and p['page']['clearly_sensitive']is False
                and p['page'].get('human_page_kind')not in {'medical','payroll','unknown'}
                and p['status']not in {'analysis_started','privacy_observation_changed'}for p in pages))
        require(all(u['intent']is None or u['intent'].get('status')=='complete'for p in pages for u in p['units'].values()))
    current=canonical_view(book,grid,catalog)
    prior=previous_view(current,[e['case_id']for e in visible],[e['request_id']for e in visible])
    prior=previous_grouping(prior,current,record['grouping_before'])
    require(digest(prior)==record['before_ui_sha256'] and store.load()==registry)
    return record['entry']
