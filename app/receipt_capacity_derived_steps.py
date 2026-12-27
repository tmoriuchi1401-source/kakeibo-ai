"""Bounded derived-only completion. Unknown deliveries are never replayed.

The original structural attempt and failed derived attempt remain verbatim.
Each newly computed missing-control delta gets its own durable intent and full
independent writable-grid readback before the next delta can be prepared.
"""
from copy import deepcopy
from hashlib import sha256
import json,re,sys,time
from . import receipt_review_capacity_cutover as c,receipt_capacity_completion as old
from .receipt_review_capacity_restore import source_digest,source_equal,snapshot_digest,archive_plan
from .page_receipt_model import digest
from .receipt_timing import timed
from .receipt_generated_validation import MASK as VALIDATION_MASK,patch as validation_patch,owned as owned_validation,postimage as validation_postimage

SCHEMA='receipt-capacity-derived-steps-v1'
KEY='review_capacity_derived_steps'
RESUME_SCHEMA='receipt-capacity-derived-steps-reconcile-v1'
RESUME_KEY='review_capacity_derived_steps_reconcile'
STOP_KEY='review_capacity_derived_steps_keep_stopped'
STOP_RESUME_KEY='review_capacity_derived_steps_keep_stopped_reconcile'
FIELDS=old.FIELDS
LIMIT=64
MAX_NEW_STEPS=8
MAX_RUN_SECONDS=900
PACKED='receipt-capacity-derived-proposal-v1'


def pack_proposal(proposal,values=None):
    from .receipt_review_column_cutover import pack_archive
    if values is not None:
        from .receipt_capacity_derived_values import intern
        proposal=intern(proposal,values)
    text=json.dumps(proposal,ensure_ascii=True,sort_keys=True,separators=(',',':'),allow_nan=False)
    c.require(0<len(text)<=4000000)
    return dict(schema=PACKED,length=len(text),sha256=sha256(text.encode('ascii')).hexdigest(),typed_sha256=snapshot_digest(proposal),
        archives=[pack_archive(dict(derived_fragment=text[start:start+200000]))for start in range(0,len(text),200000)])


def unpack_proposal(value,values=None,*,raw=False):
    from .receipt_review_column_cutover import unpack_archive
    fields={'schema','length','sha256','archives'}
    c.require(type(value)is dict and set(value)in (fields,fields|{'typed_sha256'})and value['schema']==PACKED
        and type(value['length'])is int and 0<value['length']<=4000000
        and type(value['archives'])is list and 0<len(value['archives'])<=20)
    parts=[]
    for archive in value['archives']:
        fragment=unpack_archive(archive);c.require(type(fragment)is dict and set(fragment)=={'derived_fragment'}
            and type(fragment['derived_fragment'])is str and fragment['derived_fragment'].isascii()and 0<len(fragment['derived_fragment'])<=200000)
        parts.append(fragment['derived_fragment'])
    text=''.join(parts);c.require(len(text)==value['length']and sha256(text.encode()).hexdigest()==value['sha256'])
    result=json.loads(text);c.require(json.dumps(result,ensure_ascii=True,sort_keys=True,separators=(',',':'),allow_nan=False)==text)
    if 'typed_sha256'in value:c.require(snapshot_digest(result)==value['typed_sha256'])
    if values is not None and not raw:
        from .receipt_capacity_derived_values import expand
        result=expand(result,values)
    return result


def checked(value,config):
    c.require(type(value)is dict and set(value)==FIELDS and value.get('schema')in {SCHEMA,RESUME_SCHEMA})
    old.checked(dict(value,schema=old.SCHEMA),config)
    return value


def selection(env,config):
    info=json.loads(env.get('GOOGLE_RECEIPT_OWNER_TOKEN_JSON','null'))
    selected=[info[k]for k in (KEY,RESUME_KEY,STOP_KEY,STOP_RESUME_KEY)if k in info]if type(info)is dict else []
    c.require(len(selected)<=1)
    if not selected:return None
    value=selected[0];c.require(type(value)is dict)
    c.require(not any(k in info for k in (old.KEY,'review_capacity_no_effect','review_capacity_no_effect_continuation',
        'review_pdf_draft_refresh','review_column_restore','review_column_no_effect')))
    c.require(value.get('schema')==(RESUME_SCHEMA if RESUME_KEY in info or STOP_RESUME_KEY in info else SCHEMA));return checked(value,config)


def keep_stopped(env):
    info=json.loads(env.get('GOOGLE_RECEIPT_OWNER_TOKEN_JSON','null'))
    return type(info)is dict and any(k in info for k in (STOP_KEY,STOP_RESUME_KEY))


def interrupted(operation,config):
    base=deepcopy(operation);completion=base.pop('completion',None)
    c.require(type(completion)is dict and set(completion)=={'schema','phase','approval','before_operation','partial_readback','readback'}
        and completion['schema']==old.SCHEMA and completion['phase']=='started' and completion['readback']=={}
        and completion['before_operation']==base and base.get('phase')=='started'
        and set(base)=={'schema','phase','config','native_before_sha256','unrelated_before_sha256','cases'})
    approval=old.checked(completion['approval'],config)
    c.require(digest(base)==approval['operation_digest'] and completion['partial_readback'].get('inputs_verified')is True
        and completion['partial_readback'].get('partial_source_digest')==approval['before_source_digest'])
    return base


