"""Pure same-tab forty -> hundred-slot preparation; no clients or writes.

The live operator must archive the full capture, hold the existing owner/Script
lock, compare this exact preimage, and independently verify before activation.
No registration, native reference, UUID or financial authority is created here.
"""
from copy import deepcopy
from . import receipt_review_layout as layout
from .receipt_review_column_migration import scalar, literal
from .page_receipt_model import digest

SCHEMA='receipt-review-capacity-migration-v1'
PRODUCT_INSERT=388
HIDDEN_INSERT=968
PRODUCT_ROWS=540
HIDDEN_ROWS=60
MAX_COLUMNS=512
MAX_CELLS=750000


def require(value):
    if not value:raise ValueError('review_capacity_preimage_changed')


def shifted(index):
    return index if index<PRODUCT_INSERT else index+PRODUCT_ROWS if index<428 else index+PRODUCT_ROWS+HIDDEN_ROWS


def shifted_range(region):
    """Map retained old cells, excluding newly inserted cells at an end edge."""
    result=deepcopy(region)
    if 'startRowIndex'in result:result['startRowIndex']=shifted(result['startRowIndex'])
    if 'endRowIndex'in result:
        end=result['endRowIndex'];result['endRowIndex']=end if end<=388 else end+540 if end<=428 else end+600
    return result


def metadata_requests(before):
    """Remove boundary-sensitive groups atomically, retain their old state.

    Insertion at the last group's end must not accidentally place sixty new
    products inside that old group. Restore exact old row sizes/visibility.
    Owner-specific unsupported objects are never silently discarded.
    """
    metadata=before.get('sheet_metadata',{});sid=before['properties']['sheetId'];groups=metadata.get('rowGroups',[])
    require(not any(metadata.get(k)for k in ('merges','charts','slicers','tables','conditionalFormats','bandedRanges','basicFilter','filterViews')))
    expected=[dict(sheetId=sid,dimension='ROWS',startIndex=a,endIndex=b)for a,b in layout.foldable_ranges(layout.PRIOR_ITEMS)]
    require(all(type(g.get('depth'))is int and g['depth']==1 and g.get('range')in expected and type(g.get('collapsed',False))is bool for g in groups)
        and len({digest(g['range'])for g in groups})==len(groups))
    remove=[dict(deleteDimensionGroup=dict(range=deepcopy(g['range'])))for g in groups]
    restore=[]
    for group in groups:
        restore.extend([dict(addDimensionGroup=dict(range=deepcopy(group['range']))),dict(updateDimensionGroup=dict(
            dimensionGroup=deepcopy(group),fields='collapsed'))])
    for guard in metadata.get('protectedRanges',[]):
        require(not guard.get('namedRangeId'))
        value=dict(protectedRangeId=guard['protectedRangeId'],range=shifted_range(guard['range']))
        if 'unprotectedRanges'in guard:value['unprotectedRanges']=[shifted_range(r)for r in guard['unprotectedRanges']]
        restore.append(dict(updateProtectedRange=dict(protectedRange=value,fields='range,unprotectedRanges')))
    rows=before.get('row_metadata')
    if rows is not None:
        require(len(rows)==before['properties']['gridProperties']['rowCount']and not any(r.get('developerMetadata')for r in rows))
        dimensions=[{k:v for k,v in r.items()if k in {'pixelSize','hiddenByUser'}}for r in rows]
        for low,high in ((0,388),(388,428),(428,len(rows))):
            start=low
            while start<high:
                value=dimensions[start];end=start+1
                while end<high and dimensions[end]==value:end+=1
                mapped=shifted_range(dict(startRowIndex=start,endRowIndex=end))
                restore.append(dict(updateDimensionProperties=dict(range=dict(sheetId=sid,dimension='ROWS',
                    startIndex=mapped['startRowIndex'],endIndex=mapped['endRowIndex']),properties=deepcopy(value),fields='pixelSize,hiddenByUser')))
                start=end
    return remove,restore


