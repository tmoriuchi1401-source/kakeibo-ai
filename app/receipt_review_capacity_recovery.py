"""Explicit continuation only after a positively verified unchanged preimage.

Never retries an unknown command or discards its started record. The original
operation is retained inside the new intent; any uncertain continuation stays
fenced. This lane has the existing hosted review-only owner and ScriptLock.
"""
from copy import deepcopy
from hashlib import sha256
from types import SimpleNamespace
import json,re
from .page_receipt_model import digest
from .drive_run_state import StateError

SCHEMA='receipt-capacity-no-effect-continuation-v1'
KEY='review_capacity_no_effect_continuation'
FIELDS={'schema','record_digest','operation_digest','before_native_sha256','before_root_digest',
        'failed_run_id','approval_reference','registry_sha256','peer_sha256','unrelated_sha256'}

def require(value):
    if not value:raise StateError('receipt_capacity_recovery_changed')

def checked(value,config):
    require(type(value)is dict and set(value)==FIELDS and value['schema']==SCHEMA
        and value['record_digest']==digest(config)
        and type(value['failed_run_id'])is str and re.fullmatch('[1-9][0-9]{0,19}',value['failed_run_id'])
        and type(value['approval_reference'])is str and 1<=len(value['approval_reference'])<=1000
        and all(type(value[k])is str and re.fullmatch('[a-f0-9]{64}',value[k])for k in
            FIELDS-{'schema','failed_run_id','approval_reference'}))
    return value

def selection(env,config):
    info=json.loads(env.get('GOOGLE_RECEIPT_OWNER_TOKEN_JSON','null'))
    value=info.get(KEY)if type(info)is dict else None
    if value is None:return None
    from .receipt_intake_application import KEY as KIND,checked_config
    from .receipt_inbox_confirmation import KEY as INBOX,checked as checked_inbox
    allowed={KEY,'review_column_cutover','review_shared_sources',KIND,INBOX}
    require(not any(k.startswith('review_')and k not in allowed for k in info))
    if KIND in info:checked_config(info[KIND])
    if INBOX in info:checked_inbox(info[INBOX])
    return checked(value,config)

def original(native,config,approval):
    from . import receipt_review_capacity_cutover as c,receipt_capacity_financial_pause as pause
    from .receipt_hosted import ReceiptOwner
    c.validate_configuration(config);checked(approval,config);key=digest(config)
    require(config['receiver_lifecycle']=='pause_and_resume'
        and native.transport.binding.file_id==config['native_file_id']
        and native.spreadsheet_id!=config['spreadsheet_id']
        and native.value['manifest']['owner_email']==config['backup']['owner_email']
        and sha256(native.payload).hexdigest()==approval['before_native_sha256']
        and digest(native.value)==approval['before_root_digest'])
    operation=native.value.get(c.HISTORY,{}).get(key)
    require(type(operation)is dict and set(operation)=={'schema','phase','config','native_before_sha256','unrelated_before_sha256','cases'}
        and operation['schema']==c.SCHEMA and operation['phase']=='started'and operation['config']==config
        and digest(operation)==approval['operation_digest']
        and operation['unrelated_before_sha256']==approval['unrelated_sha256'])
    prior=deepcopy(native.value);prior[c.HISTORY].pop(key)
    # Reconstruct the independently pinned pre-pause ON Root, including every
    # old request, receipt, UNKNOWN and permanent fence. No live data is rewound.
    matches=[(k,v)for k,v in prior.get(pause.KEY,{}).items()
        if v.get('phase')=='paused'and v.get('record',{}).get('capacity_configuration')==config]
    require(len(matches)==1)
    paused_key,paused=matches[0];pause.checked(paused['record'])
    require(paused_key==digest(paused['record'])and paused['record']['financial_write_enabled']is False
        and approval['registry_sha256']==paused['record']['observations']['registry_sha256']
        and approval['peer_sha256']==paused['record']['observations']['peer_sha256']
        and prior['receipt_hosted_v1']['financial_write_enabled']is False)
    if not prior[c.HISTORY]and not paused['column_history_existed']:prior.pop(c.HISTORY)
    ReceiptOwner(SimpleNamespace(value=prior)).read()  # Pure validation; no authority/store/writer.
    original_on=deepcopy(prior);original_on[pause.KEY].pop(paused_key)
    if not original_on[pause.KEY]and not paused['history_existed']:original_on.pop(pause.KEY)
    original_on['receipt_hosted_v1']['financial_write_enabled']=True
    require(digest(original_on)==paused['before_root_digest'])
    return deepcopy(operation)

def observe(value,approval):
    require(type(value)is dict and value.get('registry_sha256')==approval['registry_sha256'])
    other={k:v for k,v in value.items()if k!='registry_sha256'}
    require(digest(other)==approval['unrelated_sha256'])

def guard_history(root):
    from .receipt_review_capacity_cutover import HISTORY,SCHEMA as CAPACITY,validate_configuration
    history=root.get(HISTORY,{})
    require(type(history)is dict)
    for key,operation in history.items():
        if not isinstance(operation,dict)or 'recovery'not in operation:continue
        from .receipt_capacity_no_effect import resolved
        if resolved(root,key,operation):continue
        value=operation['recovery'];config=operation.get('config')
        require(operation.get('schema')==CAPACITY and type(value)is dict
            and set(value)=={'schema','phase','approval','before_operation','no_effect_readback'}
            and value['schema']==SCHEMA and value['phase']=='complete'and operation['phase']=='complete')
        validate_configuration(config)
        approval=checked(value['approval'],config);before=value['before_operation']
        require(type(before)is dict and set(before)=={'schema','phase','config','native_before_sha256','unrelated_before_sha256','cases'}
            and before.get('schema')==CAPACITY and before.get('phase')=='started'and 'recovery'not in before
            and before.get('config')==config and digest(before)==approval['operation_digest']
            and all(operation.get(k)==before[k]for k in before if k!='phase')
            and key==approval['record_digest']and isinstance(operation.get('readback'),dict)and operation['readback'].get('verified')is True
            and value['no_effect_readback']==dict(record_digest=key,no_effect_verified=True,
                cases=before['cases'],financial_write_count=0))