def preflight(native,config,approval):
    from . import receipt_capacity_no_effect as no_effect
    c.validate_configuration(config);checked(approval,config)
    operation=native.value.get(c.HISTORY,{}).get(digest(config))
    c.require(native.transport.binding.file_id==config['native_file_id'] and native.spreadsheet_id!=config['spreadsheet_id']
        and native.value['manifest']['owner_email']==config['backup']['owner_email']
        and sha256(native.payload).hexdigest()==approval['before_native_sha256'] and digest(operation)==approval['operation_digest'])
    if approval['schema']==RESUME_SCHEMA:
        record=guard_record(operation,complete=False);c.require(operation['phase']in {'started','verified','restart_started'})
        base=interrupted(record['before_operation'],config)
    else:base=interrupted(operation,config)
    no_effect.failed(native.value,digest(config),base)
    return deepcopy(operation)


def color_equal(actual,wanted):
    if not isinstance(actual,dict)or not isinstance(wanted,dict):return actual==wanted
    return (set(actual)<= {'red','green','blue','alpha'} and set(wanted)<= {'red','green','blue','alpha'}
        and all(type(actual.get(k,0))in {int,float} and type(wanted.get(k,0))in {int,float}
            and abs(actual.get(k,0)-wanted.get(k,0))<1/255+1e-7 for k in ('red','green','blue'))
        and actual.get('alpha',1)==wanted.get('alpha',1))


def generated_cell_equal(actual,wanted):
    """Compare an explicitly generated cosmetic mask; everything else exact."""
    expected=deepcopy(wanted);observed=actual.get('userEnteredFormat',{});fmt=expected.get('userEnteredFormat',{})
    if 'backgroundColor'in fmt:
        if not color_equal(observed.get('backgroundColor'),fmt['backgroundColor']):return False
        fmt['backgroundColor']=deepcopy(observed['backgroundColor'])
        if 'backgroundColorStyle'in observed:
            style=observed['backgroundColorStyle']
            if set(style)!={'rgbColor'}or style['rgbColor']!=observed['backgroundColor']:return False
            fmt['backgroundColorStyle']=deepcopy(style)
    return actual==expected


def partial_readback(plan,image,catalog,requests):
    """Already-delivered generated controls may be old OR their exact target.

    Only a comparison copy is projected back to the first partial format. Its
    positive input proof is reused; the bound source digest is the REAL image.
    """
    from .receipt_review_column_migration import entered
    from . import receipt_review_layout as layout
    projected=deepcopy(image);registered={r[0]for r in requests[1:]}
    for case in plan['cases']:
        col=case['column'];entry=case['entry'];allowed=c.editable(entry,entry['request_id']in registered)
        promoted=entry['schema']=='receipt-review-b1'and 40<len(entry['candidate_rows'])<=100
        for row,(_,key)in enumerate(layout.fields(40)):
            mapped=c.migration.shifted(row);original=entered(plan['before']['cells'][row][col]);actual=entered(image['cells'][mapped][col])
            if promoted and type(key)is int and key in allowed:
                generated=c.promoted_decoration(entry,key,original)
                c.require(actual==original or generated_cell_equal(actual,generated))
                projected['cells'][mapped][col]=deepcopy(plan['before']['cells'][row][col])
            elif row<388 and type(key)is int and key in allowed and actual.get('dataValidation')!=original.get('dataValidation'):
                product=(key-9)//9 if 9<=key<81 else 8+(key-112)//9 if key>=112 else -1
                rule=lambda n:dict(condition=dict(type='ONE_OF_LIST',values=[dict(userEnteredValue=v)for v in ['指定なし',*[f'商品{i}'for i in range(1,n+1)]]]),strict=True,showCustomUi=True)
                c.require(product>=0 and key-layout.item_offset(product)==6 and owned_validation(original.get('dataValidation'))==rule(40)
                    and actual.get('dataValidation')==validation_patch(original.get('dataValidation'),rule(100)))
                check=deepcopy(actual);check['dataValidation']=deepcopy(original['dataValidation']);c.require(check==original)
                projected['cells'][mapped][col]['dataValidation']=deepcopy(original['dataValidation'])
    proof=old.partial_readback(plan,projected,catalog,requests)
    proof['partial_source_digest']=source_digest(c.source_guard(image));return proof


