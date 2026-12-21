"""Lossless capacity rollback preparation; never restores over newer inputs.

Only a completed, independently verified cutover may be restored. The caller
must compare the complete current postimage before preparing this inverse and
again under the existing ScriptLock before sending it. Unknown sends are not
retryable. No client or authority is created by this module.
"""
from copy import deepcopy
import json,math,struct
from .receipt_review_column_migration import entered,INPUT_FIELDS
from . import receipt_review_capacity_cutover as c


def source_shape(source):
    """Google may reorder unordered protection objects/ranges on a write.

    Preserve every range, duplicate, ID and permission; normalize only their
    order, never cell/input/history or request ordering.
    """
    result=dict(source,sheet_metadata=deepcopy(source['sheet_metadata']))
    guards=result['sheet_metadata'].get('protectedRanges',[])
    for guard in guards:
        guard['unprotectedRanges']=sorted(guard.get('unprotectedRanges',[]),key=lambda x:json.dumps(x,sort_keys=True,separators=(',',':')))
    guards.sort(key=lambda x:x['protectedRangeId'])
    for key in ('rowGroups','columnGroups'):
        if key in result['sheet_metadata']:
            result['sheet_metadata'][key]=sorted([dict(g,collapsed=g.get('collapsed',False))for g in result['sheet_metadata'][key]],
                key=lambda x:json.dumps(x,sort_keys=True,separators=(',',':')))
    return result


def source_digest(source):return snapshot_digest(source_shape(source))


def source_equal(a,b):return source_shape(a)==source_shape(b)


def snapshot_digest(value):
    """Cross-language writable preimage hash with IEEE-754 numeric encoding.

    Sheets has one numeric type. Encoding its bits avoids Python/JavaScript
    JSON differences such as 1.0/1 and 1e-07/1e-7 without conflating text or bool.
    """
    def typed(v):
        if v is None:return ['null']
        if type(v)is bool:return ['bool','true'if v else'false']
        if type(v)is str:return ['string',v]
        if type(v)in {int,float}:
            c.require(math.isfinite(v)and(not float(v).is_integer()or abs(v)<=2**53-1))
            return ['number',struct.pack('>d',v).hex()]
        if type(v)is list:return ['array',[typed(x)for x in v]]
        c.require(type(v)is dict and all(type(k)is str for k in v))
        return ['object',[[k,typed(v[k])]for k in sorted(v,key=lambda x:x.encode('utf-16-be'))]]
    return c.digest(typed(value))


def prepare(plan,current,catalog,requests):
    c.check_readback(plan,current,catalog,requests)
    before=plan['before'];sid=before['properties']['sheetId']
    # Remove groups before deleting rows: boundary inheritance must not change
    # the retained old groups. All removals and geometry changes are atomic.
    structure=[dict(deleteDimensionGroup=dict(range=deepcopy(g['range'])))
        for g in current['sheet_metadata'].get('rowGroups',[])]
    structure.extend(dict(deleteDimension=dict(range=dict(sheetId=sid,dimension='ROWS',startIndex=a,endIndex=b)))
        for a,b in ((968,1028),(388,928)))
    for group in before['sheet_metadata'].get('rowGroups',[]):
        structure.extend([dict(addDimensionGroup=dict(range=deepcopy(group['range']))),
            dict(updateDimensionGroup=dict(dimensionGroup=deepcopy(group),fields='collapsed'))])
    for guard in before['sheet_metadata'].get('protectedRanges',[]):
        value={k:deepcopy(v)for k,v in guard.items()if k in {'protectedRangeId','range','unprotectedRanges'}}
        structure.append(dict(updateProtectedRange=dict(protectedRange=value,fields='range,unprotectedRanges')))
    # Only cells changed by the verified migration need restoration. Owner
    # values/notes are already exact; no blanket grid clearing or replay of a
    # stale backup is permitted. Formula and control restoration stays bounded.
    cells=[]
    for row,values in enumerate(before['cells']):
        for col,original in enumerate(values):
            if entered(original)==entered(current['cells'][c.migration.shifted(row)][col]):continue
            cells.append(dict(repeatCell=dict(range=dict(sheetId=sid,startRowIndex=row,endRowIndex=row+1,
                startColumnIndex=col,endColumnIndex=col+1),cell=entered(original),fields=','.join(INPUT_FIELDS))))
    return dict(structure=structure,cells=cells,new_uuids=0,financial_write_count=0)


def check_restored(plan,current,catalog,requests):
    c.require(source_equal(c.source_guard(current),c.source_guard(plan['before']))
        and catalog==plan['catalog_rows']and requests==plan['request_rows'])
    return dict(verified=True,source_digest=source_digest(c.source_guard(current)),cases=len(plan['cases']),
        new_uuids=0,financial_write_count=0)


