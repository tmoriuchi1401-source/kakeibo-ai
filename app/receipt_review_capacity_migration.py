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


def require(value):
    if not value:raise ValueError('review_capacity_preimage_changed')


def shifted(index):
    return index if index<PRODUCT_INSERT else index+PRODUCT_ROWS if index<428 else index+PRODUCT_ROWS+HIDDEN_ROWS


def prepare(before,entries,catalog_rows,request_rows):
    """Preserve old cells by row insertion, append only new item inputs.

    Existing formulas are moved by Sheets, never rewritten as guessed A1 text.
    The apply operator must refresh its own formulas with the existing adapter
    under the new binding; a prepared plan alone is not an active receiver.
    """
    props=before['properties'];grid=props['gridProperties'];cells=before['cells']
    require(props['title']=='確認' and 444<=grid['rowCount']<=1400
        and 2<=grid['columnCount']<=112 and len(cells)==grid['rowCount']
        and all(len(row)==grid['columnCount'] for row in cells))
    prior=layout.bound(layout.PRIOR_ITEMS);new=layout.bound(layout.MAX_ITEMS)
    require(all(scalar(cells[i][0])==label for i,(label,_) in enumerate(prior.fields())))
    require(not any(cell.get('userEnteredValue') or cell.get('note') or cell.get('chipRuns') or cell.get('textFormatRuns')
        for row in cells[len(prior.fields()):] for cell in row))
    by_id={e['case_id']:e for e in entries};require(len(by_id)==len(entries))
    cases=[];seen=set();added=[]
    for col in range(1,grid['columnCount']):
        values=[scalar(row[col]) for row in cells[:len(prior.fields())]]
        if all(v=='' for v in values):continue
        cid=values[0];require(cid in by_id and cid not in seen);seen.add(cid)
        entry=by_id[cid];logical=prior.from_column(values,entry)
        expanded=new.expand(logical,entry)
        require(all(v==expanded[i] for i,v in enumerate(logical) if i!=6))
        new_values=new.to_column(expanded,entry)
        for start,end in ((PRODUCT_INSERT,PRODUCT_INSERT+PRODUCT_ROWS),(HIDDEN_INSERT,HIDDEN_INSERT+HIDDEN_ROWS)):
            added.append(dict(updateCells=dict(range=dict(sheetId=props['sheetId'],startRowIndex=start,endRowIndex=end,
                startColumnIndex=col,endColumnIndex=col+1),rows=[dict(values=[dict(userEnteredValue=literal(v))])
                    for v in new_values[start:end]],fields='userEnteredValue')))
        # These two cells are presentation constants checked by from_column.
        for key in ('legend','layout'):
            row=next(i for i,(_,k) in enumerate(new.fields()) if k==key)
            added.append(dict(updateCells=dict(range=dict(sheetId=props['sheetId'],startRowIndex=row,endRowIndex=row+1,
                startColumnIndex=col,endColumnIndex=col+1),rows=[dict(values=[dict(userEnteredValue=literal(new_values[row]))])],
                fields='userEnteredValue')))
        cases.append(dict(column=col,entry=deepcopy(entry),logical=logical,expanded=expanded))
    require(seen==set(by_id))
    sid=props['sheetId']
    requests=[dict(insertDimension=dict(range=dict(sheetId=sid,dimension='ROWS',startIndex=PRODUCT_INSERT,
        endIndex=PRODUCT_INSERT+PRODUCT_ROWS),inheritFromBefore=True)),
        dict(insertDimension=dict(range=dict(sheetId=sid,dimension='ROWS',startIndex=HIDDEN_INSERT,
        endIndex=HIDDEN_INSERT+HIDDEN_ROWS),inheritFromBefore=True)),
        dict(updateCells=dict(range=dict(sheetId=sid,startRowIndex=0,endRowIndex=len(new.fields()),startColumnIndex=0,endColumnIndex=1),
            rows=[dict(values=[dict(userEnteredValue=literal(label))]) for label,_ in new.fields()],fields='userEnteredValue')),*added]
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