def check_proposal(value,plan):
    from . import receipt_review_layout as layout
    c.require(type(value)is dict and set(value)=={'kind','payload','cells','digest'}
        and value['kind']in {'decoration','formulas','warning','done'} and type(value['payload'])is list
        and type(value['cells'])is int and 0<=value['cells']<=4096
        and snapshot_digest({k:value[k]for k in ('kind','payload','cells')})==value['digest'])
    kind=value['kind'];payload=value['payload'];sid=plan['before']['properties']['sheetId']
    cases={x['column']:x for x in plan['cases']};columns=set(cases);count=0;seen=set();layout_fields=layout.fields()
    registered={r[0]for r in plan['request_rows'][1:]}
    allowed_by_column={col:c.editable(case['entry'],case['entry']['request_id']in registered)for col,case in cases.items()}
    if kind=='done':c.require(not payload and value['cells']==0);return value
    c.require(payload and len(json.dumps(payload,ensure_ascii=False,separators=(',',':')).encode())<=(2000000 if kind=='warning'else 1048576))
    if kind=='decoration':
        for item in payload:
            c.require(type(item)is dict and set(item)=={'repeatCell'})
            body=item['repeatCell'];c.require(set(body)=={'range','cell','fields'})
            region=body['range'];c.require(set(region)=={'sheetId','startRowIndex','endRowIndex','startColumnIndex','endColumnIndex'}
                and all(type(v)is int for v in region.values()) and region['sheetId']==sid
                and 0<=region['startRowIndex']<region['endRowIndex']<=len(layout_fields)
                and 1<=region['startColumnIndex']<region['endColumnIndex'] and set(range(region['startColumnIndex'],region['endColumnIndex']))<=columns
                and body['fields']in {'dataValidation','userEnteredFormat.backgroundColor,dataValidation',VALIDATION_MASK,'userEnteredFormat.backgroundColor,'+VALIDATION_MASK,'userEnteredFormat.backgroundColorStyle,dataValidation','userEnteredFormat.backgroundColorStyle,'+VALIDATION_MASK}
                and type(body['cell'])is dict and set(body['cell'])<= {'dataValidation','userEnteredFormat'}
                and set(body['cell'].get('userEnteredFormat',{}))<= {'backgroundColor','backgroundColorStyle'})
            if 'backgroundColorStyle'in body['cell'].get('userEnteredFormat',{}):
                c.require('userEnteredFormat.backgroundColorStyle'in body['fields']
                    and set(body['cell']['userEnteredFormat'])=={'backgroundColorStyle'}
                    and set(body['cell']['userEnteredFormat']['backgroundColorStyle'])=={'rgbColor'})
            if VALIDATION_MASK in body['fields']:
                c.require(type(body['cell'].get('dataValidation'))is dict and not set(body['cell']['dataValidation'])-{'condition','strict','showCustomUi'})
            count+=(region['endRowIndex']-region['startRowIndex'])*(region['endColumnIndex']-region['startColumnIndex'])
            for row in range(region['startRowIndex'],region['endRowIndex']):
                key=layout_fields[row][1]
                for col in range(region['startColumnIndex'],region['endColumnIndex']):
                    c.require((row,col)not in seen);seen.add((row,col))
                    if 388<=row<928 or 968<=row<1028:continue
                    entry=cases[col]['entry'];allowed=allowed_by_column[col]
                    promoted=entry['schema']=='receipt-review-b1'and 40<len(entry['candidate_rows'])<=100
                    product=(key-9)//9 if type(key)is int and 9<=key<81 else 8+(key-112)//9 if type(key)is int and key>=112 else -1
                    c.require(type(key)is int and key in allowed and (promoted or row<388 and product>=0 and key-layout.item_offset(product)==6))
    elif kind=='formulas':
        ids={d['metadataId']:cases[col]['entry']for col in columns for d in plan['before']['column_metadata'][col].get('developerMetadata',[])
            if d.get('metadataKey')=='receipt_review_case_column_v1'and d.get('metadataValue')==cases[col]['entry']['case_id']}
        for item in payload:
            c.require(set(item)=={'dataFilter','majorDimension','values'} and item['majorDimension']=='ROWS'
                and set(item['dataFilter'])=={'developerMetadataLookup'} and set(item['dataFilter']['developerMetadataLookup'])=={'metadataId'}
                and item['dataFilter']['developerMetadataLookup']['metadataId']in ids
                and len(item['values'])==len(layout_fields))
            metadata_id=item['dataFilter']['developerMetadataLookup']['metadataId'];entry=ids[metadata_id]
            fields={6,'item_count'}|({4,5}if entry['schema']=='receipt-review-b1'or entry.get('kind')in {'legacy_manual','pdf_accounting'}else set())
            allowed={i for i,(_,key)in enumerate(layout_fields)if key in fields}
            for row,cell in enumerate(item['values']):
                c.require(type(cell)is list and len(cell)==1 and (cell[0]is None or row in allowed
                    and type(cell[0])is str and cell[0].startswith('=') and len(cell[0])<=48000))
                count+=cell[0]is not None
                if cell[0]is not None:c.require((metadata_id,row)not in seen);seen.add((metadata_id,row))
    else:
        c.require(len(payload)==1 and set(payload[0])=={'updateProtectedRange'})
        body=payload[0]['updateProtectedRange'];c.require(set(body)=={'protectedRange','fields'} and body['fields']=='unprotectedRanges')
        rule=body['protectedRange'];c.require(set(rule)=={'protectedRangeId','unprotectedRanges'} and rule['unprotectedRanges']==c.warning_mask(plan))
        matches=[r for r in plan['before']['sheet_metadata'].get('protectedRanges',[])if r['protectedRangeId']==rule['protectedRangeId']]
        c.require(len(matches)==1 and matches[0].get('warningOnly')is True
            and matches[0].get('description')=='KakeiboAI 確認: 固定項目・原本・計算結果の誤編集警告')
    c.require(count==value['cells']);return value


def verify_delta(plan,before,after,proposal):
    """Only this exact new delta may differ; all owner data stays byte-exact."""
    check_proposal(proposal,plan);expected=deepcopy(before);kind=proposal['kind']
    if kind=='decoration':
        for item in proposal['payload']:
            body=item['repeatCell'];r=body['range'];wanted=body['cell']
            for row in range(r['startRowIndex'],r['endRowIndex']):
                for col in range(r['startColumnIndex'],r['endColumnIndex']):
                    target=expected['cells'][row][col];actual=after['cells'][row][col]
                    if VALIDATION_MASK in body['fields']:target['dataValidation']=validation_postimage(target.get('dataValidation'),wanted['dataValidation'],actual.get('dataValidation'))
                    elif 'dataValidation'in wanted:target['dataValidation']=deepcopy(wanted['dataValidation'])
                    else:target.pop('dataValidation',None)
                    if 'userEnteredFormat.backgroundColor'in body['fields']:
                        fmt_wanted=wanted.get('userEnteredFormat',{})
                        color=fmt_wanted.get('backgroundColor',fmt_wanted.get('backgroundColorStyle',{}).get('rgbColor'))
                        observed=actual.get('userEnteredFormat',{});c.require(color_equal(observed.get('backgroundColor'),color))
                        fmt=target.setdefault('userEnteredFormat',{});fmt['backgroundColor']=deepcopy(observed['backgroundColor'])
                        if 'backgroundColorStyle'in observed:
                            style=observed['backgroundColorStyle'];c.require(set(style)=={'rgbColor'} and style['rgbColor']==observed['backgroundColor'])
                            fmt['backgroundColorStyle']=deepcopy(style)
    elif kind=='formulas':
        ids={d['metadataId']:col for col,meta in enumerate(before['column_metadata'])for d in meta.get('developerMetadata',[])}
        for item in proposal['payload']:
            col=ids[item['dataFilter']['developerMetadataLookup']['metadataId']]
            for row,cell in enumerate(item['values']):
                if cell[0]is not None:expected['cells'][row][col]['userEnteredValue']=dict(formulaValue=cell[0])
    elif kind=='warning':
        rule=proposal['payload'][0]['updateProtectedRange']['protectedRange'];matches=[r for r in expected['sheet_metadata']['protectedRanges']if r['protectedRangeId']==rule['protectedRangeId']]
        c.require(len(matches)==1);matches[0]['unprotectedRanges']=deepcopy(rule['unprotectedRanges'])
    c.require(source_equal(c.source_guard(expected),c.source_guard(after)))
    return source_digest(c.source_guard(after))


