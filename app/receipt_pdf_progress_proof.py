"""Read-only reconstruction of completed normal PDF metadata progress.

No AI, Drive/Sheets client, writer, registration or fence mutation is exposed.
The separately approved record binds the actual pre-run and failed snapshots.
"""
from copy import deepcopy
import json

from .drive_run_state import StateError
from .page_receipt_model import digest

SCHEMA = 'receipt-pdf-metadata-progress-parent-reconciliation-v1'
INTAKE = 'receipt-pdf-completed-intake-parent-reconciliation-v1'


def require(value):
    if not value:
        raise StateError('receipt_pdf_progress_reconciliation_changed')


def _permission_order(shape):
    # Google may reorder these order-independent ranges when appending a case.
    # Preserve every range and duplicate, protected ID, editor and other field.
    for protection in shape.get('protectedRanges',[]):
        if 'unprotectedRanges' in protection:
            protection['unprotectedRanges'].sort(key=lambda v:json.dumps(v,sort_keys=True,separators=(',',':')))
    return shape


def canonical_view(book, grid, catalog):
    """Keep every cell, dimension property and sheet/catalog attribute.

    Horizontal API chunks repeat identical row metadata. Empty API objects and
    chunk boundaries have no cell value; conflicting or unknown shapes reject.
    """
    require(type(book) is dict and type(grid) is list and grid and type(catalog) is dict)
    cells, rows, columns = {}, {}, {}
    shape = None
    def add(target, key, value):
        if value:
            require(key not in target or target[key] == value)
            target[key] = deepcopy(value)
    for part in grid:
        require(set(part) == {'spreadsheetId', 'sheets'} and part['spreadsheetId'] == book['spreadsheetId']
                and len(part['sheets']) == 1)
        sheet = part['sheets'][0]
        current = {k:v for k,v in sheet.items() if k != 'data'}
        if shape is None:
            shape = deepcopy(current)
        else:
            require(current == shape)
        for block in sheet.get('data', []):
            require(not set(block) - {'startRow','startColumn','rowData','rowMetadata','columnMetadata'})
            start_row, start_col = block.get('startRow', 0), block.get('startColumn', 0)
            require(type(start_row) is int and type(start_col) is int and min(start_row,start_col) >= 0)
            for row_i,row in enumerate(block.get('rowData', []), start_row):
                require(not set(row) - {'values'})
                for col_i,cell in enumerate(row.get('values', []), start_col):
                    require(type(cell) is dict)
                    add(cells, (row_i,col_i), cell)
            for index,value in enumerate(block.get('rowMetadata', []), start_row):
                add(rows,index,value)
            for index,value in enumerate(block.get('columnMetadata', []), start_col):
                add(columns,index,value)
    return dict(book=deepcopy(book),sheet=_permission_order(shape),cells=[[r,c,v] for (r,c),v in sorted(cells.items())],
                row_metadata=[[i,v] for i,v in sorted(rows.items())],
                column_metadata=[[i,v] for i,v in sorted(columns.items())],catalog=deepcopy(catalog))


def _delete_ranges(value, column, sheet_id):
    """Invert only one inserted case column, including dimension locations."""
    if type(value) is list:
        return [_delete_ranges(v,column,sheet_id) for v in value]
    if type(value) is not dict:
        return deepcopy(value)
    result = {}
    for key,item in value.items():
        if key == 'unprotectedRanges':
            require(type(item) is list)
            kept = [r for r in item if not (r.get('sheetId',0) == sheet_id
                    and r.get('startColumnIndex',0) == column and r.get('endColumnIndex') == column+1)]
            result[key] = [_delete_ranges(r,column,sheet_id) for r in kept]
        else:
            result[key] = _delete_ranges(item,column,sheet_id)
    if result.get('sheetId',0) == sheet_id:
        for key in ('startColumnIndex','endColumnIndex'):
            if key in result:
                require(type(result[key]) is int)
                if result[key] > column:
                    result[key] -= 1
        if result.get('dimension') == 'COLUMNS':
            for key in ('startIndex','endIndex'):
                if key in result:
                    require(type(result[key]) is int)
                    if result[key] > column:
                        result[key] -= 1
    return result


