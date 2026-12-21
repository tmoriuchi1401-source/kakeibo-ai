"""Pure UI migration/restore plan. No clients, UUIDs, authority or writes.

The entire original CellData/metadata stays in the backup. Only supported UI
structure is projected; unexpected formulas, orphan drafts and unsupported
objects stop preparation. The caller must archive, lock and independently read
back before any separately approved production application.
"""
from copy import deepcopy
from . import receipt_review_layout as l
from .page_receipt_model import digest

# This operator restores archived row -> forty-slot cutovers. Capacity expansion
# has a different preimage and must not change the interpretation of this tool.
l=l.bound(l.PRIOR_ITEMS)

INPUT_FIELDS = ('userEnteredValue', 'userEnteredFormat', 'dataValidation', 'note', 'textFormatRuns', 'chipRuns')
METADATA_KEY = 'receipt_review_case_column_v1'


def scalar(cell):
    value=cell.get('effectiveValue',cell.get('userEnteredValue',{}))
    if not value:return ''
    if len(value)!=1 or next(iter(value)) not in {'stringValue','numberValue','boolValue'}:
        raise ValueError('column_migration_effective_value_required')
    return next(iter(value.values()))


def normalize(chunks):
    """Combine bounded native Sheets GET chunks, preserving every raw chunk."""
    if not chunks:raise ValueError('column_migration_backup_required')
    sheets=[x['sheets'][0] for x in chunks]
    if len({x['spreadsheetId'] for x in chunks})!=1:raise ValueError('column_migration_source_changed')
    props=sheets[0]['properties'];grid=props['gridProperties']
    if props['title']!='確認' or grid['columnCount']!=l.PREFIX_WIDTH or grid['rowCount']>1000:
        raise ValueError('column_migration_source_layout')
    cells=[[{} for _ in range(grid['columnCount'])] for _ in range(grid['rowCount'])]
    row_metadata=[{} for _ in cells];column_metadata=[{} for _ in range(grid['columnCount'])]
    for sheet in sheets:
        if sheet['properties']!=props:raise ValueError('column_migration_source_changed')
        for data in sheet.get('data',[]):
            sr,sc=data.get('startRow',0),data.get('startColumn',0)
            for i,row in enumerate(data.get('rowData',[])):
                for j,cell in enumerate(row.get('values',[])):cells[sr+i][sc+j]=deepcopy(cell)
            for i,value in enumerate(data.get('rowMetadata',[])):row_metadata[sr+i]=deepcopy(value)
            for i,value in enumerate(data.get('columnMetadata',[])):column_metadata[sc+i]=deepcopy(value)
    return dict(spreadsheet_id=chunks[0]['spreadsheetId'],properties=deepcopy(props),cells=cells,row_metadata=row_metadata,column_metadata=column_metadata,
                sheet_metadata={k:deepcopy(v) for k,v in sheets[0].items() if k not in {'data','properties'}},
                raw_chunks=deepcopy(chunks))


def entered(cell):
    return {key:deepcopy(cell[key]) for key in INPUT_FIELDS if key in cell}


def restorable_cells(before):
    """Lossless writable CellData runs, following sheets_ui_cli.capture_restore.

    A formatted empty grid can produce hundreds of MB of effective formats.
    Those calculated fields are not writable. Retain the raw read separately;
    archive every changed writable attribute as consecutive identical runs.
    This keeps the existing native-store/Script boundary bounded without
    dropping blank-cell formatting, notes, chips, validations or formulas.
    """
    sid=before['properties']['sheetId'];rows=before['cells'];out=[]
    for col in range(before['properties']['gridProperties']['columnCount']):
        start=0;prior=entered(rows[0][col])
        for row in range(1,len(rows)+1):
            current=entered(rows[row][col]) if row<len(rows) else None
            if current!=prior:
                out.append(dict(repeatCell=dict(range=dict(sheetId=sid,startRowIndex=start,endRowIndex=row,
                    startColumnIndex=col,endColumnIndex=col+1),cell=prior,fields=','.join(INPUT_FIELDS))))
                start=row;prior=current
    return out


def literal(value):
    if type(value) is bool:return dict(boolValue=value)
    if type(value) in (int,float):return dict(numberValue=value)
    if type(value) is str:return dict(stringValue=value)
    raise ValueError('column_migration_literal_required')