def capture_preimage(plan,image,proposal,values=None):
    """Deduplicate only the touched fields, for positive read-only recovery."""
    check_proposal(proposal,plan);kind=proposal['kind'];templates=[];lookup={};cells=[]
    def put(row,col,paths):
        cell=image['cells'][row][col];values={}
        for path in paths:
            at=cell
            for key in path.split('.'):
                if key not in at:break
                at=at[key]
            else:values[path]=deepcopy(at)
        template=dict(paths=paths,values=values,format_existed='userEnteredFormat'in cell)
        key=json.dumps(template,ensure_ascii=True,sort_keys=True,separators=(',',':'))
        if key not in lookup:lookup[key]=len(templates);templates.append(template)
        cells.append([row,col,lookup[key]])
    warning=None
    if kind=='decoration':
        for item in proposal['payload']:
            b=item['repeatCell'];r=b['range'];paths=['dataValidation']
            if 'userEnteredFormat.backgroundColor'in b['fields']:paths+=['userEnteredFormat.backgroundColor','userEnteredFormat.backgroundColorStyle']
            for row in range(r['startRowIndex'],r['endRowIndex']):
                for col in range(r['startColumnIndex'],r['endColumnIndex']):put(row,col,paths)
    elif kind=='formulas':
        ids={d['metadataId']:col for col,meta in enumerate(image['column_metadata'])for d in meta.get('developerMetadata',[])}
        for item in proposal['payload']:
            for row,cell in enumerate(item['values']):
                if cell[0]is not None:put(row,ids[item['dataFilter']['developerMetadataLookup']['metadataId']],['userEnteredValue'])
    elif kind=='warning':
        rid=proposal['payload'][0]['updateProtectedRange']['protectedRange']['protectedRangeId']
        rule=next(r for r in image['sheet_metadata']['protectedRanges']if r['protectedRangeId']==rid)
        warning=dict(protectedRangeId=rid,present='unprotectedRanges'in rule,value=deepcopy(rule.get('unprotectedRanges',[])))
    c.require(len(cells)<=4096)
    # Lossless address runs: a repeated style/validation template does not need
    # thousands of separately stored row/column triples. No missing coordinate
    # or intervening template can be bridged by a run.
    rows={}
    for row,col,index in cells:rows.setdefault(row,[]).append((col,index))
    horizontal=[]
    for row,row_values in sorted(rows.items()):
        row_values.sort();c.require(len({col for col,_ in row_values})==len(row_values));start=end=None;prior=None
        for col,index in row_values:
            if end==col and index==prior:end+=1
            else:
                if start is not None:horizontal.append([row,row+1,start,end,prior])
                start=col;end=col+1;prior=index
        if start is not None:horizontal.append([row,row+1,start,end,prior])
    ranges=[];last={}
    for region in horizontal:
        key=tuple(region[2:]);previous=last.get(key)
        if previous is not None and previous[1]==region[0]:previous[1]=region[1]
        else:ranges.append(region);last[key]=region
    c.require(sum((r[1]-r[0])*(r[3]-r[2])for r in ranges)==len(cells))
    return pack_proposal(dict(schema='receipt-capacity-derived-preimage-v2',templates=templates,ranges=ranges,cells_count=len(cells),warning=warning),values)


def restore_preimage(image,packed,values=None):
    inverse=unpack_proposal(packed,values);cells=preimage_coordinates(inverse)
    result=deepcopy(image);seen=set();allowed={'dataValidation','userEnteredValue','userEnteredFormat.backgroundColor','userEnteredFormat.backgroundColorStyle'}
    for row,col,index in cells:
        c.require(all(type(v)is int for v in (row,col,index))and 0<=row<len(result['cells'])and 1<=col<len(result['column_metadata'])
            and 0<=index<len(inverse['templates'])and(row,col)not in seen);seen.add((row,col))
        template=inverse['templates'][index];c.require(set(template)=={'paths','values','format_existed'}and type(template['paths'])is list
            and set(template['paths'])<=allowed and type(template['values'])is dict and set(template['values'])<=set(template['paths'])
            and type(template['format_existed'])is bool)
        cell=result['cells'][row][col]
        for path in template['paths']:
            keys=path.split('.');at=cell
            for key in keys[:-1]:at=at.setdefault(key,{})
            if path in template['values']:at[keys[-1]]=deepcopy(template['values'][path])
            else:at.pop(keys[-1],None)
        if not template['format_existed']and cell.get('userEnteredFormat')=={}:cell.pop('userEnteredFormat',None)
    if inverse['warning']is not None:
        value=inverse['warning'];c.require(set(value)=={'protectedRangeId','present','value'}and type(value['present'])is bool)
        matches=[r for r in result['sheet_metadata'].get('protectedRanges',[])if r['protectedRangeId']==value['protectedRangeId']]
        c.require(len(matches)==1)
        if value['present']:matches[0]['unprotectedRanges']=deepcopy(value['value'])
        else:matches[0].pop('unprotectedRanges',None)
    return result


