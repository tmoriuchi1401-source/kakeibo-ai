"""Close an unchanged failed capacity attempt without replaying its writes.

The failed operation and its first continuation remain immutable. A separate
append-only reconciliation records two full preimage checks and the receiver
readback. Only the existing hosted maintenance owner may execute this lane.
"""
from copy import deepcopy
from hashlib import sha256
import json,re
from . import receipt_review_capacity_cutover as c
from .page_receipt_model import digest

SCHEMA='receipt-capacity-no-effect-v1'
KEY='review_capacity_no_effect'
HISTORY='receipt_capacity_no_effect_history'
APPROVAL={'schema','record_digest','operation_digest','before_native_sha256','failed_run_id','approval_reference'}


def checked(value,config):
    c.require(type(value)is dict and set(value)==APPROVAL and value['schema']==SCHEMA
        and value['record_digest']==digest(config)
        and type(value['failed_run_id'])is str and re.fullmatch('[1-9][0-9]{0,19}',value['failed_run_id'])
        and type(value['approval_reference'])is str and 1<=len(value['approval_reference'])<=1000
        and all(type(value[k])is str and re.fullmatch('[a-f0-9]{64}',value[k])
            for k in ('operation_digest','before_native_sha256')))
    return value


def selection(env,config):
    info=json.loads(env.get('GOOGLE_RECEIPT_OWNER_TOKEN_JSON','null'))
    value=info.get(KEY)if type(info)is dict else None
    if value is None:return None
    from .receipt_review_capacity_recovery import KEY as RECOVERY
    c.require(not any(k in info for k in (RECOVERY,'review_pdf_draft_refresh','review_column_restore','review_column_no_effect')))
    return checked(value,config)


def operation_binding(key,operation):
    from . import receipt_review_capacity_recovery as r
    fields={'schema','phase','config','native_before_sha256','unrelated_before_sha256','cases'}
    c.require(type(operation)is dict and set(operation)in (fields,fields|{'recovery'}) and operation['schema']==c.SCHEMA
        and operation['phase']=='started' and type(operation['cases'])is int and operation['cases']>0)
    config=c.validate_configuration(operation['config']);c.require(key==digest(config))
    if 'recovery'not in operation:return config,None
    recovery=operation['recovery'];base={k:deepcopy(v)for k,v in operation.items()if k!='recovery'}
    c.require(type(recovery)is dict and set(recovery)=={'schema','phase','approval','before_operation','no_effect_readback'}
        and recovery['schema']==r.SCHEMA and recovery['phase']=='started'
        and recovery['before_operation']==base)
    approval=r.checked(recovery['approval'],config)
    c.require(approval['operation_digest']==digest(base)
        and approval['unrelated_sha256']==base['unrelated_before_sha256']
        and recovery['no_effect_readback']==dict(record_digest=key,no_effect_verified=True,
            cases=operation['cases'],financial_write_count=0))
    return config,approval


def failed(root,key,operation):
    """Validate both failed journals and reconstruct the exact pre-pause Root."""
    from . import receipt_capacity_financial_pause as p
    config,approval=operation_binding(key,operation)
    prior=deepcopy(root);prior[c.HISTORY].pop(key)
    matches=[(k,v)for k,v in prior.get(p.KEY,{}).items()
        if v.get('phase')=='paused'and v.get('record',{}).get('capacity_configuration')==config]
    c.require(len(matches)==1);paused_key,paused=matches[0];p.checked(paused['record'])
    c.require(paused_key==digest(paused['record'])and paused['record']['financial_write_enabled']is False
        and (approval is None or (approval['registry_sha256']==paused['record']['observations']['registry_sha256']
            and approval['peer_sha256']==paused['record']['observations']['peer_sha256']))
        and prior['receipt_hosted_v1']['financial_write_enabled']is False)
    if not prior[c.HISTORY]and not paused['column_history_existed']:prior.pop(c.HISTORY)
    # No live history is removed. This comparison copy proves every old fence,
    # input request, source record and unrelated Root field is unchanged.
    if HISTORY in prior:
        prior[HISTORY].pop(key,None)
        if not prior[HISTORY]:prior.pop(HISTORY)
    prior[p.KEY].pop(paused_key)
    if not prior[p.KEY]and not paused['history_existed']:prior.pop(p.KEY)
    prior['receipt_hosted_v1']['financial_write_enabled']=True
    c.require(digest(prior)==paused['before_root_digest'])


