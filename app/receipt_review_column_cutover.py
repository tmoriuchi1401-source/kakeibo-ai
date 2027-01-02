"""Evidence-bound UI cutover on the existing review-only owner/store/lock.

No financial writer, source operation, registration, new store, or automatic
retry. Configuration is a separately approved UI preimage, not an old global
financial snapshot. Fresh unrelated state is observed inside the common lock.
"""
from copy import deepcopy
from hashlib import sha256
import json
import re
import base64
import gzip
import zlib

from .drive_run_state import StateError
from .page_receipt_model import digest
from .receipt_reimport_production import encoded
from . import receipt_review_layout as layout,receipt_review_column_migration as migration
from .receipt_execution_diagnostics import mark

layout=layout.bound(layout.PRIOR_ITEMS)

HISTORY='receipt_review_column_cutover_history'
SCHEMA='receipt-review-column-cutover-v1'


def pack_archive(archive, *, compresslevel=9):
    raw=encoded(archive);require(len(raw)<=600000)
    packed=gzip.compress(raw,compresslevel=compresslevel,mtime=0);require(len(packed)<=200000)
    return dict(schema='receipt-column-ui-archive-gzip-v1',bytes=len(raw),sha256=sha256(raw).hexdigest(),
        data_b64=base64.b64encode(packed).decode('ascii'))


def unpack_archive(packed):
    require(type(packed) is dict and set(packed)=={'schema','bytes','sha256','data_b64'}
        and packed['schema']=='receipt-column-ui-archive-gzip-v1' and type(packed['bytes']) is int and 0<packed['bytes']<=600000
        and type(packed['sha256']) is str and re.fullmatch('[a-f0-9]{64}',packed['sha256'])
        and type(packed['data_b64']) is str and len(packed['data_b64'])<=266668)
    try:
        compressed=base64.b64decode(packed['data_b64'],validate=True);require(len(compressed)<=200000)
        decoder=zlib.decompressobj(16+zlib.MAX_WBITS);raw=decoder.decompress(compressed,600001)
        require(len(raw)==packed['bytes'] and decoder.eof and not decoder.unconsumed_tail and not decoder.unused_data
            and sha256(raw).hexdigest()==packed['sha256'])
        return json.loads(raw)
    except (ValueError,zlib.error):raise StateError('receipt_column_cutover_changed') from None


def require(value):
    if not value:raise StateError('receipt_column_cutover_changed')


def source_guard(before):
    dimensions=lambda rows:[{k:r[k] for k in ('pixelSize','hiddenByUser') if k in r} for r in rows]
    return dict(spreadsheet_id=before['spreadsheet_id'] if 'spreadsheet_id' in before else before['raw_chunks'][0]['spreadsheetId'],
        properties=deepcopy(before['properties']),sheet_metadata=deepcopy(before['sheet_metadata']),
        row_metadata=dimensions(before['row_metadata']),column_metadata=dimensions(before['column_metadata']),
        cells=migration.restorable_cells(before))


def bundle(plan):
    """Bounded lossless writable backup; retain the full raw read separately."""
    require(plan['record']['layout_digest']==layout.manifest()['digest']
        and plan['record']['before_digest']==digest(plan['before'])
        and plan['record']['target_digest']==digest(plan['target'])
        and plan['record']['catalog_digest']==digest(plan['catalog_rows'])
        and plan['record']['requests_digest']==digest(plan['request_rows']))
    source=source_guard(plan['before'])
    result=dict(schema=SCHEMA,record=deepcopy(plan['record']),
        source_json=json.dumps(source,sort_keys=True,separators=(',',':'),ensure_ascii=True,allow_nan=False),
        source_digest=digest(source),cases=deepcopy(plan['cases']),
        catalog_rows=deepcopy(plan['catalog_rows']),request_rows=deepcopy(plan['request_rows']),
        structure_requests=[r for r in migration.write_requests(plan) if not ('repeatCell' in r or 'updateCells' in r)])
    require(digest(rebuild_target(result))==plan['record']['target_digest'])
    require(len(encoded(result))<=600000)
    return result


def rebuild_target(archive):
    """Rebuild from the retained cell runs; do not duplicate a large target."""
    source_before=json.loads(archive['source_json'])
    target=[[dict(userEnteredValue=migration.literal(label))] for label,_ in layout.fields()]
    for case in archive['cases']:
        entry=case['entry'];values=layout.to_column(case['logical'],entry)
        for i,((_,key),value) in enumerate(zip(layout.fields(),values)):
            source=migration.source_index(key,entry);cell={}
            if source is not None:
                found=[r['repeatCell']['cell'] for r in source_before['cells']
                    if migration.contains(r['repeatCell']['range'],case['source_row'],source,source_before['properties']['gridProperties'])]
                require(len(found)==1);cell=deepcopy(found[0])
            cell['userEnteredValue']=migration.literal(value);target[i].append(cell)
    return target