def preimage_coordinates(inverse):
    c.require(type(inverse)is dict and type(inverse.get('templates'))is list)
    if inverse.get('schema')=='receipt-capacity-derived-preimage-v1':
        c.require(set(inverse)=={'schema','templates','cells','warning'}and type(inverse['cells'])is list and len(inverse['cells'])<=4096)
        return inverse['cells']
    c.require(inverse.get('schema')=='receipt-capacity-derived-preimage-v2'and set(inverse)=={'schema','templates','ranges','cells_count','warning'}
        and type(inverse['ranges'])is list and len(inverse['ranges'])<=4096 and type(inverse['cells_count'])is int and 0<=inverse['cells_count']<=4096)
    cells=[];seen=set()
    for region in inverse['ranges']:
        c.require(type(region)is list and len(region)==5 and all(type(v)is int for v in region))
        start,end,low,high,index=region;c.require(0<=start<end<=2000 and 1<=low<high<=512 and 0<=index<len(inverse['templates']))
        c.require(len(cells)+(end-start)*(high-low)<=4096)
        for row in range(start,end):
            for col in range(low,high):
                c.require((row,col)not in seen);seen.add((row,col));cells.append([row,col,index])
    c.require(len(cells)==inverse['cells_count']);return cells


def reconcile_pending(plan,image,step,values=None):
    """No writes: prove whole delivery or whole no-effect; partial stays STOP."""
    c.require(step['phase']=='started' and step['after_source_digest']=='')
    current=source_digest(c.source_guard(image));proposal=unpack_proposal(step['proposal'],values)
    if current==step['before_source_digest']:return dict(effect='no_effect',after_source_digest=current)
    before=restore_preimage(image,step['preimage'],values)
    c.require(source_digest(c.source_guard(before))==step['before_source_digest'])
    c.require(verify_delta(plan,before,image,proposal)==current)
    return dict(effect='delivered',after_source_digest=current)


def guard_record(operation,*,complete):
    from . import receipt_capacity_derived_values as pooled
    fields={'schema','phase','approval','before_operation','current_source_digest','steps','readback','resumptions'}
    record=operation.get('derived_steps');c.require(type(record)is dict and set(record)in (fields,fields|{'values'})
        and record['schema']==SCHEMA and record['phase']==('complete'if complete else 'running'))
    approval=checked(record['approval'],operation['config']);c.require(approval['schema']==SCHEMA)
    before=record['before_operation'];interrupted(before,operation['config'])
    c.require(digest(before)==approval['operation_digest'] and type(record['steps'])is list and 0<=len(record['steps'])<=LIMIT)
    base=deepcopy(operation);base.pop('derived_steps');base.pop('readback',None);base['phase']='started'
    c.require(base==before);current=approval['before_source_digest']
    values=record.get('values',{})
    c.require(all(type(step)is dict and set(step)=={'phase','before_source_digest','proposal','after_source_digest','preimage'}for step in record['steps']))
    pooled.validate(values,[step[name]for step in record['steps']for name in ('proposal','preimage')])
    for index,step in enumerate(record['steps']):
        c.require(set(step)=={'phase','before_source_digest','proposal','after_source_digest','preimage'} and step['before_source_digest']==current
            and step['phase']in {'started','verified'} and (step['phase']=='verified' or not complete and index==len(record['steps'])-1))
        proposal=unpack_proposal(step['proposal'],values)
        inverse=unpack_proposal(step['preimage'],values);preimage_coordinates(inverse)
        c.require(type(proposal)is dict and set(proposal)=={'kind','payload','cells','digest'}
            and snapshot_digest({k:proposal[k]for k in ('kind','payload','cells')})==proposal['digest'])
        if step['phase']=='verified':c.require(re.fullmatch('[a-f0-9]{64}',step['after_source_digest'])is not None);current=step['after_source_digest']
        else:c.require(step['after_source_digest']=='')
    c.require(current==record['current_source_digest'])
    c.require(type(record['resumptions'])is list and len(record['resumptions'])<=LIMIT)
    for index,proof in enumerate(record['resumptions']):
        c.require(type(proof)is dict and set(proof)=={'approval','effect','step','after_source_digest','phase'}and proof['effect']in {'no_effect','delivered','read_only'}
            and type(proof['step'])is int and 0<=proof['step']<=len(record['steps'])
            and proof['approval'].get('schema')==RESUME_SCHEMA and proof['phase']in {'started','verified','restart_started'})
        checked(proof['approval'],operation['config']);c.require(proof['approval']['before_source_digest']==proof['after_source_digest'])
        from .receipt_stopped_capacity_parent import reference_proof
        reference_proof(proof['approval']['approval_reference'])
        if proof['effect']!='read_only':c.require(proof['step']>0 and record['steps'][proof['step']-1]['phase']=='verified'
            and record['steps'][proof['step']-1]['after_source_digest']==proof['after_source_digest'])
        # Reconstruct the exact operation that this separately bound approval
        # observed. Later deltas/resumptions must not rewrite the old proof.
        checkpoint=deepcopy(operation);checkpoint['phase']=proof['phase'];prior=checkpoint['derived_steps']
        prior['phase']='running';prior['steps']=prior['steps'][:proof['step']];prior['resumptions']=prior['resumptions'][:index]
        if 'values'in prior:prior['values']=pooled.prefix(values,[step[name]for step in prior['steps']for name in ('proposal','preimage')])
        if proof['effect']!='read_only':prior['steps'][-1].update(phase='started',after_source_digest='')
        last=prior['steps'][-1]if prior['steps']else None
        prior['current_source_digest']=(last['after_source_digest']if last['phase']=='verified'else last['before_source_digest'])if last else approval['before_source_digest']
        if proof['phase']=='started':checkpoint.pop('readback',None);prior['readback']={}
        c.require(digest(checkpoint)==proof['approval']['operation_digest'])
    if complete:c.require(operation['phase']=='complete' and operation.get('readback')==record['readback']
        and record['readback'].get('verified')is True and record['readback'].get('postimage_digest')==current)
    return record


