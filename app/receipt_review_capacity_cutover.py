"""Capacity maintenance using the existing native journal and review-only owner.

The immutable external backup is a preimage, never financial authority. This
module does not send Sheets writes: the existing ScriptLock RPC applies them.
Unknown deliveries retain the existing global maintenance fence, without retry.
"""
from copy import deepcopy
from hashlib import sha256
import re
from .drive_run_state import StateError
from .page_receipt_model import digest
from .receipt_reimport_production import encoded
from .receipt_review_column_cutover import HISTORY
from .receipt_review_column_migration import restorable_cells
from . import receipt_review_capacity_backup as backup, receipt_review_capacity_migration as migration
from . import receipt_review_layout as layout
from .receipt_generated_validation import owned as owned_validation,patch as validation_patch

SCHEMA='receipt-review-capacity-cutover-v1'


def require(value):
    if not value:raise StateError('receipt_capacity_cutover_changed')


def source_guard(before):
    return dict(properties=deepcopy(before['properties']),sheet_metadata=deepcopy(before['sheet_metadata']),
        row_metadata=deepcopy(before['row_metadata']),column_metadata=deepcopy(before['column_metadata']),
        cells=restorable_cells(before))


def cases_digest(plan):
    # Sheets numberValue has one numeric type. Keep text/bools distinct while
    # matching its JSON representation of integral floating-point numbers.
    number=lambda v:int(v)if type(v)is float and v.is_integer()else v
    return digest([[c['column'],c['entry']['case_id'],c['entry']['request_id'],
        [number(v)for i,v in enumerate(c['logical'])if i not in {4,5,6}]]for c in plan['cases']])


def validate_configuration(config):
    require(type(config)is dict and set(config)=={'schema','source_layout','target_layout','native_file_id','spreadsheet_id',
        'backup','source_digest','catalog_digest','requests_digest','cases_digest','approval_reference',
        'owner_quiescence_confirmed','receiver_lifecycle'} and config['schema']==SCHEMA
        and config['source_layout']==layout.manifest(layout.PRIOR_ITEMS)['digest']
        and config['target_layout']==layout.manifest(layout.MAX_ITEMS)['digest']
        and config['owner_quiescence_confirmed']is True and config['receiver_lifecycle']in {'already_off','pause_and_resume'}
        and type(config['approval_reference'])is str and 1<=len(config['approval_reference'])<=1000
        and all(type(config[k])is str and re.fullmatch('[A-Za-z0-9_-]{10,150}',config[k])for k in ('native_file_id','spreadsheet_id'))
        and config['native_file_id']!=config['spreadsheet_id']
        and all(type(config[k])is str and re.fullmatch('[a-f0-9]{64}',config[k])for k in
            ('source_digest','catalog_digest','requests_digest','cases_digest')))
    ref=config['backup'];backup.reference(ref,ref.get('owner_email'),ref.get('sa_email'))
    require(ref['file_id']not in {config['native_file_id'],config['spreadsheet_id']})
    return config


def configuration(plan,ref,reference,native_file_id,*,owner_quiescence_confirmed,receiver_lifecycle):
    """Construct only from the captured plan and already-approved backup pin."""
    return validate_configuration(dict(schema=SCHEMA,source_layout=plan['record']['source_layout'],
        target_layout=plan['record']['target_layout'],native_file_id=native_file_id,
        spreadsheet_id=plan['before']['spreadsheet_id'],backup=deepcopy(ref),source_digest=digest(source_guard(plan['before'])),
        catalog_digest=plan['record']['catalog_digest'],requests_digest=plan['record']['requests_digest'],
        cases_digest=cases_digest(plan),approval_reference=reference,owner_quiescence_confirmed=owner_quiescence_confirmed,
        receiver_lifecycle=receiver_lifecycle))


