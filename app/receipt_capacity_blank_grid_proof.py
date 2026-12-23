"""Positive reconstruction of old financial reads after blank grid growth.

No values, formulas or metadata are written. Only explicitly pinned row-count
growth can be projected back, and every newly included cell must be empty.
"""
from copy import deepcopy
import re
from .page_receipt_model import digest
from .drive_run_state import StateError


def require(value):
    if not value:raise StateError('receipt_capacity_blank_grid_proof_changed')


def checked(value):
    require(type(value)is dict and set(value)=={'before_financial_sha256','after_financial_sha256',
        'before_metadata_sha256','after_metadata_sha256','growth'})
    require(all(type(value[k])is str and re.fullmatch('[a-f0-9]{64}',value[k])for k in value if k!='growth'))
    require(type(value['growth'])is list and 1<=len(value['growth'])<=7)
    seen=set()
    for row in value['growth']:
        require(type(row)is dict and set(row)=={'sheet_id','before_rows','after_rows'}
            and all(type(v)is int for v in row.values())and row['sheet_id']>=0
            and 1<=row['before_rows']<row['after_rows']<=100000 and row['sheet_id']not in seen)
        seen.add(row['sheet_id'])
    return deepcopy(value)


def verify(full,proof):
    from .receipt_parent_recovery import financial_ranges
    proof=checked(proof)
    require(digest(full['metadata'])==full['financial_metadata_sha256']==proof['after_metadata_sha256']
        and digest(full['values'])==full['financial_sha256']==proof['after_financial_sha256'])
    old_meta=deepcopy(full['metadata']);changes={r['sheet_id']:r for r in proof['growth']};found=set()
    for sheet in old_meta['sheets']:
        props=sheet['properties'];sid=props['sheetId']
        if sid in changes:
            change=changes[sid];require(props['gridProperties']['rowCount']==change['after_rows'])
            props['gridProperties']['rowCount']=change['before_rows'];found.add(sid)
    require(found==set(changes)and digest(old_meta)==proof['before_metadata_sha256'])
    current_ranges=financial_ranges(full['metadata']);old_ranges=financial_ranges(old_meta)
    old_counts={s['properties']['title']:s['properties']['gridProperties']['rowCount']for s in old_meta['sheets']}
    projected={}
    for render in ('FORMULA','UNFORMATTED_VALUE'):
        rows=full['values'][render];require(len(rows)==len(current_ranges));parts=[]
        for part,requested in zip(rows,current_ranges):
            require(part['range']==requested)
            match=re.fullmatch(r"'([^']+)'!A([1-9][0-9]*):([A-Z]+)([1-9][0-9]*)",requested);require(match is not None)
            title,start,column,end=match.groups();start=int(start);end=int(end);limit=old_counts[title]
            values=part.get('values',[]);require(type(values)is list and len(values)<=end-start+1)
            retained=max(0,min(end,limit)-start+1)
            require(all(type(row)is list and all(cell is None or cell==''for cell in row)for row in values[retained:]))
            if start>limit:continue
            copy=deepcopy(part);copy['range']=f"'{title}'!A{start}:{column}{min(end,limit)}"
            if 'values'in copy:copy['values']=copy['values'][:retained]
            parts.append(copy)
        require([p['range']for p in parts]==old_ranges);projected[render]=parts
    require(digest(projected)==proof['before_financial_sha256'])
    return dict(old_financial_read_reconstructed=True,all_new_cells_empty=True,metadata_change_only_row_growth=True)