def finish(native,key,proof,*,rpc,status,verify,plan,observe,unrelated,guard):
    """Positive receiver-state reconciliation; never resend an applied phase."""
    phase=native.value[c.HISTORY][key]['phase']
    if phase=='verified':
        if status(False,True):c.require(rpc('finish')==dict(record_digest=key,verified=True,financial_write_count=0))
        else:c.require(status(False,False))
        c.require(status(False,False)and verify(plan,False,False)==proof and observe()==unrelated);guard()
        whole=deepcopy(native.value);whole[c.HISTORY][key]['phase']='restart_started';c.save(native,whole);guard()
    else:c.require(phase=='restart_started')
    if status(False,False):c.require(rpc('resume')==dict(record_digest=key,receiver_resumed=True,financial_write_count=0))
    else:c.require(status(True,False))
    c.require(status(True,False)and verify(plan,True,False)==proof and observe()==unrelated);guard()
    whole=deepcopy(native.value);whole[c.HISTORY][key]['phase']='complete';whole[c.HISTORY][key]['derived_steps']['phase']='complete'
    guard_record(whole[c.HISTORY][key],complete=True);c.save(native,whole);guard()


def repair_observations(image):
    errors=[]
    for row,cells in enumerate(image['cells']):
        for col,cell in enumerate(cells):
            effective=cell.get('effectiveValue',{})
            if not effective or set(effective) in ({'stringValue'},{'numberValue'},{'boolValue'}):
                continue
            entered=cell.get('userEnteredValue',{})
            error=effective.get('errorValue')
            c.require(row in (6,7) and col>0 and set(entered)=={'formulaValue'} and type(entered['formulaValue'])is str
                and set(effective)=={'errorValue'} and type(error)is dict and set(error)=={'type','message'}
                and error['type']=='REF' and type(error['message'])is str and re.search('循環|circular',error['message'],re.I))
            errors.append(dict(row=row,col=col,previous=entered['formulaValue'],error=effective))
            c.require(len(errors)<=28)
    return sorted(errors,key=lambda item:(item['col'],item['row']))


def repair_results(after,pin):
    results=[]
    for item in pin:
        row,col=item['row'],item['col']
        effective=after['cells'][row][col].get('effectiveValue',{})
        value=effective.get('numberValue')
        if row==7 and effective in ({},{'stringValue':''}):
            value=''
        else:
            c.require(set(effective)=={'numberValue'} and type(value)in (int,float))
        results.append(dict(row=row,col=col,value=value))
    return results


def run_formula_repair(native,key,original,approval,scope,plan,image,*,capture,check_protected,port,started,apply,guard):
    record=original['derived_steps']
    c.require(original['phase']=='started' and record['steps'] and record['steps'][-1]['phase']=='verified'
        and len(record['steps'])<LIMIT and len(record['resumptions'])<LIMIT and
        record['current_source_digest']==approval['before_source_digest'] and scope['after_digest']!=record['current_source_digest']
        and not any(p['approval']['approval_reference']==approval['approval_reference']for p in record['resumptions']))
    pin=repair_observations(image)
    c.require(len(pin)==28 and snapshot_digest(pin)==scope['pin_digest'])
    counts=dict(found=len(plan['cases']),written=0,needs_review=len(plan['cases']),unchanged=0,failure=0)
    if not apply:
        return counts

    def rpc(action):
        return port.cutover_columns('capacity_'+action+'_formula_repair',key,native.transport.binding.file_id,
            sha256(native.payload).hexdigest(),formula_repair=scope)

    c.require(time.monotonic()-started<MAX_RUN_SECONDS)
    proposal=check_proposal(rpc('plan'),plan)
    c.require(proposal['kind']=='formulas' and proposal['cells']==28 and proposal['digest']==scope['delta_digest'])
    ids={tag['metadataId']:col for col,meta in enumerate(image['column_metadata'])
         for tag in meta.get('developerMetadata',[]) if tag.get('metadataKey')=='receipt_review_case_column_v1'}
    targets={(row,ids[item['dataFilter']['developerMetadataLookup']['metadataId']])
             for item in proposal['payload'] for row,value in enumerate(item['values']) if value[0] is not None}
    c.require(targets=={(item['row'],item['col'])for item in pin})
    check_protected()
    c.require(time.monotonic()-started<MAX_RUN_SECONDS)
    body=deepcopy(native.value);pending=body[c.HISTORY][key]['derived_steps']
    before_digest=pending['current_source_digest'];values=pending.setdefault('values',{})
    pending['resumptions'].append(dict(approval=deepcopy(approval),step=len(pending['steps']),
        phase='started',effect='read_only',after_source_digest=before_digest))
    pending['steps'].append(dict(phase='started',before_source_digest=before_digest,after_source_digest='',
        proposal=pack_proposal(proposal,values),preimage=capture_preimage(plan,image,proposal,values)))
    guard_record(body[c.HISTORY][key],complete=False)
    c.save(native,body);guard()
    c.require(time.monotonic()-started<MAX_RUN_SECONDS)
    c.require(rpc('apply')==dict(record_digest=key,delta_digest=proposal['digest'],financial_write_count=0))
    after=capture()
    after_digest=verify_delta(plan,image,after,proposal)
    c.require(after_digest==scope['after_digest'] and not repair_observations(after)
        and snapshot_digest(repair_results(after,pin))==scope['results_digest'])
    check_protected()
    body=deepcopy(native.value);verified=body[c.HISTORY][key]['derived_steps']
    verified['steps'][-1].update(phase='verified',after_source_digest=after_digest)
    verified['current_source_digest']=after_digest
    c.require(verified['steps'][:-1]==record['steps'] and verified['resumptions'][:-1]==record['resumptions'])
    guard_record(body[c.HISTORY][key],complete=False)
    c.save(native,body);guard()
    print(json.dumps(dict(event='receipt_capacity_formula_repair_verified',formula_cells=28,financial_writes=0)),file=sys.stderr,flush=True)
    return counts