def source_index(key,entry):
    if type(key) is int:return key if key<l.PREFIX_WIDTH else None
    if key=='purpose':return 98
    if key in {'date','merchant','amount'}:
        return {'date':99,'merchant':100,'amount':101}[key] if entry['schema']!='receipt-review-b1' else 3 if key=='amount' else None
    return None


def prepare(before,entries,catalog_rows,request_rows):
    from .receipt_review_cases import check_case as ordinary_check
    from .receipt_review_purposes import check_case as native_check
    if any(before['sheet_metadata'].get(key) for key in ('merges','charts','slicers','tables','conditionalFormats','bandedRanges','basicFilter','filterViews','developerMetadata')):
        raise ValueError('column_migration_structure_mapping_required')
    if any(v.get('developerMetadata') for v in before['row_metadata']+before['column_metadata']):
        raise ValueError('column_migration_dimension_metadata_mapping_required')
    if any(cell.get('userEnteredFormat',{}).get('textFormat',{}).get('link') and (cell.get('textFormatRuns') or cell.get('chipRuns'))
           for row in before['cells'] for cell in row):
        raise ValueError('column_migration_mixed_link_mapping_required')
    latest={}
    for e in entries:
        (ordinary_check if e['schema']=='receipt-review-b1' else native_check)(e)
        latest[e['case_id']]=e
    cases=[];seen=set()
    for index,cells in enumerate(before['cells'][1:],1):
        values=[scalar(c) for c in cells]
        if not any(v!='' for v in values):
            if any(c.get('note') or c.get('chipRuns') or c.get('textFormatRuns')
                or c.get('userEnteredValue',{}).get('formulaValue') for c in cells):
                raise ValueError('column_migration_unbound_cells')
            continue
        e=latest.get(values[0])
        if not e or e['case_id'] in seen or values[93]!=e['request_id']:
            raise ValueError('column_migration_case_binding')
        # Also prove every immutable source/machine field, without registering.
        expanded=l.expand(values,e);l.from_column(l.to_column(expanded,e),e)
        for j,cell in enumerate(cells):
            if cell.get('userEnteredValue',{}).get('formulaValue') and j not in {4,5,6}:
                raise ValueError('column_migration_unclassified_formula')
        seen.add(e['case_id']);cases.append(dict(entry=deepcopy(e),source_row=index,logical=expanded))
    if seen!=set(latest):raise ValueError('column_migration_case_missing')
    height=len(l.fields());width=len(cases)+1
    if width>before['properties']['gridProperties']['columnCount'] or height>len(before['cells']):
        raise ValueError('column_migration_existing_grid_capacity')
    target=[[dict(userEnteredValue=literal(label))] for label,_ in l.fields()]
    for case in cases:
        e=case['entry'];column=l.to_column(case['logical'],e)
        for i,((label,key),value) in enumerate(zip(l.fields(),column)):
            source=source_index(key,e)
            original=before['cells'][case['source_row']][source] if source is not None else {}
            cell=entered(original)
            # Derived source formulas are archived verbatim. The Script uses
            # the SAME trusted generators with column-relative references.
            cell['userEnteredValue']=literal(value)
            target[i].append(cell)
    record=dict(schema='receipt-review-column-migration-v1',layout_digest=l.manifest()['digest'],
                sheet_id=before['properties']['sheetId'],before_digest=digest(before),catalog_digest=digest(catalog_rows),
                requests_digest=digest(request_rows),cases_digest=digest([[x['entry']['case_id'],x['entry']['request_id']] for x in cases]),
                target_digest=digest(target),case_count=len(cases),financial_write_count=0,new_uuids=0)
    return dict(record=record,before=deepcopy(before),cases=cases,target=target,
                catalog_rows=deepcopy(catalog_rows),request_rows=deepcopy(request_rows))


def dimensions(sheet_id,dimension,values):
    out=[];start=0
    while start<len(values):
        properties={k:values[start][k] for k in ('pixelSize','hiddenByUser') if k in values[start]}
        end=start+1
        while end<len(values) and {k:values[end][k] for k in ('pixelSize','hiddenByUser') if k in values[end]}==properties:end+=1
        out.append(dict(updateDimensionProperties=dict(range=dict(sheetId=sheet_id,dimension=dimension,startIndex=start,endIndex=end),
                                                       properties=properties,fields='pixelSize,hiddenByUser')))
        start=end
    return out