def normalize(chunks,*,after=False):
    """Capture an existing column UI without assuming its old row-UI width.

    Every chunk must describe the same sheet and non-cell metadata. Retain all
    blank columns, writable cells and dimension metadata, including owner moves.
    The raw independent capture stays archived separately by the live operator.
    """
    require(type(chunks)is list and bool(chunks))
    first=chunks[0];require(type(first)is dict and len(first.get('sheets',[]))==1)
    sheet=first['sheets'][0];props=sheet['properties'];grid=props['gridProperties']
    require(type(after)is bool and props['title']=='確認' and (1044 if after else 444)<=grid['rowCount']<=(2000 if after else 1400)
        and 2<=grid['columnCount']<=MAX_COLUMNS and grid['rowCount']*grid['columnCount']<=MAX_CELLS)
    cells=[[{} for _ in range(grid['columnCount'])]for _ in range(grid['rowCount'])]
    rows=[{} for _ in cells];columns=[{} for _ in range(grid['columnCount'])]
    metadata={k:deepcopy(v)for k,v in sheet.items()if k not in {'data','properties'}}
    observed=set()
    for chunk in chunks:
        require(chunk.get('spreadsheetId')==first['spreadsheetId'] and len(chunk.get('sheets',[]))==1)
        part=chunk['sheets'][0]
        require(part['properties']==props and {k:v for k,v in part.items()if k not in {'data','properties'}}==metadata)
        for block in part.get('data',[]):
            sr,sc=block.get('startRow',0),block.get('startColumn',0)
            require(type(sr)is int and type(sc)is int and sr>=0 and sc>=0)
            for i,row in enumerate(block.get('rowData',[])):
                for j,cell in enumerate(row.get('values',[])):
                    require(sr+i<grid['rowCount'] and sc+j<grid['columnCount'])
                    position=(sr+i,sc+j)
                    require(position not in observed);observed.add(position)
                    cells[sr+i][sc+j]=deepcopy(cell)
            for i,value in enumerate(block.get('rowMetadata',[])):
                require(sr+i<len(rows));rows[sr+i]=deepcopy(value)
            for i,value in enumerate(block.get('columnMetadata',[])):
                require(sc+i<len(columns))
                if columns[sc+i]:require(columns[sc+i]==value)
                columns[sc+i]=deepcopy(value)
    return dict(spreadsheet_id=first['spreadsheetId'],properties=deepcopy(props),cells=cells,
        row_metadata=rows,column_metadata=columns,sheet_metadata=metadata)