def previous_view(view, case_ids, request_ids):
    """Remove only the declared new draft columns and catalog suffix rows."""
    before = deepcopy(view)
    require(len(case_ids) == len(set(case_ids)) == len(request_ids) <= 3)
    headers = {}
    for row,col,cell in before['cells']:
        if row != 0 or col <= 0:
            continue
        value = cell.get('effectiveValue',cell.get('userEnteredValue',{}))
        require('errorValue' not in value)
        value = next(iter(value.values()),'')
        if type(value) is str and value:
            require(value not in headers)
            headers[value] = col
    require(all(case in headers for case in case_ids))
    columns = sorted((headers[case] for case in case_ids), reverse=True)
    if columns:
        end = max(headers.values())
        require(sorted(columns) == list(range(end-len(columns)+1,end+1)))
    sheet_id = before['sheet']['properties']['sheetId']
    for column in columns:
        require(column > 0 and column < before['sheet']['properties']['gridProperties']['columnCount'])
        before['cells'] = [[r,c-(c>column),_delete_ranges(v,column,sheet_id)]
                           for r,c,v in before['cells'] if c != column]
        before['column_metadata'] = [[c-(c>column),_delete_ranges(v,column,sheet_id)]
                                    for c,v in before['column_metadata'] if c != column]
        before['row_metadata'] = [[r,_delete_ranges(v,column,sheet_id)] for r,v in before['row_metadata']]
        before['sheet'] = _delete_ranges(before['sheet'],column,sheet_id)
        before['sheet']['properties']['gridProperties']['columnCount'] -= 1
        matches = [s for s in before['book']['sheets'] if s['properties']['sheetId'] == sheet_id]
        require(len(matches) == 1)
        matches[0]['properties']['gridProperties']['columnCount'] -= 1
    count = len(request_ids)
    if count:
        values = before['catalog']['valueRanges'][0]['values']
        require(len(values) > count)
        suffix = values[-count:]
        require(all(type(row) is list and len(row) >= 5 for row in suffix))
        entries = [json.loads(row[4]) for row in suffix]
        require({e['request_id'] for e in entries} == set(request_ids)
                and {e['case_id'] for e in entries} == set(case_ids))
        del values[-count:]
    before['sheet'] = _permission_order(before['sheet'])
    return before


def native_before(root, record):
    """Every old Root key, record, input, UUID and history must reconstruct."""
    from .receipt_work_window import PROGRESS,progress
    from .receipt_purpose_owner import check_request
    require(digest(root) == record['native_logical_sha256'])
    before = deepcopy(root)
    requests = before['receipt_hosted_v1']['requests']
    for rid in record['new_request_ids']:
        require(rid in requests)
        request = requests[rid]
        check_request(request,rid)
        require(request['state'] == 'draft' and request['phase'] == 'intake'
                and request['kind'] in {'pdf_accounting','pdf_structure','pdf_metadata'} and 'posting' not in request)
        requests.pop(rid)
    if record['progress_present']:
        before[PROGRESS] = deepcopy(record['before_progress'])
    else:
        require(record['before_progress'] is None)
        before.pop(PROGRESS,None)
    require(digest(before) == record['before_native_logical_sha256'])
    old,current = progress(before),progress(root)
    require(set(old['pages']) <= set(current['pages']))
    return before