def approval_configuration(archive,reference,native_file_id,*,owner_quiescence_confirmed,receiver_lifecycle='already_off'):
    config=dict(schema=SCHEMA,layout_digest=archive['record']['layout_digest'],
        source_digest=archive['source_digest'],cases_digest=archive['record']['cases_digest'],
        catalog_digest=archive['record']['catalog_digest'],requests_digest=archive['record']['requests_digest'],
        approval_reference=reference,native_file_id=native_file_id,
        spreadsheet_id=json.loads(archive['source_json'])['spreadsheet_id'],owner_quiescence_confirmed=owner_quiescence_confirmed,
        receiver_lifecycle=receiver_lifecycle)
    return validate_configuration(config)


def validate_configuration(config):
    require(type(config) is dict and set(config)=={'schema','layout_digest','source_digest','cases_digest',
        'catalog_digest','requests_digest','approval_reference','native_file_id','spreadsheet_id','owner_quiescence_confirmed','receiver_lifecycle'} and config['schema']==SCHEMA
        and config['layout_digest']==layout.manifest()['digest']
        and type(config['approval_reference']) is str and 1<=len(config['approval_reference'])<=1000
        and config['owner_quiescence_confirmed'] is True
        and config['receiver_lifecycle'] in {'already_off','pause_and_resume'}
        and all(type(config[k]) is str and re.fullmatch('[A-Za-z0-9_-]{10,150}',config[k]) for k in ('native_file_id','spreadsheet_id'))
        and config['native_file_id']!=config['spreadsheet_id']
        and all(type(config[k]) is str and re.fullmatch('[a-f0-9]{64}',config[k]) for k in
            ('layout_digest','source_digest','cases_digest','catalog_digest','requests_digest')))
    return config


def configuration(env):
    info=json.loads(env.get('GOOGLE_RECEIPT_OWNER_TOKEN_JSON','null'))
    config=info.get('review_column_cutover') if type(info) is dict else None
    if config is None:return None
    require(not any(k in info for k in ('review_manual_posting','review_validation_reconciliation','review_draft_reconciliation')))
    return validate_selected_configuration(config)


def validate_selected_configuration(config):
    from . import receipt_review_capacity_cutover as capacity
    if type(config) is dict and config.get('schema')==capacity.SCHEMA:
        return capacity.validate_configuration(config)
    return validate_configuration(config)


def selected_preflight(native,config):
    from . import receipt_review_capacity_cutover as capacity
    return capacity.preflight(native,config) if config.get('schema')==capacity.SCHEMA else preflight(native,config)


def selected_configuration(env):
    config=configuration(env)
    # A completed temporary maintenance record must not replay or intercept a
    # normal CORE schedule while its Secret is being removed. Incomplete UI
    # intents remain denied by ReceiptOwner's durable native fence.
    return config if env.get('GITHUB_EVENT_NAME')=='workflow_dispatch' and env.get('MANUAL_SCOPE')=='drive_receipts' and env.get('MANUAL_MODE') in {'preview','apply'} else None


def selected_capacity_configuration(env):
    from .receipt_review_capacity_cutover import SCHEMA as capacity_schema
    config=selected_configuration(env)
    return config if config is not None and config['schema']==capacity_schema else None


def restoration_configuration(env,config):
    info=json.loads(env.get('GOOGLE_RECEIPT_OWNER_TOKEN_JSON','null'))
    restore=info.get('review_column_restore') if type(info) is dict else None
    if restore is None:return None
    require(type(restore) is dict and set(restore)=={'record_digest','approval_reference'}
        and restore['record_digest']==digest(config) and type(restore['approval_reference']) is str
        and 1<=len(restore['approval_reference'])<=1000)
    return restore


def restoration_preflight(native,config):
    from .receipt_hosted import ReceiptOwner
    validate_configuration(config);ReceiptOwner(native).read()
    operation=native.value.get(HISTORY,{}).get(digest(config))
    require(native.transport.binding.file_id==config['native_file_id'] and native.spreadsheet_id!=config['spreadsheet_id']
        and not native.value['receipt_hosted_v1']['financial_write_enabled'] and type(operation) is dict
        and operation['phase']=='complete' and operation['config']==config and 'restoration' not in operation
        and operation.get('readback',{}).get('verified') is True)
    archive=unpack_archive(operation['archive_packed']);check_archive(archive,config)
    return archive


def preflight(native,config):
    from .receipt_hosted import ReceiptOwner
    from .receipt_review_column_reconciliation import resolved
    validate_configuration(config);ReceiptOwner(native).read()
    require(native.transport.binding.file_id==config['native_file_id'] and native.spreadsheet_id!=config['spreadsheet_id']
        and not native.value['receipt_hosted_v1']['financial_write_enabled']
        and all(r.get('phase')=='complete' or resolved(native.value,k,r) for k,r in native.value.get(HISTORY,{}).items())
        and digest(config) not in native.value.get(HISTORY,{}))


def check_archive(archive,config):
    require(approval_configuration(archive,config['approval_reference'],config['native_file_id'],
            owner_quiescence_confirmed=config['owner_quiescence_confirmed'],receiver_lifecycle=config['receiver_lifecycle'])==config
        and archive['source_digest']==digest(json.loads(archive['source_json']))
        and archive['record']['target_digest']==digest(rebuild_target(archive))
        and archive['record']['catalog_digest']==digest(archive['catalog_rows'])
        and archive['record']['requests_digest']==digest(archive['request_rows'])
        and not any(r[7] in {'検証中','記帳照合中','結果不明・照合待ち'} for r in archive['request_rows'][1:])
        and archive['record']['cases_digest']==digest([[c['entry']['case_id'],c['entry']['request_id']] for c in archive['cases']]))