def contains(region,row,column,grid):
    return region.get('startRowIndex',0)<=row<region.get('endRowIndex',grid['rowCount']) and region.get('startColumnIndex',0)<=column<region.get('endColumnIndex',grid['columnCount'])


def protection_requests(plan, *, restore=False):
    """Keep each existing protection ID/editors; map its region via complement.

    A whole-sheet range with unprotected rectangles represents disjoint mapped
    cells without deleting/reissuing a protection or changing its principals.
    UI protections remain supplemental; backend source/ID checks are unchanged.
    """
    before=plan['before'];sid=before['properties']['sheetId'];grid=before['properties']['gridProperties'];out=[]
    for guard in before['sheet_metadata'].get('protectedRanges',[]):
        if guard.get('namedRangeId'):raise ValueError('column_migration_named_protection_requires_mapping')
        if restore:
            target={k:deepcopy(guard[k]) for k in ('protectedRangeId','range','unprotectedRanges') if k in guard}
        else:
            def protected(r,c):
                return contains(guard['range'],r,c,grid) and not any(contains(x,r,c,grid) for x in guard.get('unprotectedRanges',[]))
            unprotected=[]
            for col in range(len(plan['cases'])+1):
                mask=[]
                for _,key in l.fields():
                    if col==0:locked=any(protected(0,c) for c in range(l.PREFIX_WIDTH))
                    else:
                        case=plan['cases'][col-1];source=source_index(key,case['entry'])
                        if source is None and type(key) is int and key>=l.PREFIX_WIDTH:
                            source=9+(key-l.PREFIX_WIDTH)%9  # Inherit old field's protection, never its note/data.
                        locked=source is not None and protected(case['source_row'],source)
                    mask.append(bool(locked))
                start=0
                while start<len(mask):
                    if mask[start]:start+=1;continue
                    end=start+1
                    while end<len(mask) and not mask[end]:end+=1
                    unprotected.append(dict(sheetId=sid,startRowIndex=start,endRowIndex=end,startColumnIndex=col,endColumnIndex=col+1));start=end
            if len(l.fields())<grid['rowCount']:unprotected.append(dict(sheetId=sid,startRowIndex=len(l.fields()),endRowIndex=grid['rowCount']))
            if len(plan['cases'])+1<grid['columnCount']:unprotected.append(dict(sheetId=sid,startRowIndex=0,endRowIndex=len(l.fields()),startColumnIndex=len(plan['cases'])+1,endColumnIndex=grid['columnCount']))
            target=dict(protectedRangeId=guard['protectedRangeId'],range=dict(sheetId=sid),unprotectedRanges=unprotected)
        out.append(dict(updateProtectedRange=dict(protectedRange=target,fields='range,unprotectedRanges')))
    return out


def write_requests(plan):
    before=plan['before'];sid=before['properties']['sheetId'];grid=before['properties']['gridProperties']
    return [*remove_groups(before['sheet_metadata'].get('rowGroups',[])+before['sheet_metadata'].get('columnGroups',[])),
        dict(repeatCell=dict(range=dict(sheetId=sid,startRowIndex=0,endRowIndex=grid['rowCount'],startColumnIndex=0,endColumnIndex=grid['columnCount']),
        cell={},fields=','.join(INPUT_FIELDS))),
        dict(updateCells=dict(range=dict(sheetId=sid,startRowIndex=0,endRowIndex=len(plan['target']),startColumnIndex=0,endColumnIndex=len(plan['cases'])+1),
            rows=[dict(values=row) for row in plan['target']],fields=','.join(INPUT_FIELDS))),*protection_requests(plan),
        *[dict(createDeveloperMetadata=dict(developerMetadata=dict(metadataKey=METADATA_KEY,
            metadataValue=case['entry']['case_id'],visibility='DOCUMENT',location=dict(dimensionRange=dict(
                sheetId=sid,dimension='COLUMNS',startIndex=i+1,endIndex=i+2))))) for i,case in enumerate(plan['cases'])]]