def proof(config,cases):
    return dict(verified=True,source_digest=config['source_digest'],cases=cases,new_uuids=0,financial_write_count=0)


def observation(root,key,operation,value):
    from .receipt_capacity_financial_pause import KEY as PAUSES,checked as check_pause
    config,old_approval=operation_binding(key,operation)
    matches=[v for v in root.get(PAUSES,{}).values()
        if v.get('record',{}).get('capacity_configuration')==config]
    c.require(len(matches)==1);paused=check_pause(matches[0]['record'])
    c.require(type(value)is dict and value.get('registry_sha256')==paused['observations']['registry_sha256']
        and digest({k:v for k,v in value.items()if k!='registry_sha256'})==operation['unrelated_before_sha256'])
    if old_approval is not None:
        from .receipt_review_capacity_recovery import observe
        observe(value,old_approval)


def resolved(root,key,operation):
    try:
        if type(root.get(HISTORY,{}))is not dict:return False
        record=root.get(HISTORY,{}).get(key)
        if type(record)is not dict:return False
        config=operation['config'];checked(record['approval'],config)
        if not(set(record)=={'schema','phase','approval','operation_digest','preimage_readback','unrelated_before',
            'unrelated_sha256','receiver_readback'}and record['schema']==SCHEMA and record['phase']=='complete'
            and record['approval']['operation_digest']==record['operation_digest']==digest(operation)
            and record['preimage_readback']==proof(config,operation['cases'])
            and digest(record['unrelated_before'])==record['unrelated_sha256']
            and record['receiver_readback']==dict(registration_enabled=True,backend_enabled=True,stopped=False,capacity=40)):
            return False
        operation_binding(key,operation)
        observation(root,key,operation,record['unrelated_before'])
        return True
    except (KeyError,TypeError,ValueError,c.StateError):return False


def preflight(native,config,approval):
    c.validate_configuration(config);checked(approval,config);key=digest(config)
    operation=native.value.get(c.HISTORY,{}).get(key)
    c.require(native.transport.binding.file_id==config['native_file_id']and native.spreadsheet_id!=config['spreadsheet_id']
        and sha256(native.payload).hexdigest()==approval['before_native_sha256']
        and digest(operation)==approval['operation_digest']and key not in native.value.get(HISTORY,{}))
    failed(native.value,key,operation)
    return deepcopy(operation)


def reconcile(native,config,approval,*,guard,observe,verify_preimage,status,port,apply):
    c.require(type(apply)is bool);operation=preflight(native,config,approval);key=digest(config)
    before=native.payload;fresh=deepcopy(observe())
    observation(native.value,key,operation,fresh)
    expected=proof(config,operation['cases'])
    def inspect(stopped,enabled=False):
        guard();c.require(verify_preimage()==expected and status(enabled,stopped)and observe()==fresh)
        guard()
    for _ in range(2):
        inspect(True);c.require(native.transport.read()==before)
    counts=dict(found=operation['cases'],written=0,needs_review=operation['cases'],unchanged=0,failure=0)
    if not apply:return counts
    whole=deepcopy(native.value)
    whole.setdefault(HISTORY,{})[key]=dict(schema=SCHEMA,phase='started',approval=deepcopy(approval),
        operation_digest=digest(operation),preimage_readback=expected,unrelated_before=fresh,
        unrelated_sha256=digest(fresh),receiver_readback={})
    c.save(native,whole);guard()
    def invoke(action,**result):
        c.require(port.cutover_columns('capacity_no_effect_'+action,key,native.transport.binding.file_id,
            sha256(native.payload).hexdigest())==dict(record_digest=key,financial_write_count=0,**result))
    invoke('finish',no_effect_verified=True);inspect(False)
    whole=deepcopy(native.value);whole[HISTORY][key]['phase']='verified';c.save(native,whole);guard()
    invoke('resume',receiver_resumed=True);inspect(False,True)
    whole=deepcopy(native.value);record=whole[HISTORY][key]
    record.update(phase='complete',receiver_readback=dict(registration_enabled=True,backend_enabled=True,stopped=False,capacity=40))
    c.require(whole[c.HISTORY][key]==operation and resolved(whole,key,operation))
    c.save(native,whole);guard()
    return counts