def cutover(native,config,*,capture,observe,guard,port,verify,apply,pause=None,resume=None):
    """One apply/finish pair; UNKNOWN is archived and never sent again.

    capture/observe/verify are independent GET-only boundaries. The caller is
    the existing common-lock review-only child; the Script separately locks
    and validates the archived preimage before touching the same UI tab.
    """
    mark('catalog');preflight(native,config)
    managed=config['receiver_lifecycle']=='pause_and_resume';require(not managed or callable(pause) and callable(resume))
    guard();plan=capture();archive=bundle(plan);check_archive(archive,config)
    before=observe();guard()
    # Detect observed edits before archiving. Sheets owner edits are outside
    # ScriptLock: the separately approved maintenance window is still required.
    again=bundle(capture());require(again==archive);guard()
    if not apply:return dict(found=len(archive['cases']),written=0,needs_review=len(archive['cases']),unchanged=0,failure=0)
    key=digest(config);whole=deepcopy(native.value)
    whole.setdefault(HISTORY,{})[key]=dict(phase='started',config=deepcopy(config),archive_packed=pack_archive(archive),
        native_before_sha256=sha256(native.payload).hexdigest(),unrelated_before=deepcopy(before))
    require(len(encoded(whole))<=1000000);guard();mark('state_install');native.save(whole)
    mark('owner')
    if managed:require(pause(key,sha256(native.payload).hexdigest()) is True)
    require(port.cutover_columns('apply',key,native.transport.binding.file_id,sha256(native.payload).hexdigest())==
        dict(record_digest=key,cases=len(archive['cases']),financial_write_count=0))
    mark('readback');guard();require(observe()==before);proof=verify(archive,True);require(proof['verified'] is True)
    whole=deepcopy(native.value);whole[HISTORY][key].update(phase='verified',readback=deepcopy(proof))
    require(len(encoded(whole))<=1000000);native.save(whole);guard()
    mark('owner');require(port.cutover_columns('finish',key,native.transport.binding.file_id,sha256(native.payload).hexdigest())==
        dict(record_digest=key,verified=True,financial_write_count=0))
    mark('readback');require(verify(archive,False)['verified'] is True);guard()
    if managed:
        whole=deepcopy(native.value);whole[HISTORY][key]['phase']='restart_started';native.save(whole);guard();mark('owner')
        require(resume(archive,key,sha256(native.payload).hexdigest())['verified'] is True)
        mark('readback');guard()
    require(observe()==before);guard()
    whole=deepcopy(native.value);whole[HISTORY][key]['phase']='complete';native.save(whole);guard()
    return dict(found=len(archive['cases']),written=0,needs_review=len(archive['cases']),unchanged=0,failure=0)


def restoration(native,config,approval,*,observe,guard,port,verify_column,verify_legacy,status):
    """Explicit rollback of a FULLY completed cutover, never an UNKNOWN repair.

    Both UI inputs and catalog/history must still match the archived preimage.
    No automatic restoration, UUID replacement, new store or financial grant.
    """
    archive=restoration_preflight(native,config);key=digest(config)
    require(approval['record_digest']==key)
    managed=config['receiver_lifecycle']=='pause_and_resume'
    guard();proof=verify_column(archive,managed);require(proof['verified'] is True)
    before=observe();require(verify_column(archive,managed)==proof);guard()
    whole=deepcopy(native.value);operation=whole[HISTORY][key]
    operation.update(phase='restore_started',restoration=dict(approval=deepcopy(approval),before=deepcopy(proof)))
    require(len(encoded(whole))<=1000000);native.save(whole);guard()
    def invoke(action,expected):
        mark('owner');require(port.cutover_columns(action,key,native.transport.binding.file_id,sha256(native.payload).hexdigest())==
            dict(record_digest=key,financial_write_count=0,**expected))
    if managed:invoke('restore_pause',dict(receiver_paused=True))
    invoke('restore',dict(cases=len(archive['cases'])))
    mark('readback');require(observe()==before and status(False,True))
    legacy=verify_legacy(archive);require(legacy['verified'] is True);guard()
    whole=deepcopy(native.value);whole[HISTORY][key]['phase']='restore_verified'
    whole[HISTORY][key]['restoration']['readback']=deepcopy(legacy);native.save(whole);guard()
    invoke('restore_finish',dict(verified=True));require(status(False,False) and verify_legacy(archive)==legacy);guard()
    if managed:
        whole=deepcopy(native.value);whole[HISTORY][key]['phase']='restore_restart_started';native.save(whole);guard()
        invoke('restore_resume',dict(receiver_resumed=True))
        require(status(True,False) and verify_legacy(archive)==legacy);guard()
    require(observe()==before);guard()
    whole=deepcopy(native.value);whole[HISTORY][key]['phase']='complete'
    whole[HISTORY][key]['restoration']['complete']=True;native.save(whole);guard()
    return dict(found=len(archive['cases']),written=0,needs_review=len(archive['cases']),unchanged=0,failure=0)