def archive_plan(archive,spreadsheet_id):
    source=archive['source'];props=source['properties'];grid=props['gridProperties']
    cells=[[{}for _ in range(grid['columnCount'])]for _ in range(grid['rowCount'])]
    for request in source['cells']:
        body=request['repeatCell'];region=body['range']
        for row in range(region['startRowIndex'],region['endRowIndex']):cells[row][region['startColumnIndex']]=deepcopy(body['cell'])
    entries=[json.loads(row[4])for row in archive['catalog_rows'][1:]];latest={e['case_id']:e for e in entries}
    old=c.layout.bound(40);fields=old.fields()
    from .receipt_review_column_migration import scalar
    for col in range(1,grid['columnCount']):
        cid=scalar(cells[0][col])
        if not cid:continue
        c.require(cid in latest);entry=latest[cid]
        count=sum(scalar(cells[next(i for i,(_,key)in enumerate(fields)if key==old.item_offset(n))][col])!=''for n in range(40))
        for row,(_,key)in enumerate(fields):
            cell=cells[row][col]
            if 'formulaValue'not in cell.get('userEnteredValue',{}):continue
            c.require(key in {4,5,6,'item_count'})
            cell['effectiveValue']=dict(numberValue=max(len(entry['candidate_rows'])if entry['schema']=='receipt-review-b1'else 0,count))if key=='item_count'else dict(stringValue='')
    before=dict(spreadsheet_id=spreadsheet_id,**deepcopy({k:v for k,v in source.items()if k!='cells'}),cells=cells)
    return c.migration.prepare(before,entries,archive['catalog_rows'],archive['request_rows'])


def current(observer,*,after):
    from .receipt_review_column_cutover import read_grid
    catalog=observer.catalog();_,chunks=read_grid(observer);c.require(observer.catalog()==catalog)
    return c.migration.normalize(chunks,after=after),catalog['valueRanges'][0].get('values',[]),catalog['valueRanges'][1].get('values',[])


def preflight(native,config,approval):
    from .receipt_hosted import ReceiptOwner
    c.validate_configuration(config);ReceiptOwner(native).read();key=c.digest(config)
    c.require(type(approval)is dict and set(approval)=={'record_digest','approval_reference'}
        and approval['record_digest']==key and type(approval['approval_reference'])is str and 1<=len(approval['approval_reference'])<=1000)
    operation=native.value.get(c.HISTORY,{}).get(key)
    c.require(native.transport.binding.file_id==config['native_file_id']and native.spreadsheet_id!=config['spreadsheet_id']
        and native.value['manifest']['owner_email']==config['backup']['owner_email']
        and native.value['receipt_hosted_v1']['financial_write_enabled']is False
        and type(operation)is dict and operation.get('schema')==c.SCHEMA and operation.get('phase')=='complete'
        and operation.get('config')==config and operation.get('readback',{}).get('verified')is True and 'restoration'not in operation
        and type(operation['readback'].get('postimage_digest'))is str and len(operation['readback']['postimage_digest'])==64)


def restore(native,config,approval,*,load_backup,capture,observe,guard,port,verify,status):
    preflight(native,config,approval);guard();archive=load_backup(config['backup']);plan=archive_plan(archive,config['spreadsheet_id'])
    c.check_plan(plan,archive,config)
    managed=config['receiver_lifecycle']=='pause_and_resume';c.require(status(managed,False))
    image,catalog,requests=capture()
    c.require(source_digest(c.source_guard(image))==native.value[c.HISTORY][c.digest(config)]['readback']['postimage_digest'])
    inverse=prepare(plan,image,catalog,requests);before=observe();guard()
    again,rows,history=capture();c.require(prepare(plan,again,rows,history)==inverse)
    pin=source_digest(c.source_guard(again));key=c.digest(config)
    c.require(pin==native.value[c.HISTORY][key]['readback']['postimage_digest'])
    whole=deepcopy(native.value);whole[c.HISTORY][key].update(phase='capacity_restore_started',restoration=dict(
        approval=deepcopy(approval),postimage_digest=pin,inverse_digest=snapshot_digest(inverse),unrelated_digest=c.digest(before)))
    c.save(native,whole);guard()
    def invoke(action,**expected):
        c.require(port.cutover_columns('capacity_restore_'+action,key,native.transport.binding.file_id,c.sha256(native.payload).hexdigest())
            ==dict(record_digest=key,financial_write_count=0,**expected))
    if managed:invoke('pause',receiver_paused=True);c.require(status(False,False));guard()
    invoke('apply',cases=len(plan['cases']));c.require(status(False,True));guard()
    c.require(observe()==before);proof=verify(plan,False,True);c.require(proof['verified']is True);guard()
    whole=deepcopy(native.value);whole[c.HISTORY][key].update(phase='capacity_restore_verified');whole[c.HISTORY][key]['restoration']['readback']=proof
    c.save(native,whole);guard();invoke('finish',verified=True);c.require(status(False,False)and verify(plan,False,False)==proof)
    if managed:
        whole=deepcopy(native.value);whole[c.HISTORY][key]['phase']='capacity_restore_restart_started';c.save(native,whole);guard()
        invoke('resume',receiver_resumed=True);c.require(status(True,False)and verify(plan,True,False)==proof)
    c.require(observe()==before);guard();whole=deepcopy(native.value);whole[c.HISTORY][key]['phase']='complete'
    whole[c.HISTORY][key]['restoration']['complete']=True;c.save(native,whole);guard()
    return dict(found=len(plan['cases']),written=0,needs_review=len(plan['cases']),unchanged=0,failure=0)


def independent_readback(observer,plan,enabled,stopped):
    proof=check_restored(plan,*current(observer,after=False));state=observer.registration_status(plan['cases'][0]['entry']['request_id'])
    c.require(state['registration_enabled']is enabled and state['backend_enabled']is enabled and state['stopped']is stopped)
    return proof