def remove_groups(groups):
    return [dict(deleteDimensionGroup=dict(range=deepcopy(group['range'])))
            for group in sorted(groups,key=lambda g:g['depth'],reverse=True)]


def restore_groups(groups):
    out=[]
    for group in sorted(groups,key=lambda g:g['depth']):
        out.append(dict(addDimensionGroup=dict(range=deepcopy(group['range']))))
        out.append(dict(updateDimensionGroup=dict(dimensionGroup=deepcopy(group),fields='collapsed')))
    return out


def restore_requests(plan,current_logical_rows,*,catalog_rows,request_rows,current_metadata,current_groups):
    # Never roll back over a new edit, registration, or an extra item that the
    # old eight-slot UI cannot represent. Resolve such a conflict read-only.
    def strip(rows):
        nonempty=[row for row in rows if any(v!='' for v in row)]
        if len({row[0] for row in nonempty})!=len(nonempty):raise ValueError('column_restore_new_input_or_state')
        return {row[0]:[v for i,v in enumerate(row) if i not in {4,5,6}] for row in nonempty}
    if (strip(current_logical_rows)!=strip([c['logical'] for c in plan['cases']])
            or catalog_rows!=plan['catalog_rows'] or request_rows!=plan['request_rows']):
        raise ValueError('column_restore_new_input_or_state')
    before=plan['before'];sid=before['properties']['sheetId'];grid=before['properties']['gridProperties'];rows=before['cells']
    ids=set();seen=set()
    for tag in current_metadata:
        location=tag.get('location',{}).get('dimensionRange',{})
        if (tag.get('metadataKey')!=METADATA_KEY or tag.get('visibility')!='DOCUMENT'
            or tag.get('metadataValue') not in {c['entry']['case_id'] for c in plan['cases']}
            or tag['metadataValue'] in seen or type(tag.get('metadataId')) is not int or tag['metadataId']<=0
            or tag['metadataId'] in ids or location.get('sheetId')!=sid or location.get('dimension')!='COLUMNS'
            or location.get('endIndex',0)!=location.get('startIndex',-2)+1):
            raise ValueError('column_restore_metadata_unconfirmed')
        seen.add(tag['metadataValue']);ids.add(tag['metadataId'])
    if len(seen)!=len(plan['cases']):raise ValueError('column_restore_metadata_unconfirmed')
    expected_ranges=[dict(sheetId=sid,dimension='ROWS',startIndex=a,endIndex=b) for a,b in l.foldable_ranges()]
    if (len(current_groups)!=len(expected_ranges) or any(g.get('depth')!=1 for g in current_groups)
        or sorted(digest(g['range']) for g in current_groups)!=sorted(digest(r) for r in expected_ranges)):
        raise ValueError('column_restore_groups_unconfirmed')
    out=[*[dict(deleteDeveloperMetadata=dict(dataFilter=dict(developerMetadataLookup=dict(metadataId=i)))) for i in sorted(ids)],
         *remove_groups(current_groups),
         dict(repeatCell=dict(range=dict(sheetId=sid,startRowIndex=0,endRowIndex=grid['rowCount'],startColumnIndex=0,endColumnIndex=grid['columnCount']),cell={},fields=','.join(INPUT_FIELDS)))]
    out.extend(restorable_cells(before))
    out.extend(dimensions(sid,'ROWS',before['row_metadata']));out.extend(dimensions(sid,'COLUMNS',before['column_metadata']))
    out.extend(protection_requests(plan,restore=True))
    out.extend(restore_groups(before['sheet_metadata'].get('rowGroups',[])+before['sheet_metadata'].get('columnGroups',[])))
    out.append(dict(updateSheetProperties=dict(properties=dict(sheetId=sid,gridProperties={k:grid.get(k,0) for k in ('frozenRowCount','frozenColumnCount')}),
        fields='gridProperties.frozenRowCount,gridProperties.frozenColumnCount')))
    for request in restorable_cells(before):
        update=request['repeatCell'];link=update['cell'].get('userEnteredFormat',{}).get('textFormat',{}).get('link')
        if link:out.append(dict(repeatCell=dict(range=deepcopy(update['range']),cell=dict(userEnteredFormat=dict(textFormat=dict(link=deepcopy(link)))),
            fields='userEnteredFormat.textFormat.link')))
    return out