GRID_FIELDS=('spreadsheetId,sheets(properties,protectedRanges,merges,charts,slicers,tables,conditionalFormats,'
    'bandedRanges,basicFilter,filterViews,developerMetadata,rowGroups,columnGroups,data(startRow,startColumn,'
    'rowData(values(userEnteredValue,userEnteredFormat,dataValidation,note,textFormatRuns,chipRuns,effectiveValue)),'
    'rowMetadata(pixelSize,hiddenByUser,developerMetadata),columnMetadata(pixelSize,hiddenByUser,developerMetadata)))')


def column(number):
    value=''
    while number:number,r=divmod(number-1,26);value=chr(65+r)+value
    return value


def read_grid(observer):
    metadata=observer.book_metadata();props=next(s['properties'] for s in metadata['sheets'] if s['properties']['title']=='確認')
    grid=props['gridProperties'];rows,cols=grid['rowCount'],grid['columnCount']
    require(1<=rows<=2000 and 2<=cols<=2000)
    chunks=[];step=49000//cols
    for start in range(1,rows+1,step):
        chunks.append(observer._get('',dict(ranges=f"'確認'!A{start}:{column(cols)}{min(rows,start+step-1)}",fields=GRID_FIELDS)))
    require(all(chunk['spreadsheetId']==metadata['spreadsheetId'] and len(chunk['sheets'])==1
        and chunk['sheets'][0]['properties']==props for chunk in chunks))
    return metadata,chunks


def capture(observer,*,expected_enabled=None):
    catalog=observer.catalog();_,chunks=read_grid(observer);require(observer.catalog()==catalog)
    tables=catalog['valueRanges'];case_rows=tables[0].get('values',[]);request_rows=tables[1].get('values',[])
    require(len(case_rows)>1)
    if expected_enabled is not None:
        status=observer.registration_status(case_rows[1][6])
        require(status['registration_enabled'] is expected_enabled and status['backend_enabled'] is expected_enabled and status['stopped'] is False)
    return migration.prepare(migration.normalize(chunks),[json.loads(r[4]) for r in case_rows[1:]],case_rows,request_rows)


def legacy_readback(observer,archive):
    _,chunks=read_grid(observer);before=migration.normalize(chunks)
    require(source_guard(before)==json.loads(archive['source_json']))
    catalog=observer.catalog()
    require(catalog['valueRanges'][0].get('values',[])==archive['catalog_rows']
        and catalog['valueRanges'][1].get('values',[])==archive['request_rows'])
    return dict(verified=True,source_digest=archive['source_digest'],cases=len(archive['cases']),new_uuids=0,financial_write_count=0)


