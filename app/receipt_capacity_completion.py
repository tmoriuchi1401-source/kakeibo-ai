"""Explicit derived-control completion after an unknown structural migration.

No row insertion, owner values, registration, AI or ledger writes are replayed.
The existing whole-UI backup, stopped receiver and full current input image are
bound before the new metadata intent; completion needs independent readback.
"""
from copy import deepcopy
from hashlib import sha256
import json,re
from . import receipt_review_capacity_cutover as c
from .receipt_review_capacity_restore import source_digest
from .page_receipt_model import digest

SCHEMA='receipt-capacity-derived-completion-v1'
KEY='review_capacity_derived_completion'
FIELDS={'schema','record_digest','operation_digest','before_native_sha256','before_source_digest','failed_run_id','approval_reference'}


def checked(value,config):
    c.require(type(value)is dict and set(value)==FIELDS and value['schema']==SCHEMA
        and config.get('receiver_lifecycle')=='pause_and_resume'
        and value['record_digest']==digest(config)
        and type(value['failed_run_id'])is str and re.fullmatch('[1-9][0-9]{0,19}',value['failed_run_id'])
        and type(value['approval_reference'])is str and 1<=len(value['approval_reference'])<=1000
        and all(type(value[k])is str and re.fullmatch('[a-f0-9]{64}',value[k])for k in
            ('operation_digest','before_native_sha256','before_source_digest')))
    return value


def selection(env,config):
    info=json.loads(env.get('GOOGLE_RECEIPT_OWNER_TOKEN_JSON','null'))
    value=info.get(KEY)if type(info)is dict else None
    if value is None:return None
    c.require(not any(k in info for k in ('review_capacity_no_effect','review_capacity_no_effect_continuation',
        'review_pdf_draft_refresh','review_column_restore','review_column_no_effect')))
    return checked(value,config)