def prepare(before,entries,catalog_rows,request_rows):
    """Preserve old cells by row insertion, append only new item inputs.

    Existing formulas are moved by Sheets, never rewritten as guessed A1 text.
    The apply operator must refresh its own formulas with the existing adapter
    under the new binding; a prepared plan alone is not an active receiver.
    """
    props=before['properties'];grid=props['gridProperties'];cells=before['cells']
    require(props['title']=='確認' and 444<=grid['rowCount']<=1400
        and 2<=grid['columnCount']<=MAX_COLUMNS and (grid['rowCount']+PRODUCT_ROWS+HIDDEN_ROWS)*grid['columnCount']<=MAX_CELLS
        and len(cells)==grid['rowCount']
        and all(len(row)==grid['columnCount'] for row in cells))
    prior=layout.bound(layout.PRIOR_ITEMS);new=layout.bound(layout.MAX_ITEMS);prior_fields=prior.fields()
    remove,restore=metadata_requests(before)
    require(all(scalar(cells[i][0])==label for i,(label,_) in enumerate(prior_fields)))
    require(not any(cell.get('userEnteredValue') or cell.get('note') or cell.get('chipRuns') or cell.get('textFormatRuns')
        for row in cells[len(prior.fields()):] for cell in row))
    # The existing catalog is append-only history. Match its latest revision,
    # as the current receiver does, while archiving every catalog row verbatim.
    by_id={e['case_id']:e for e in entries}
    cases=[];seen=set();added=[]
    for col in range(1,grid['columnCount']):
        values=[]
        for i,row in enumerate(cells[:len(prior_fields)]):
            cell=row[col];key=prior_fields[i][1]
            require('formulaValue'not in cell.get('userEnteredValue',{}) or key in {4,5,6,'item_count'})
            # Sheets omits effectiveValue for a formula returning the empty
            # string. Only the three existing derived cells may use this;
            # formulas in owner inputs remain a preparation error. The actual
            # formula CellData is retained and moved by insertDimension.
            if key in {4,5,6} and 'formulaValue' in cell.get('userEnteredValue',{}) and not cell.get('effectiveValue'):
                values.append('')
            else:values.append(scalar(cell))
        if all(v=='' for v in values):continue
        cid=values[0];require(cid in by_id and cid not in seen);seen.add(cid)
        entry=by_id[cid];logical=prior.from_column(values,entry)
        expanded=new.expand(logical,entry)
        require(all(v==expanded[i] for i,v in enumerate(logical) if i!=6))
        new_values=new.to_column(expanded,entry)
        for start,end in ((PRODUCT_INSERT,PRODUCT_INSERT+PRODUCT_ROWS),(HIDDEN_INSERT,HIDDEN_INSERT+HIDDEN_ROWS)):
            if all(v==''for v in new_values[start:end]):continue  # Inserted cells are already empty.
            added.append(dict(updateCells=dict(range=dict(sheetId=props['sheetId'],startRowIndex=start,endRowIndex=end,
                startColumnIndex=col,endColumnIndex=col+1),rows=[{}if v==''else dict(values=[dict(userEnteredValue=literal(v))])
                    for v in new_values[start:end]],fields='userEnteredValue')))
        # Capacity-dependent presentation constants are checked by from_column.
        for key in ('legend','section','item_count','layout'):
            row=next(i for i,(_,k) in enumerate(new.fields()) if k==key)
            added.append(dict(updateCells=dict(range=dict(sheetId=props['sheetId'],startRowIndex=row,endRowIndex=row+1,
                startColumnIndex=col,endColumnIndex=col+1),rows=[dict(values=[dict(userEnteredValue=literal(new_values[row]))])],
                fields='userEnteredValue')))
        cases.append(dict(column=col,entry=deepcopy(entry),logical=logical,expanded=expanded))
    require(seen==set(by_id))
    sid=props['sheetId']
    labels=[]
    for start,end in ((PRODUCT_INSERT,PRODUCT_INSERT+PRODUCT_ROWS),(HIDDEN_INSERT,HIDDEN_INSERT+HIDDEN_ROWS),(len(new.fields())-1,len(new.fields()))):
        labels.append(dict(updateCells=dict(range=dict(sheetId=sid,startRowIndex=start,endRowIndex=end,startColumnIndex=0,endColumnIndex=1),
            rows=[dict(values=[dict(userEnteredValue=literal(label))])for label,_ in new.fields()[start:end]],fields='userEnteredValue')))
    requests=[*remove,dict(insertDimension=dict(range=dict(sheetId=sid,dimension='ROWS',startIndex=PRODUCT_INSERT,
        endIndex=PRODUCT_INSERT+PRODUCT_ROWS),inheritFromBefore=True)),
        dict(insertDimension=dict(range=dict(sheetId=sid,dimension='ROWS',startIndex=HIDDEN_INSERT,
        endIndex=HIDDEN_INSERT+HIDDEN_ROWS),inheritFromBefore=True)),
        *labels,*added,*restore]
    return dict(schema=SCHEMA,before=deepcopy(before),cases=cases,catalog_rows=deepcopy(catalog_rows),
        request_rows=deepcopy(request_rows),requests=requests,record=dict(before_digest=digest(before),
        source_layout=prior.manifest()['digest'],target_layout=new.manifest()['digest'],
        catalog_digest=digest(catalog_rows),requests_digest=digest(request_rows),new_uuids=0,financial_write_count=0))


def check_restore(plan,current_logical,catalog_rows,request_rows):
    """No restore over new drafts, registrations, changed IDs or extra items."""
    require(plan['schema']==SCHEMA and digest(plan['before'])==plan['record']['before_digest']
        and digest(catalog_rows)==plan['record']['catalog_digest']
        and digest(request_rows)==plan['record']['requests_digest'])
    expected={c['entry']['case_id']:c['expanded'] for c in plan['cases']}
    require(current_logical==expected)
    return dict(restorable=True,new_uuids=0,financial_write_count=0)