def independent_readback(observer,archive,stopped,*,enabled=False):
    metadata,chunks=read_grid(observer);source=json.loads(archive['source_json']);props=chunks[0]['sheets'][0]['properties'];grid=props['gridProperties']
    require(metadata['spreadsheetId']==source['spreadsheet_id'] and props['sheetId']==source['properties']['sheetId']
        and grid['rowCount']==source['properties']['gridProperties']['rowCount']
        and grid['columnCount']==source['properties']['gridProperties']['columnCount']
        and grid['frozenRowCount']==layout.manifest()['frozen_rows'] and grid['frozenColumnCount']==1)
    rows=[[{} for _ in range(grid['columnCount'])] for _ in range(grid['rowCount'])]
    row_sizes=[{} for _ in rows];column_sizes=[{} for _ in range(grid['columnCount'])]
    for chunk in chunks:
        for data in chunk['sheets'][0].get('data',[]):
            for i,row in enumerate(data.get('rowData',[]),data.get('startRow',0)):
                for j,cell in enumerate(row.get('values',[]),data.get('startColumn',0)):rows[i][j]=cell
            for i,value in enumerate(data.get('rowMetadata',[]),data.get('startRow',0)):row_sizes[i]=value
            for j,value in enumerate(data.get('columnMetadata',[]),data.get('startColumn',0)):column_sizes[j]=value
    scalars=[[migration.scalar(c) for c in row] for row in rows];height=len(layout.fields())
    require(all(row[0]==label for row,(label,_) in zip(scalars,layout.fields()))
        and all(v=='' for row in scalars[height:] for v in row))
    target=rebuild_target(archive)
    require(column_sizes[0].get('pixelSize')==layout.manifest()['label_width'])
    for i,row in enumerate(target):
        for j,expected in enumerate(row):
            require(all(rows[i][j].get(k)==expected.get(k) for k in ('note','chipRuns','textFormatRuns')))
            fmt=rows[i][j].get('userEnteredFormat',{})
            require(fmt.get('textFormat',{}).get('fontSize')==layout.manifest()['font_size'] and fmt.get('wrapStrategy')=='WRAP')
            require(fmt.get('textFormat',{}).get('link')==expected.get('userEnteredFormat',{}).get('textFormat',{}).get('link'))
            if j:require(column_sizes[j].get('pixelSize')==layout.manifest()['case_width'])
        key=layout.fields()[i][1]
        if type(key) is str and key.startswith('heading:'):
            require(all(rows[i][j].get('userEnteredFormat',{}).get('borders',{}).get('top',{}).get('style')=='SOLID_THICK' for j in range(len(row))))
            require(all(rows[i+8][j].get('userEnteredFormat',{}).get('borders',{}).get('bottom',{}).get('style')=='SOLID_THICK' for j in range(len(row))))
        expected_height=96 if key==6 else 72 if key in (7,105,'legend') else 48 if key in (0,'merchant') or type(key) is int and (
            9<=key<81 and (key-9)%9==0 or key>=layout.PREFIX_WIDTH and (key-layout.PREFIX_WIDTH)%9==0) else 34
        require(row_sizes[i].get('pixelSize')==expected_height)
        if key==97 or key=='layout' or type(key) is int and (81<=key<=95 or 9<=key<81 and (key-9)%9==8
                or key>=layout.PREFIX_WIDTH and (key-layout.PREFIX_WIDTH)%9==8):require(row_sizes[i].get('hiddenByUser') is True)
    structure=chunks[0]['sheets'][0]
    groups=structure.get('rowGroups',[])
    expected_groups=[dict(sheetId=props['sheetId'],dimension='ROWS',startIndex=a,endIndex=b) for a,b in layout.foldable_ranges()]
    require(not structure.get('columnGroups') and len(groups)==len(expected_groups)
        and all(g.get('depth')==1 for g in groups)
        and sorted(digest(g['range']) for g in groups)==sorted(digest(r) for r in expected_groups))
    guards=structure.get('protectedRanges',[])
    before_guards=source['sheet_metadata'].get('protectedRanges',[])
    require({g['protectedRangeId'] for g in guards}=={g['protectedRangeId'] for g in before_guards})
    for request in archive['structure_requests']:
        if 'updateProtectedRange' in request:
            expected=request['updateProtectedRange']['protectedRange'];actual=next(g for g in guards if g['protectedRangeId']==expected['protectedRangeId'])
            original=next(g for g in before_guards if g['protectedRangeId']==expected['protectedRangeId'])
            require(all(actual.get(k)==expected.get(k) for k in ('range','unprotectedRanges'))
                and {k:v for k,v in actual.items() if k not in {'range','unprotectedRanges'}}=={k:v for k,v in original.items() if k not in {'range','unprotectedRanges'}})
    latest={c['entry']['case_id']:c for c in archive['cases']};found={}
    tags=[tag for meta in column_sizes for tag in meta.get('developerMetadata',[]) if tag.get('metadataKey')==migration.METADATA_KEY]
    require(len(tags)==len(latest) and not any(d.get('metadataKey')==migration.METADATA_KEY for d in structure.get('developerMetadata',[])))
    for col in range(1,grid['columnCount']):
        values=[row[col] for row in scalars[:height]]
        if all(v=='' for v in values):continue
        cid=values[0];require(cid in latest and cid not in found);case=latest[cid];entry=case['entry']
        row=layout.from_column(values,entry)
        inputs=lambda r:[v for i,v in enumerate(r) if i not in {4,5,6}]
        require(inputs(row)==inputs(case['logical']))
        if any(r[1]==cid for r in archive['request_rows'][1:]):require(row[6]==case['logical'][6])
        if entry['schema']=='receipt-review-b1' or entry['kind']=='legacy_manual':
            total,difference=display_totals(row,entry);require(row[4:6]==[total,difference])
        else:require(row[4:6]==case['logical'][4:6])
        matches=[d for d in tags if d.get('metadataKey')==migration.METADATA_KEY and d.get('metadataValue')==cid]
        require(len(matches)==1 and matches[0].get('visibility')=='DOCUMENT'
            and matches[0].get('location')==dict(locationType='COLUMN',dimensionRange=dict(sheetId=props['sheetId'],dimension='COLUMNS',startIndex=col,endIndex=col+1)))
        found[cid]=row
    require(set(found)==set(latest))
    catalog=observer.catalog();require(catalog['valueRanges'][0].get('values',[])==archive['catalog_rows']
        and catalog['valueRanges'][1].get('values',[])==archive['request_rows'])
    status=observer.registration_status(next(iter(latest.values()))['entry']['request_id'])
    require(status['registration_enabled'] is enabled and status['backend_enabled'] is enabled and status['stopped'] is stopped)
    return dict(verified=True,cases=len(found),logical_digest=digest(found),catalog_digest=digest(archive['catalog_rows']),
        requests_digest=digest(archive['request_rows']),new_uuids=0,financial_write_count=0)