def partial_readback(plan,current,catalog,requests):
    """All inputs/old styles must survive; only absent derived controls may differ.

    A comparison copy projects the known, still-missing controls. It is never
    saved or presented as the actual final image. The full existing readback
    then checks every retained cell, dimension, identity and registration row.
    """
    from .receipt_review_column_migration import entered,literal
    from . import receipt_review_layout as layout
    before=plan['before'];projected=deepcopy(current)
    by_column={case['column']:case for case in plan['cases']}
    registered={r[0]for r in requests[1:]}
    allowed_by_column={col:c.editable(case['entry'],case['entry']['request_id']in registered)for col,case in by_column.items()}
    prior_fields=layout.fields(40)
    rule=lambda n:dict(condition=dict(type='ONE_OF_LIST',values=[dict(userEnteredValue=v)for v in ['指定なし',*[f'商品{i}'for i in range(1,n+1)]]]),strict=True,showCustomUi=True)
    for row,cells in enumerate(before['cells']):
        mapped=c.migration.shifted(row)
        key=prior_fields[row][1]if row<len(prior_fields)else None
        for col,original in enumerate(cells):
            if col not in by_column:continue
            case=by_column[col];entry=case['entry'];actual=current['cells'][mapped][col]
            target=projected['cells'][mapped][col]
            totals=entry['schema']=='receipt-review-b1'or entry.get('kind')in {'legacy_manual','pdf_accounting'}
            if key in {6,'item_count'}or totals and key in {4,5}:
                value=actual.get('userEnteredValue',{})
                initial=literal(layout.to_column(case['expanded'],entry)[mapped])if key=='item_count'else original.get('userEnteredValue',{})
                c.require(value==initial or
                    set(value)=={'formulaValue'}and type(value['formulaValue'])is str and value['formulaValue'].startswith('=')and len(value['formulaValue'])<=48000)
                target['userEnteredValue']=dict(formulaValue='=0')
            allowed=allowed_by_column[col]
            if type(key)is int and key in allowed:
                promoted=entry['schema']=='receipt-review-b1'and 40<len(entry['candidate_rows'])<=100
                if promoted:
                    # No completion may overwrite an intervening owner edit.
                    c.require(entered(actual)==entered(original))
                    expected=c.promoted_decoration(entry,key,entered(original))
                    for field in ('userEnteredFormat','dataValidation'):
                        if field in expected:target[field]=deepcopy(expected[field])
                        else:target.pop(field,None)
                elif row<388 and c.owned_validation(original.get('dataValidation'))==rule(40):
                    product=(key-9)//9 if 9<=key<81 else 8+(key-112)//9 if key>=112 else -1
                    if product>=0 and key-layout.item_offset(product)==6:
                        c.require(actual.get('dataValidation')==original['dataValidation'])
                        target['dataValidation']=c.validation_patch(original.get('dataValidation'),rule(100))
    # Initial geometry shifts the old warning mask; finalization extends only
    # this generated mask. Other protection IDs/permissions remain exact.
    for old in before['sheet_metadata'].get('protectedRanges',[]):
        if old.get('description')!='KakeiboAI 確認: 固定項目・原本・計算結果の誤編集警告':continue
        matches=[g for g in projected['sheet_metadata'].get('protectedRanges',[])if g.get('protectedRangeId')==old['protectedRangeId']]
        c.require(len(matches)==1)
        observed=deepcopy(matches[0]);expected=deepcopy(old)
        expected['range']=c.migration.shifted_range(old['range'])
        expected['unprotectedRanges']=[c.migration.shifted_range(v)for v in old.get('unprotectedRanges',[])]
        from .receipt_review_capacity_restore import source_shape
        guards=lambda v:source_shape(dict(sheet_metadata=dict(protectedRanges=[v])))['sheet_metadata']['protectedRanges']
        c.require(guards(observed)==guards(expected))
        matches[0]['unprotectedRanges']=c.warning_mask(plan)
    proof=c.check_readback(plan,projected,catalog,requests)
    return dict(schema=SCHEMA,inputs_verified=True,cases=proof['cases'],logical_inputs_digest=proof['logical_inputs_digest'],
        catalog_digest=proof['catalog_digest'],requests_digest=proof['requests_digest'],
        partial_source_digest=source_digest(c.source_guard(current)),new_uuids=0,financial_write_count=0)


def preflight(native,config,approval):
    from . import receipt_capacity_no_effect as no_effect
    c.validate_configuration(config);checked(approval,config);key=digest(config)
    operation=native.value.get(c.HISTORY,{}).get(key)
    c.require(native.transport.binding.file_id==config['native_file_id']and native.spreadsheet_id!=config['spreadsheet_id']
        and native.value['manifest']['owner_email']==config['backup']['owner_email']
        and sha256(native.payload).hexdigest()==approval['before_native_sha256']
        and digest(operation)==approval['operation_digest']
        and type(operation)is dict and set(operation)=={'schema','phase','config','native_before_sha256','unrelated_before_sha256','cases'})
    no_effect.failed(native.value,key,operation)
    return deepcopy(operation)