def check_plan(plan,archive,config):
    from .receipt_review_capacity_restore import source_equal
    validate_configuration(config)
    require(plan['schema']==migration.SCHEMA and plan['before']['spreadsheet_id']==config['spreadsheet_id']
        and plan['record']['before_digest']==digest(plan['before'])
        and plan['record']['source_layout']==config['source_layout'] and plan['record']['target_layout']==config['target_layout']
        and source_equal(source_guard(plan['before']),archive['source'])and digest(archive['source'])==config['source_digest']
        and plan['catalog_rows']==archive['catalog_rows'] and plan['request_rows']==archive['request_rows']
        and digest(plan['catalog_rows'])==config['catalog_digest']==archive['record']['catalog_digest']
        and digest(plan['request_rows'])==config['requests_digest']==archive['record']['requests_digest']
        and cases_digest(plan)==config['cases_digest']
        and not any(row[7]in {'検証中','記帳照合中','結果不明・照合待ち'}for row in plan['request_rows'][1:]))


def preflight(native,config,*,recovery=None):
    from .receipt_hosted import ReceiptOwner
    if recovery is not None:
        from .receipt_review_capacity_recovery import original
        original(native,config,recovery)
        return
    validate_configuration(config);ReceiptOwner(native).read()
    require(native.transport.binding.file_id==config['native_file_id'] and native.spreadsheet_id!=config['spreadsheet_id']
        and native.value['manifest']['owner_email']==config['backup']['owner_email']
        and native.value['receipt_hosted_v1']['financial_write_enabled']is False
        and digest(config)not in native.value.get(HISTORY,{}))


def capture(observer):
    import json
    from .receipt_review_column_cutover import read_grid
    catalog=observer.catalog();_,chunks=read_grid(observer);require(observer.catalog()==catalog)
    tables=catalog['valueRanges'];cases=tables[0].get('values',[]);requests=tables[1].get('values',[])
    require(len(cases)>1)
    return migration.prepare(migration.normalize(chunks),[json.loads(row[4])for row in cases[1:]],cases,requests)


def editable(entry,registered):
    from .receipt_review_purposes import KINDS,FIELDS
    if registered or entry.get('hold_reason')or entry['schema']=='receipt-review-b1'and len(entry['candidate_rows'])>100:return set()
    result={7,8}
    if entry['schema']=='receipt-review-b1':result.add(103)
    if entry['schema']=='receipt-review-b1'or entry['kind']in {'legacy_manual','pdf_accounting'}:
        result.update(layout.item_offset(i)+j for i in range(100)for j in range(8))
        if entry.get('kind')!='pdf_accounting':result.add(96)
    if entry['schema']=='receipt-review-purpose-v1':result.update(98+FIELDS.index(key)for key in KINDS[entry['kind']][3])
    return result


def warning_mask(plan):
    registered={r[0]for r in plan['request_rows'][1:]};sid=plan['before']['properties']['sheetId'];ranges=[]
    for case in plan['cases']:
        entry=case['entry'];allowed=editable(entry,entry['request_id']in registered);start=None
        for row,(_,key)in enumerate(layout.fields()):
            logical={'purpose':98,'date':99,'merchant':100,'amount':3 if entry['schema']=='receipt-review-b1'else 101}.get(key,key)
            if logical in allowed:
                if start is None:start=row
            elif start is not None:
                ranges.append(dict(sheetId=sid,startRowIndex=start,endRowIndex=row,startColumnIndex=case['column'],endColumnIndex=case['column']+1));start=None
        if start is not None:ranges.append(dict(sheetId=sid,startRowIndex=start,endRowIndex=len(layout.fields()),startColumnIndex=case['column'],endColumnIndex=case['column']+1))
    return ranges


def promoted_decoration(entry,key,original):
    """Known generated controls for an ordinary case formerly over forty.

    Keep notes, typography, values and custom validation. This only restores
    the input colour/dropdowns that the old capacity hold disabled.
    """
    result=deepcopy(original)
    product=(key-9)//9 if 9<=key<81 else 8+(key-112)//9 if key>=112 else -1
    color=dict(red=1,green=.94,blue=.83)if product>=0 and product%2 else dict(red=1,green=.97,blue=.83)
    result.setdefault('userEnteredFormat',{})['backgroundColor']=color
    rule=lambda values:dict(condition=dict(type='ONE_OF_LIST',values=[dict(userEnteredValue=v)for v in values]),strict=True,showCustomUi=True)
    validation=None;offset=key-layout.item_offset(product)if product>=0 else -1
    if key==8:validation=dict(condition=dict(type='BOOLEAN',values=[dict(userEnteredValue='register:'+entry['request_id']),dict(userEnteredValue='ready:'+entry['request_id'])]),strict=True)
    elif key==96:validation=rule(['税込','税別','不明'])
    elif offset==3:validation=rule(list(dict.fromkeys(c[0]for c in entry['categories'])))
    elif offset==4:validation=rule(list(dict.fromkeys(c[1]for c in entry['categories'])))
    elif offset==5:validation=rule(['商品','外税','値引き'])
    elif offset==6:validation=rule(['指定なし',*[f'商品{n}'for n in range(1,101)]])
    elif offset==7:validation=rule(['採用','除外'])
    prior=original.get('dataValidation');old_target=rule(['指定なし',*[f'商品{n}'for n in range(1,41)]])
    if key!=8 and prior and not(offset==6 and owned_validation(prior)==old_target):validation=prior
    elif validation is not None:validation=validation_patch(prior,validation)
    if validation is None:result.pop('dataValidation',None)
    else:result['dataValidation']=deepcopy(validation)
    return result