def display_totals(row,entry,*,capacity=40):
    """Independent item arithmetic, reusing the exact legacy printed-tax gate."""
    from . import receipt_review_layout as model
    active=model.bound(capacity)
    items=[row[active.item_offset(i):active.item_offset(i)+9] for i in range(active.MAX_ITEMS)]
    amounts=[v[2] for v in items if v[0] and v[7]=='採用']
    require(all(type(v) in {int,float} and int(v)==v for v in amounts))
    total=sum(amounts)
    if entry.get('kind')=='legacy_manual' and type(row[7]) is str and all(v[0]==v[1]==v[2]=='' for v in items[active.LEGACY_ITEMS:]):
        from .receipt_legacy_posting import _manual_printed_tax
        cells=[dict(kind={'商品':'product','外税':'tax','値引き':'discount'}.get(v[5]),
            target=v[6],amount=int(v[2]),category=v[3:5]) for v in items[:active.LEGACY_ITEMS] if v[0] and v[7]=='採用']
        try:
            _manual_printed_tax(entry,dict(note=row[7],kind=row[110],tax_mode=row[96],amount=row[101]),cells)
        except ValueError:pass  # Same IFERROR(...,0) as the existing display formula.
        else:
            if len(cells)>active.LEGACY_ITEMS:total+=cells[-1]['amount']
    amount=row[3] if entry['schema']=='receipt-review-b1' else row[101]
    return total,'' if amount=='' else amount-total


def execution_request(env,config):
    validate_selected_configuration(config)
    require(env.get('GITHUB_EVENT_NAME')=='workflow_dispatch' and env.get('GITHUB_RUN_ATTEMPT')=='1'
        and env.get('GITHUB_ACTOR')==env.get('GITHUB_TRIGGERING_ACTOR')==env.get('GITHUB_REPOSITORY','').split('/')[0]
        and env.get('MANUAL_SCOPE')=='drive_receipts' and env.get('MANUAL_MODE') in {'preview','apply'}
        and env.get('RUNNER_DEBUG')!='1' and env.get('RECEIPT_HOSTED_REVIEW_BINDING'))


def prepare_scan(env):
    config=selected_configuration(env)
    if config is None:return None
    execution_request(env,config)
    require(env.get('RECEIPT_REVIEW_ONLY_PARENT_SHA256') and env.get('RECEIPT_SCAN_PLAN'))
    from .receipt_confirmation_production import open_context
    _,native,_,_=open_context(env,False)
    from . import receipt_review_column_reconciliation as no_effect
    reconciliation=no_effect.configuration(env,config)
    from . import receipt_review_capacity_cutover as capacity
    from . import receipt_pdf_draft_refresh as refresh
    refreshing=refresh.selection(env,config)if config['schema']==capacity.SCHEMA else None
    if config['schema']==capacity.SCHEMA:
        require(not reconciliation)
        from .receipt_review_capacity_recovery import selection as recovery_selection
        from . import receipt_capacity_no_effect as capacity_no_effect
        from . import receipt_capacity_completion,receipt_capacity_derived_steps
        stepping=receipt_capacity_derived_steps.selection(env,config)
        completing=receipt_capacity_completion.selection(env,config)
        closing=capacity_no_effect.selection(env,config)
        recovering=recovery_selection(env,config)
        restore=restoration_configuration(env,config)
        require(closing is None or not(refreshing or restore or recovering))
        require(recovering is None or not(refreshing or restore))
        require(completing is None or not(closing or refreshing or restore or recovering))
        require(stepping is None or not(completing or closing or refreshing or restore or recovering))
        if stepping:receipt_capacity_derived_steps.preflight(native,config,stepping)
        elif completing:receipt_capacity_completion.preflight(native,config,completing)
        elif closing:capacity_no_effect.preflight(native,config,closing)
        elif refreshing:refresh.preflight(native,config,refreshing)
        elif restore:
            from . import receipt_review_capacity_restore as capacity_restore
            capacity_restore.preflight(native,config,restore)
        else:capacity.preflight(native,config,recovery=recovering)
    elif reconciliation:no_effect.preflight(native,config,reconciliation)
    elif restoration_configuration(env,config):restoration_preflight(native,config)
    else:selected_preflight(native,config)
    from pathlib import Path
    path=Path(env['RECEIPT_SCAN_PLAN'])
    path.write_text(json.dumps(dict(sources=[],multipage_sources=[],hosted_receipts=True,review_only=True)),encoding='utf-8');path.chmod(0o600)
    return dict(found=0,written=0,medical_pending=0,medical_detected=0,blocked=0,review_rows=0)


def original_metadata(port,sources,fixed_sources,folder,owner_email):
    """GET-only observation using the review's existing bound owner session.

    Historical UI originals need not be shared with the accounting SA. This
    comparison grants no new registration, source ownership or posting right.
    """
    metadata={}
    for sid in sorted(sources):
        response=port.session.get('https://www.googleapis.com/drive/v3/files/'+sid,
            params=dict(fields='id,version,sha256Checksum,mimeType,parents,owners(emailAddress),trashed'),
            timeout=30,allow_redirects=False)
        require(response.status_code==200);metadata[sid]=response.json()
    require(all(m.get('id')==sid and m.get('trashed') is False and m.get('sha256Checksum')==sources[sid]['sha256']
        and m.get('mimeType')==sources[sid]['mime_type'] for sid,m in metadata.items()))
    # Keep historical references/snapshots verbatim despite already-known
    # metadata-only drift. The fixed manual pair retains its stricter gate.
    require(all(m.get('version')==fixed_sources[sid]['version']
        and m.get('parents')==[folder] and m.get('owners')==[dict(emailAddress=owner_email)]
        for sid,m in metadata.items() if sid in fixed_sources))
    return metadata