def run(native,config,approval,*,load_backup,capture,observe,guard,port,verify,status,apply,keep_stopped=False,maintenance=None):
    from . import receipt_capacity_no_effect as no_effect
    started=time.monotonic();c.require(type(apply)is bool and type(keep_stopped)is bool);original=preflight(native,config,approval);key=digest(config);guard()
    archive=load_backup(config['backup']);plan=archive_plan(archive,config['spreadsheet_id']);c.check_plan(plan,archive,config)
    resuming=approval['schema']==RESUME_SCHEMA
    frozen=original['derived_steps']['before_operation']if resuming else original
    unrelated=observe()
    next_delta=None
    reconcile_delta=None
    formula_repair=None
    if maintenance is None:no_effect.observation(native.value,key,interrupted(frozen,config),unrelated)
    else:
        from .receipt_stopped_capacity_parent import checked as maintenance_checked,validate_observation,reference
        maintenance=maintenance_checked(maintenance)
        c.require(keep_stopped and resuming and all(maintenance[k]==approval[k]for k in ('before_native_sha256','record_digest','operation_digest')))
        c.require(approval['approval_reference']==reference(maintenance))
        validate_observation(native.value,key,interrupted(frozen,config),unrelated,maintenance)
        next_delta=maintenance.get('next_delta')
        reconcile_delta=maintenance.get('reconcile_delta')
        formula_repair=maintenance.get('formula_repair')
    image,catalog,requests=capture()
    if resuming:c.require(catalog==plan['catalog_rows']and requests==plan['request_rows']);partial=dict(partial_source_digest=source_digest(c.source_guard(image)))
    else:partial=partial_readback(plan,image,catalog,requests)
    c.require(partial['partial_source_digest']==approval['before_source_digest'])
    phase=original['phase'];observed_status=(False,True)
    if keep_stopped:c.require(phase in {'started','verified'} and status(False,True))
    if not keep_stopped and resuming and phase=='verified':observed_status=(False,True)if status(False,True)else(False,False)
    elif not keep_stopped and resuming and phase=='restart_started':observed_status=(False,False)if status(False,False)else(True,False)
    c.require(status(*observed_status));guard()
    if formula_repair is not None:
        def capture_repair_postimage():
            after,after_catalog,after_requests=capture()
            c.require(after_catalog==catalog and after_requests==requests)
            return after

        def check_repair_protected():
            c.require(observe()==unrelated and status(False,True));guard()

        return run_formula_repair(native,key,original,approval,formula_repair,plan,image,
            capture=capture_repair_postimage,check_protected=check_repair_protected,port=port,
            started=started,apply=apply,guard=guard)
    reconciliation=None
    if resuming:
        record=guard_record(original,complete=False);last=record['steps'][-1]if record['steps']else None
        if next_delta is not None:
            c.require(phase=='started' and (last is None or last['phase']=='verified')
                and len(record['resumptions'])<LIMIT and len(record['steps'])<LIMIT)
        if reconcile_delta is not None:
            c.require(phase=='started' and last is not None and last['phase']=='started'
                and len(record['resumptions'])<LIMIT)
            pending=unpack_proposal(last['proposal'],record.get('values',{}))
            c.require(all(pending[field]==reconcile_delta[field] for field in ('digest','cells')))
        from .receipt_stopped_capacity_parent import reference_proof
        c.require(maintenance is not None or not any(reference_proof(p['approval']['approval_reference'])is not None for p in record['resumptions']))
        if last and last['phase']=='started':reconciliation=reconcile_pending(plan,image,last,record.get('values',{}))
        else:
            c.require(record['current_source_digest']==approval['before_source_digest'])
            reconciliation=dict(effect='read_only',after_source_digest=approval['before_source_digest'])
        if reconcile_delta is not None:
            c.require(reconciliation['effect']==reconcile_delta['effect']
                and observe()==unrelated and status(False,True));guard()
        if phase!='started':
            c.require(not last or last['phase']=='verified')
            c.require(verify(plan,*observed_status)==record['readback']==original.get('readback'))
    counts=dict(found=len(plan['cases']),written=0,needs_review=len(plan['cases']),unchanged=0,failure=0)
    if not apply:return counts
    # Generated controls can be complete while the receiver remains fenced.
    # A fresh verified binding is a read-only terminal observation in this lane.
    if keep_stopped and phase=='verified':
        c.require(observe()==unrelated and status(False,True));guard()
        return counts
    if next_delta is not None:
        c.require(time.monotonic()-started<MAX_RUN_SECONDS)
    whole=deepcopy(native.value)
    if resuming:
        record=whole[c.HISTORY][key]['derived_steps'];last=record['steps'][-1]if record['steps']else None
        c.require(len(record['resumptions'])<LIMIT)
        if last and last['phase']=='started':
            last.update(phase='verified',after_source_digest=reconciliation['after_source_digest'])
            record['current_source_digest']=last['after_source_digest']
        record['resumptions'].append(dict(approval=deepcopy(approval),step=len(record['steps']),phase=phase,**reconciliation))
    else:whole[c.HISTORY][key]['derived_steps']=dict(schema=SCHEMA,phase='running',approval=deepcopy(approval),
        before_operation=original,current_source_digest=approval['before_source_digest'],steps=[],readback={},resumptions=[],values={})
    if reconcile_delta is not None:guard_record(whole[c.HISTORY][key],complete=False)
    c.save(native,whole);guard()
    if reconcile_delta is not None:
        c.require(observe()==unrelated and status(False,True));guard()
        print(json.dumps(dict(event='receipt_capacity_delta_reconciled',effect=reconciliation['effect'],
            migration_complete=False,financial_writes=0)),file=sys.stderr,flush=True)
        return counts
    def rpc(action):return port.cutover_columns('capacity_'+action,key,native.transport.binding.file_id,sha256(native.payload).hexdigest())

    @timed('capacity_plan',report_start=True)
    def plan_delta():
        return rpc('plan_derived_step')

    @timed('capacity_recheck',report_start=True)
    def check_protected_state():
        c.require(status(False,True) and observe()==unrelated);guard()

    @timed('capacity_apply',report_start=True)
    def apply_delta(proposal):
        c.require(rpc('apply_derived_step')==dict(record_digest=key,delta_digest=proposal['digest'],financial_write_count=0))

    @timed('capacity_readback',report_start=True)
    def readback_delta(proposal,before):
        after,after_catalog,after_requests=capture()
        c.require(after_catalog==catalog and after_requests==requests and observe()==unrelated and status(False,True));guard()
        return after,verify_delta(plan,before,after,proposal)

    if resuming and phase!='started':
        finish(native,key,native.value[c.HISTORY][key]['readback'],rpc=rpc,status=status,verify=verify,plan=plan,observe=observe,unrelated=unrelated,guard=guard)
        return counts
    def checkpoint():
        # A successful bounded checkpoint is not a completed migration. The
        # normal owner stays fenced. Continuation needs a fresh exact Root/UI
        # binding; a pending/unknown delta can only use positive reconciliation.
        record=guard_record(native.value[c.HISTORY][key],complete=False)
        c.require(not record['steps']or record['steps'][-1]['phase']=='verified')
        print(json.dumps(dict(event='receipt_capacity_checkpoint',verified_steps=len(record['steps']),
            migration_complete=False,financial_writes=0)),file=sys.stderr,flush=True)
        return counts
    for admitted in range(LIMIT):
        if admitted>=MAX_NEW_STEPS or time.monotonic()-started>=MAX_RUN_SECONDS:
            c.require(next_delta is None)
            return checkpoint()
        record=guard_record(native.value[c.HISTORY][key],complete=False)
        c.require(not record['steps'] or record['steps'][-1]['phase']=='verified')
        c.require(status(False,True) and observe()==unrelated);guard()
        proposal=check_proposal(plan_delta(),plan)
        # A scope pinned to the canonical done response permits only the final
        # independent readback. Any different result consumes the binding and
        # stops before a new delta intent or apply.
        if next_delta is not None:
            c.require(all(proposal[field]==expected for field,expected in next_delta.items()))
            c.require(proposal['kind']=='done' or time.monotonic()-started<MAX_RUN_SECONDS)
            # The planner can hold the Script lock for minutes. Recheck protected
            # observations before recording any apply intent or completion.
            check_protected_state()
        if proposal['kind']=='done':break
        if time.monotonic()-started>=MAX_RUN_SECONDS:
            c.require(next_delta is None)
            return checkpoint()
        c.require(len(record['steps'])<LIMIT)
        whole=deepcopy(native.value);next_record=whole[c.HISTORY][key]['derived_steps'];values=next_record.setdefault('values',{})
        next_record['steps'].append(dict(phase='started',before_source_digest=record['current_source_digest'],
            proposal=pack_proposal(proposal,values),after_source_digest='',preimage=capture_preimage(plan,image,proposal,values)))
        c.save(native,whole);guard()
        apply_delta(proposal)
        after,after_digest=readback_delta(proposal,image)
        whole=deepcopy(native.value);record=whole[c.HISTORY][key]['derived_steps'];record['steps'][-1].update(phase='verified',after_source_digest=after_digest)
        record['current_source_digest']=after_digest;c.save(native,whole);guard();image=after
        if next_delta is not None:
            return checkpoint()
    else:c.require(False)
    proof=verify(plan,False,True);c.require(proof['verified']is True)
    whole=deepcopy(native.value);op=whole[c.HISTORY][key];op.update(phase='verified',readback=deepcopy(proof));op['derived_steps']['readback']=deepcopy(proof)
    c.require(proof['postimage_digest']==op['derived_steps']['current_source_digest']);c.save(native,whole);guard()
    if keep_stopped:
        guard_record(native.value[c.HISTORY][key],complete=False)
        c.require(status(False,True) and verify(plan,False,True)==proof and observe()==unrelated);guard()
        print(json.dumps(dict(event='receipt_capacity_controls_verified',generated_controls_complete=True,
            migration_complete=False,receiver_stopped=True,financial_writes=0)),file=sys.stderr,flush=True)
    else:
        finish(native,key,proof,rpc=rpc,status=status,verify=verify,plan=plan,observe=observe,unrelated=unrelated,guard=guard)
    return counts