def check_readback(plan,current,catalog,requests):
    """Independent full REST postimage, not a mutator's success/status string."""
    from .receipt_review_column_migration import entered,literal,scalar,METADATA_KEY
    from .receipt_review_column_cutover import display_totals
    before=plan['before'];props=deepcopy(before['properties']);props['gridProperties']['rowCount']+=600
    require(current['spreadsheet_id']==before['spreadsheet_id']and current['properties']==props
        and current['column_metadata']==before['column_metadata']and catalog==plan['catalog_rows']and requests==plan['request_rows'])
    prior_fields=layout.fields(40);new_fields=layout.fields();by_column={c['column']:c for c in plan['cases']};logical={}
    target40=dict(condition=dict(type='ONE_OF_LIST',values=[dict(userEnteredValue=v)for v in ['指定なし',*[f'商品{n}'for n in range(1,41)]]]),strict=True,showCustomUi=True)
    target100=dict(condition=dict(type='ONE_OF_LIST',values=[dict(userEnteredValue=v)for v in ['指定なし',*[f'商品{n}'for n in range(1,101)]]]),strict=True,showCustomUi=True)
    registered={r[0]for r in requests[1:]}
    tags=[d for m in current['column_metadata']for d in m.get('developerMetadata',[])if d.get('metadataKey')==METADATA_KEY]
    require(len(tags)==len(plan['cases']))
    for col,case in by_column.items():
        entry=case['entry'];values=[]
        for row,(_,key)in enumerate(new_fields):
            cell=current['cells'][row][col]
            values.append(''if key in {4,5,6}and 'formulaValue'in cell.get('userEnteredValue',{})and not cell.get('effectiveValue')else scalar(cell))
        actual=layout.from_column(values,entry)
        require([v for i,v in enumerate(actual)if i not in {4,5,6}]==[v for i,v in enumerate(case['expanded'])if i not in {4,5,6}])
        if entry['schema']=='receipt-review-b1'or entry.get('kind')=='legacy_manual':require(actual[4:6]==list(display_totals(actual,entry,capacity=100)))
        matches=[t for t in tags if t.get('metadataValue')==entry['case_id']]
        require(len(matches)==1 and matches[0].get('visibility')=='DOCUMENT'and matches[0].get('location')==dict(locationType='COLUMN',
            dimensionRange=dict(sheetId=props['sheetId'],dimension='COLUMNS',startIndex=col,endIndex=col+1)))
        logical[entry['case_id']]=[v for i,v in enumerate(actual)if i not in {4,5,6}]
    allowed_by_col={col:editable(c['entry'],c['entry']['request_id']in registered)for col,c in by_column.items()}
    for row,cells in enumerate(before['cells']):
        mapped=migration.shifted(row)
        require(current['row_metadata'][mapped]==before['row_metadata'][row])
        for col,original in enumerate(cells):
            expected=entered(original);actual=entered(current['cells'][mapped][col]);key=prior_fields[row][1]if row<len(prior_fields)else None
            if col==0 and key=='layout':expected['userEnteredValue']=literal(new_fields[-1][0])
            if col in by_column:
                entry=by_column[col]['entry']
                totals=entry['schema']=='receipt-review-b1'or entry.get('kind')in {'legacy_manual','pdf_accounting'}
                if key in {6,'item_count'}or totals and key in {4,5}:
                    value=actual.get('userEnteredValue',{})
                    require(set(value)=={'formulaValue'}and type(value['formulaValue'])is str and value['formulaValue'].startswith('=')and len(value['formulaValue'])<=48000)
                    expected['userEnteredValue']=value
                elif key in {'legend','section','layout'}:
                    index=next(i for i,(_,k)in enumerate(new_fields)if k==key)
                    expected['userEnteredValue']=literal(layout.to_column(by_column[col]['expanded'],by_column[col]['entry'])[index])
                promoted=entry['schema']=='receipt-review-b1'and 40<len(entry['candidate_rows'])<=100
                generated=False
                if promoted and type(key)is int and key in allowed_by_col[col]:expected=promoted_decoration(entry,key,expected);generated=True
                elif row<388 and type(key)is int and key in allowed_by_col[col]and owned_validation(expected.get('dataValidation'))==target40:
                    product=(key-9)//9 if 9<=key<81 else 8+(key-112)//9 if key>=112 else -1
                    if product>=0 and key-layout.item_offset(product)==6:expected['dataValidation']=validation_patch(expected.get('dataValidation'),target100)
            if col in by_column and generated:
                from .receipt_capacity_derived_steps import generated_cell_equal
                require(generated_cell_equal(actual,expected))
            else:require(actual==expected)
    require(all(scalar(current['cells'][row][0])==label for row,(label,_)in enumerate(new_fields)))
    expanded_columns={col:layout.to_column(case['expanded'],case['entry'])for col,case in by_column.items()}
    for row in [*range(388,928),*range(968,1028)]:
        for col,cell in enumerate(current['cells'][row]):
            require(not any(cell.get(k)for k in ('note','chipRuns','textFormatRuns')))
            if col and col not in by_column:require(scalar(cell)=='')
            if col in by_column:
                expected=expanded_columns[col][row]
                require(cell.get('userEnteredValue',{})==({}if expected==''else literal(expected)))
    original_metadata=before['sheet_metadata'];observed=current['sheet_metadata']
    for key in set(original_metadata)|set(observed):
        if key not in {'protectedRanges','rowGroups'}:require(original_metadata.get(key)==observed.get(key))
    expected_guards=[]
    for source in original_metadata.get('protectedRanges',[]):
        guard=deepcopy(source);guard['range']=migration.shifted_range(guard['range'])
        if 'unprotectedRanges'in guard:guard['unprotectedRanges']=[migration.shifted_range(v)for v in guard['unprotectedRanges']]
        if guard.get('description')=='KakeiboAI 確認: 固定項目・原本・計算結果の誤編集警告':guard['unprotectedRanges']=warning_mask(plan)
        expected_guards.append(guard)
    def guards(values):
        from .receipt_review_capacity_restore import source_shape
        value=dict(sheet_metadata=dict(protectedRanges=[dict(v,unprotectedRanges=v.get('unprotectedRanges',[]))for v in values]))
        return source_shape(value)['sheet_metadata']['protectedRanges']
    require(guards(observed.get('protectedRanges',[]))==guards(expected_guards))
    used=0
    for case in plan['cases']:
        for i in range(8,100):
            v=case['expanded'][layout.item_offset(i):layout.item_offset(i)+9]
            if any(x!=''for x in v[:5])or v[5]not in {'','商品'}or v[6]not in {'','指定なし'}:used=max(used,i+1)
    groups=deepcopy(original_metadata.get('rowGroups',[]))
    for a,b in layout.foldable_ranges():
        if a>=389:groups.append(dict(range=dict(sheetId=props['sheetId'],dimension='ROWS',startIndex=a,endIndex=b),depth=1,collapsed=used<=(a-29)//9))
    canonical_groups=lambda values:sorted((digest(v['range']),v['depth'],v.get('collapsed',False))for v in values)
    require(canonical_groups(observed.get('rowGroups',[]))==canonical_groups(groups))
    return dict(verified=True,cases=len(logical),logical_inputs_digest=digest(logical),catalog_digest=digest(catalog),
        requests_digest=digest(requests),new_uuids=0,financial_write_count=0)


def independent_readback(observer,plan,enabled,stopped):
    from .receipt_review_column_cutover import read_grid
    from .receipt_review_capacity_restore import source_digest
    _,chunks=read_grid(observer);catalog=observer.catalog();current=migration.normalize(chunks,after=True);proof=check_readback(plan,current,
        catalog['valueRanges'][0].get('values',[]),catalog['valueRanges'][1].get('values',[]))
    status=observer.registration_status(plan['cases'][0]['entry']['request_id'])
    require(status['registration_enabled']is enabled and status['backend_enabled']is enabled and status['stopped']is stopped)
    proof['postimage_digest']=source_digest(source_guard(current))
    return proof


def save(native,whole):
    # Preserve the established physical Root limit, including large Japanese
    # text. The old inline cutover decoder and its smaller limits are untouched.
    from .receipt_storage import encode_root,MAX_TEXT_UNITS
    physical=encode_root(whole)
    require(len(encoded(physical).decode('utf8').encode('utf-16-le'))//2<=MAX_TEXT_UNITS)
    native.save(whole)


def cutover(native,config,*,load_backup,capture,observe,guard,port,verify,status,apply,recovery=None):
    """One apply with existing pause/finish/resume. Never resend an unknown RPC.

    All callbacks except the existing native store and Script port are GET-only.
    `verify` must independently compare the same-tab result and all retained
    inputs/IDs/histories, not merely the visible totals or a migration marker.
    """
    require(type(apply)is bool);preflight(native,config,recovery=recovery);guard()
    archive=load_backup(config['backup']);plan=capture();check_plan(plan,archive,config)
    managed=config['receiver_lifecycle']=='pause_and_resume'
    require(status(managed,False))
    before=observe();guard();again=capture();check_plan(again,archive,config)
    require(cases_digest(again)==cases_digest(plan));guard()
    key=digest(config)
    if recovery is not None:
        from . import receipt_review_capacity_recovery as recover
        recover.observe(before,recovery)
        for _ in range(2):
            proof=port.cutover_columns('capacity_verify_no_effect',key,native.transport.binding.file_id,sha256(native.payload).hexdigest())
            require(proof==dict(record_digest=key,no_effect_verified=True,cases=len(plan['cases']),financial_write_count=0))
            require(status(True,False)and observe()==before);guard()
    counts=dict(found=len(plan['cases']),written=0,needs_review=len(plan['cases']),unchanged=0,failure=0)
    if not apply:return counts
    whole=deepcopy(native.value)
    if recovery is None:
        whole.setdefault(HISTORY,{})[key]=dict(schema=SCHEMA,phase='started',config=deepcopy(config),
            native_before_sha256=sha256(native.payload).hexdigest(),unrelated_before_sha256=digest(before),cases=len(plan['cases']))
    else:
        original=recover.original(native,config,recovery)
        whole[HISTORY][key]['recovery']=dict(schema=recover.SCHEMA,phase='started',approval=deepcopy(recovery),
            before_operation=original,no_effect_readback=deepcopy(proof))
    save(native,whole);guard()
    def invoke(action,**expected):
        require(port.cutover_columns('capacity_'+action,key,native.transport.binding.file_id,sha256(native.payload).hexdigest())
            ==dict(record_digest=key,financial_write_count=0,**expected))
    if managed:
        invoke('recovery_pause'if recovery is not None else'pause',receiver_paused=True);require(status(False,False));guard()
    invoke('apply',cases=len(plan['cases']));require(status(False,True));guard()
    require(observe()==before)
    proof=verify(plan,False,True);require(proof['verified']is True);guard()
    whole=deepcopy(native.value);whole[HISTORY][key].update(phase='verified',readback=deepcopy(proof));save(native,whole);guard()
    invoke('finish',verified=True);require(status(False,False) and verify(plan,False,False)==proof);guard()
    if managed:
        whole=deepcopy(native.value);whole[HISTORY][key]['phase']='restart_started';save(native,whole);guard()
        invoke('resume',receiver_resumed=True);require(status(True,False) and verify(plan,True,False)==proof);guard()
    require(observe()==before);guard()
    whole=deepcopy(native.value);whole[HISTORY][key]['phase']='complete'
    if recovery is not None:whole[HISTORY][key]['recovery']['phase']='complete'
    save(native,whole);guard()
    return counts