def run_from_environment(settings,env,*,apply):
    from .receipt_hosted import production_authority
    from .receipt_hosted_writer import ReviewOnlyReceiptAuthority
    from .receipt_stopped_capacity_parent import StoppedCapacityReceiptAuthority,configuration as stopped_capacity_parent
    from .receipt_confirmation_production import open_context
    from .receipt_hosted_review import open_registration_observer,_open_port
    from .receipt_purpose_owner import review_only_configuration,review_source_folder
    from .google_clients import read_only_sheets_service
    from .receipt_parent_recovery import financial_observation
    config=configuration(env);execution_request(env,config)
    require(type(apply) is bool and apply==(env['MANUAL_MODE']=='apply'))
    authority=production_authority(settings,env)
    expected=StoppedCapacityReceiptAuthority if stopped_capacity_parent(env)is not None else ReviewOnlyReceiptAuthority
    require(type(authority) is expected);authority.check()
    from . import receipt_review_column_reconciliation as no_effect
    _,native,_,verify_source=open_context(env,apply);restore=restoration_configuration(env,config);reconciliation=no_effect.configuration(env,config)
    require(not restore or apply)  # Restoration has no implicit preview/apply conversion.
    from . import receipt_review_capacity_cutover as capacity
    from . import receipt_pdf_draft_refresh as refresh
    refreshing=refresh.selection(env,config)if config['schema']==capacity.SCHEMA else None
    if config['schema']==capacity.SCHEMA:
        require(not reconciliation)
        from .receipt_review_capacity_recovery import selection as recovery_selection
        from . import receipt_capacity_no_effect as capacity_no_effect
        from . import receipt_capacity_completion,receipt_capacity_derived_steps
        stepping=receipt_capacity_derived_steps.selection(env,config)
        completing=receipt_capacity_completion.selection(env,config)
        closing=capacity_no_effect.selection(env,config)
        recovering=recovery_selection(env,config)
        require(closing is None or not(refreshing or restore or recovering))
        require(recovering is None or not(refreshing or restore))
        require(completing is None or not(closing or refreshing or restore or recovering))
        require(stepping is None or not(completing or closing or refreshing or restore or recovering))
        if stepping:receipt_capacity_derived_steps.preflight(native,config,stepping)
        elif completing:receipt_capacity_completion.preflight(native,config,completing)
        elif closing:capacity_no_effect.preflight(native,config,closing)
        elif refreshing:refresh.preflight(native,config,refreshing)
        elif restore:
            from . import receipt_review_capacity_restore as capacity_restore
            capacity_restore.preflight(native,config,restore)
        else:capacity.preflight(native,config,recovery=recovering)
    elif reconciliation:no_effect.preflight(native,config,reconciliation)
    elif restore:restoration_preflight(native,config)
    else:preflight(native,config)
    installed=native.value['receipt_hosted_v1'].get('review_only_plan')
    require(review_only_configuration(env)==installed)
    # A normal-scope Root has already retired its old two-case legacy plan.
    # Capacity maintenance is independently bound to the complete pinned UI
    # backup and remains financial-OFF; never reinstall that historical plan.
    require(config['schema']==capacity.SCHEMA or installed is not None)
    folder=review_source_folder(settings,native,env);manifest=native.value['manifest']
    observer=open_registration_observer(env,manifest,settings.spreadsheet_id,folder)
    port,binding=_open_port(env,manifest,settings.spreadsheet_id,folder)
    require(binding['spreadsheet_id']==config['spreadsheet_id'])
    sheets=read_only_sheets_service()
    catalog=observer.catalog()
    if not refreshing:require(digest(catalog['valueRanges'][0].get('values',[]))==config['catalog_digest'])
    entries=[json.loads(row[4]) for row in catalog['valueRanges'][0].get('values',[])[1:]]
    sources={e['source']['source_id']:e['source'] for e in entries if e.get('source')}
    fixed_sources={e['source']['source_id']:e['source'] for e in (installed or {}).get('entries',[]) if e.get('source')}
    require(all(sources.get(sid)==source for sid,source in fixed_sources.items()))
    def observe():
        # No original download/reanalysis. UI cutover may not change even metadata.
        # The review's existing owner can see historical UI originals that the
        # accounting SA cannot. Reuse that bound session; never add a grant or
        # fall back to another principal after a denied read.
        metadata=original_metadata(port,sources,fixed_sources,folder,manifest['owner_email'])
        book=observer.book_metadata()
        require(book['spreadsheetId']==config['spreadsheet_id'])
        other_sheets=[s for s in book['sheets'] if s['properties']['title']!='確認']
        maintenance=stopped_capacity_parent(env)
        if maintenance is None:financial=financial_observation(settings,sheets)
        else:
            from .receipt_stopped_capacity_parent import verify_financial
            financial=verify_financial(financial_observation(settings,sheets,include_values=True),maintenance)
        result=dict(financial,sources=metadata,other_sheet_properties=other_sheets,
            review_auxiliary_sha256=digest(observer.catalog()['valueRanges'][2:]),review_book_properties=book.get('properties',{}))
        if config['schema']==capacity.SCHEMA and (recovering is not None or closing is not None or completing is not None or stepping is not None):
            from .pdf_intake_production import open_ownership_registry
            result['registry_sha256']=digest(open_ownership_registry(env,settings).load())
        return result
    def pause(key,payload):
        require(port.cutover_columns('pause',key,native.transport.binding.file_id,payload)==
            dict(record_digest=key,receiver_paused=True,financial_write_count=0))
        status=observer.registration_status(next(iter(native.value['receipt_hosted_v1']['review_only_plan']['entries']))['request_id'])
        return status['registration_enabled'] is False and status['backend_enabled'] is False and status['stopped'] is False
    def resume(archive,key,payload):
        require(port.cutover_columns('resume',key,native.transport.binding.file_id,payload)==
            dict(record_digest=key,receiver_resumed=True,financial_write_count=0))
        return independent_readback(observer,archive,False,enabled=True)
    managed=config['receiver_lifecycle']=='pause_and_resume'
    if config['schema']==capacity.SCHEMA:
        if refreshing:
            from .receipt_pdf_draft_refresh_hosted import run
            return run(settings,env,native,config,refreshing,authority=authority,observer=observer,port=port,
                observe=observe,verify_source=verify_source,apply=apply)
        def status(enabled,stopped):
            value=observer.registration_status(entries[0]['request_id'])
            return value['registration_enabled'] is enabled and value['backend_enabled'] is enabled and value['stopped'] is stopped
        load_backup=lambda ref:capacity.backup.load(ref,owner=manifest['owner_email'],account=manifest['sa_email'],folder=env['KAKEIBO_STATE_FOLDER_ID'])
        if stepping:
            from .receipt_review_capacity_restore import current as capacity_restore_current
            return receipt_capacity_derived_steps.run(native,config,stepping,load_backup=load_backup,
                capture=lambda:capacity_restore_current(observer,after=True),observe=observe,guard=authority.check,port=port,
                verify=lambda plan,on,stop:capacity.independent_readback(observer,plan,on,stop),status=status,apply=apply,
                keep_stopped=receipt_capacity_derived_steps.keep_stopped(env),maintenance=stopped_capacity_parent(env))
        if completing:
            from .receipt_review_capacity_restore import current as capacity_restore_current
            return receipt_capacity_completion.complete(native,config,completing,load_backup=load_backup,
                capture=lambda:capacity_restore_current(observer,after=True),observe=observe,guard=authority.check,port=port,
                verify=lambda plan,on,stop:capacity.independent_readback(observer,plan,on,stop),status=status,apply=apply)
        if closing:
            def verify_preimage():
                archive=load_backup(config['backup']);plan=capacity.capture(observer)
                capacity.check_plan(plan,archive,config)
                return capacity_no_effect.proof(config,len(plan['cases']))
            return capacity_no_effect.reconcile(native,config,closing,guard=authority.check,observe=observe,
                verify_preimage=verify_preimage,status=status,port=port,apply=apply)
        if recovering is not None:
            peers=port.capacity_financial_status()
            require(peers['capacity']==40 and peers['peer_properties_sha256']==recovering['peer_sha256'])
        if restore:
            return capacity_restore.restore(native,config,restore,load_backup=load_backup,
                capture=lambda:capacity_restore.current(observer,after=True),observe=observe,guard=authority.check,port=port,
                verify=lambda plan,on,stop:capacity_restore.independent_readback(observer,plan,on,stop),status=status)
        return capacity.cutover(native,config,load_backup=load_backup,
            capture=lambda:capacity.capture(observer),observe=observe,guard=authority.check,port=port,
            verify=lambda plan,on,stop:capacity.independent_readback(observer,plan,on,stop),status=status,apply=apply,recovery=recovering)
    if reconciliation:
        def status(enabled,stopped):
            value=observer.registration_status(next(iter(native.value['receipt_hosted_v1']['review_only_plan']['entries']))['request_id'])
            return value['registration_enabled'] is enabled and value['backend_enabled'] is enabled and value['stopped'] is stopped
        return no_effect.reconcile(native,config,reconciliation,guard=authority.check,observe=observe,
            verify_legacy=lambda archive:legacy_readback(observer,archive),status=status,port=port,apply=apply)
    if restore:
        def status(enabled,stopped):
            value=observer.registration_status(next(iter(native.value['receipt_hosted_v1']['review_only_plan']['entries']))['request_id'])
            return value['registration_enabled'] is enabled and value['backend_enabled'] is enabled and value['stopped'] is stopped
        return restoration(native,config,restore,observe=observe,guard=authority.check,port=port,
            verify_column=lambda archive,on:independent_readback(observer,archive,False,enabled=on),
            verify_legacy=lambda archive:legacy_readback(observer,archive),status=status)
    return cutover(native,config,capture=lambda:capture(observer,expected_enabled=managed),observe=observe,guard=authority.check,port=port,
        verify=lambda archive,stop:independent_readback(observer,archive,stop),apply=apply,pause=pause if managed else None,resume=resume if managed else None)