def registry_before(registry, record):
    """Only new analysis of an untouched observed normal page is admissible."""
    require(digest(registry) == record['registry_after_sha256'])
    before = deepcopy(registry)
    previous = record['previous_pages']
    if record['schema']==INTAKE:
        require(previous=={} and record['registry_before_sha256']==record['registry_after_sha256']
                and 1<=len(record['new_request_ids'])<=3
                and all(u.get('intent')is None or u['intent'].get('status')=='complete'
                    for page in registry['pages'].values()for u in page['units'].values()))
        return before  # No analysis, status, UNKNOWN or registry byte is changed.
    require(type(previous) is dict and 1 <= len(previous) <= 3)
    for key,old in previous.items():
        require(key in registry['pages'])
        current = registry['pages'][key]
        require(old['status'] == 'observed' and old['analysis'] == {} and old['units'] == {}
                and current['status'] == 'units_observed' and type(current['analysis']) is dict
                and current['analysis'] and 1 <= len(current['units']) <= 100
                and {k:v for k,v in old.items() if k not in {'status','analysis','units'}}
                    == {k:v for k,v in current.items() if k not in {'status','analysis','units'}})
        for unit in current['units'].values():
            require(unit['status'] in {'needs_review','needs_human_completion'}
                    and unit['intent'] is unit['readback'] is unit['posting_authority'] is None
                    and not any(unit['candidate'].get(k) for k in ('ui_projected','posting','confirmation_journal')))
        before['pages'][key] = deepcopy(old)
    before['generation'] -= 2*len(previous)
    require(digest(before) == record['registry_before_sha256'])
    require(all(u.get('intent') is None or u['intent'].get('status') == 'complete'
                for page in registry['pages'].values() for u in page['units'].values()))
    return before


def verify(root, registry, book, grid, catalog, record):
    """Prove both saved progress and unchanged old evidence; grants no write."""
    from .pdf_intake_registry import RegistryStore
    from .pdf_intake_authority import canonical
    from .receipt_purpose_owner import observe_pdf
    from .receipt_review_purposes import check_case
    from .receipt_work_window import progress
    before_root = native_before(root,record)
    registry_before(registry,record)
    sources = {registry['pages'][key]['page']['source']['source_file_id'] for key in record['previous_pages']}
    class Captured:
        def read_versioned(self):
            return canonical(registry),'"metadata-proof-read-only"'
    store = RegistryStore(Captured(),registry['anchor'])
    require(store.load() == registry)
    entries = {json.loads(row[4])['request_id']:json.loads(row[4])
               for row in catalog['valueRanges'][0].get('values',[])[1:] if len(row)>4}
    cases = []
    for rid in record['new_request_ids']:
        request = root['receipt_hosted_v1']['requests'][rid]
        require(rid in entries)
        entry = check_case(entries[rid]);ref = request['native_ref']
        require(ref['namespace'] == 'pdf_registry' and request['entry_digest'] == digest(entry)
                and entry['native_ref'] == ref and entry['case_id'] == request['case_id'])
        observed = observe_pdf(store,request['kind'],ref['key'])
        require(digest(observed) == ref['snapshot_digest'])
        source = observed.get('source') or observed['page']['source']
        require(entry['source']['source_id'] == source['source_file_id']
                and entry['source']['sha256'] == source['source_content_hash'])
        sources.add(source['source_file_id']);cases.append(entry['case_id'])
    require(sources == set(record['source_ids']))
    for sid in sources:
        pages = [p for p in registry['pages'].values() if p['page']['source']['source_file_id'] == sid]
        require(pages and len(pages) == pages[0]['page']['source']['page_count']
                and {p['page']['page_number'] for p in pages} == set(range(1,len(pages)+1))
                and all(p['page']['source'] == pages[0]['page']['source']
                    and p['page']['automatic_classification'] == 'normal' and p['page']['observation_complete'] is True
                    and p['page']['clearly_sensitive'] is False and p['page'].get('human_page_kind') not in {'medical','payroll','unknown'}
                    and p['status'] not in {'analysis_started','privacy_observation_changed'} for p in pages))
    old,current = progress(before_root),progress(root)
    known = {p['page']['source']['source_file_id'] for p in registry['pages'].values()}
    for key in ('scan','pdf'):
        if current[key] != old[key]:
            require(current[key] in known)
    for sid,key in current['pages'].items():
        if old['pages'].get(sid) != key:
            require(key in registry['pages'] and registry['pages'][key]['page']['source']['source_file_id'] == sid)
    current_view = canonical_view(book,grid,catalog)
    require(digest(previous_view(current_view,cases,record['new_request_ids'])) == record['before_ui_sha256'])
    require(store.load() == registry)