def guard_history(root):
    """A derived completion never hides an in-flight migration or its preimage."""
    for key,operation in root.get(c.HISTORY,{}).items():
        if type(operation)is not dict:continue
        if 'restoration'in operation and ('completion'in operation or 'derived_steps'in operation):
            restored=operation['restoration']
            c.require(type(restored)is dict and restored.get('complete')is True and operation.get('phase')=='complete'
                and restored.get('readback',{}).get('verified')is True and restored.get('approval',{}).get('record_digest')==key
                and restored.get('postimage_digest')==operation.get('readback',{}).get('postimage_digest'))
            operation={k:v for k,v in operation.items()if k!='restoration'}
        if 'derived_steps'in operation:
            from .receipt_capacity_derived_steps import guard_record
            guard_record(operation,complete=True)
            continue
        if 'completion'not in operation:continue
        record=operation['completion'];config=operation.get('config')
        c.require(type(record)is dict and set(record)=={'schema','phase','approval','before_operation','partial_readback','readback'}
            and record['schema']==SCHEMA and record['phase']=='complete'and operation['phase']=='complete')
        approval=checked(record['approval'],config);before=record['before_operation'];partial=record['partial_readback'];proof=record['readback']
        c.require(type(before)is dict and set(before)=={'schema','phase','config','native_before_sha256','unrelated_before_sha256','cases'}
            and before['schema']==c.SCHEMA and before['phase']=='started'and before['config']==config
            and digest(before)==approval['operation_digest']and key==approval['record_digest']
            and all(operation[k]==v for k,v in before.items()if k!='phase')
            and partial.get('schema')==SCHEMA and partial.get('inputs_verified')is True
            and partial.get('partial_source_digest')==approval['before_source_digest']
            and set(partial)=={'schema','inputs_verified','cases','logical_inputs_digest','catalog_digest','requests_digest','partial_source_digest','new_uuids','financial_write_count'}
            and partial['new_uuids']==partial['financial_write_count']==0
            and proof==operation.get('readback')and proof.get('verified')is True
            and all(partial.get(k)==proof.get(k)for k in ('cases','logical_inputs_digest','catalog_digest','requests_digest','new_uuids','financial_write_count')))


def complete(native,config,approval,*,load_backup,capture,observe,guard,port,verify,status,apply):
    """Single new metadata command. Unknown delivery remains stopped, no replay."""
    from .receipt_review_capacity_restore import archive_plan
    from . import receipt_capacity_no_effect as no_effect
    c.require(type(apply)is bool);operation=preflight(native,config,approval);key=digest(config);guard()
    archive=load_backup(config['backup']);plan=archive_plan(archive,config['spreadsheet_id']);c.check_plan(plan,archive,config)
    unrelated=observe();no_effect.observation(native.value,key,operation,unrelated)
    image,catalog,requests=capture();partial=partial_readback(plan,image,catalog,requests)
    c.require(partial['partial_source_digest']==approval['before_source_digest']and status(False,True));guard()
    c.require(observe()==unrelated)
    counts=dict(found=len(plan['cases']),written=0,needs_review=len(plan['cases']),unchanged=0,failure=0)
    if not apply:return counts
    whole=deepcopy(native.value)
    whole[c.HISTORY][key]['completion']=dict(schema=SCHEMA,phase='started',approval=deepcopy(approval),
        before_operation=operation,partial_readback=partial,readback={})
    c.save(native,whole);guard()
    def invoke(action,**expected):
        c.require(port.cutover_columns('capacity_'+action,key,native.transport.binding.file_id,sha256(native.payload).hexdigest())
            ==dict(record_digest=key,financial_write_count=0,**expected))
    invoke('complete_derived',cases=len(plan['cases']))
    c.require(status(False,True)and observe()==unrelated);guard()
    proof=verify(plan,False,True);c.require(proof['verified']is True)
    c.require(all(partial[k]==proof[k]for k in ('cases','logical_inputs_digest','catalog_digest','requests_digest','new_uuids','financial_write_count')))
    whole=deepcopy(native.value);whole[c.HISTORY][key].update(phase='verified',readback=deepcopy(proof))
    whole[c.HISTORY][key]['completion']['readback']=deepcopy(proof);c.save(native,whole);guard()
    invoke('finish',verified=True);c.require(status(False,False)and verify(plan,False,False)==proof);guard()
    c.require(config['receiver_lifecycle']=='pause_and_resume')
    whole=deepcopy(native.value);whole[c.HISTORY][key]['phase']='restart_started';c.save(native,whole);guard()
    invoke('resume',receiver_resumed=True);c.require(status(True,False)and verify(plan,True,False)==proof and observe()==unrelated);guard()
    whole=deepcopy(native.value);whole[c.HISTORY][key]['phase']='complete';whole[c.HISTORY][key]['completion']['phase']='complete'
    guard_history(whole);c.save(native,whole);guard()
    return counts
