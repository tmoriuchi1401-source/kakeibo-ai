"""Operator-only no-effect closure, without retrying a failed UI cutover.

The original started record/archive stays byte-exact. A separate append-only
proof permits receiver recovery, never another send of that record. Uses the
existing shared Actions lock, native CAS, owner transport and ScriptLock.
"""
from copy import deepcopy
from hashlib import sha256
import json
import re

from . import receipt_review_column_cutover as c
from .receipt_reimport_production import encoded

HISTORY='receipt_review_column_no_effect_history'
SCHEMA='receipt-column-no-effect-v1'
FINANCIAL_OBSERVATIONS=frozenset({'financial_sha256','financial_metadata_sha256'})


def same_target_observations(before,after):
    # The exact native pre-intent hash proves this UI operation created no
    # receipt writer/claim/financial intent. A completed unrelated periodic run
    # may advance accounting before this NEW common-lock window. Freeze and
    # compare its entire current seven-table snapshot throughout that window;
    # never inherit the failed run's old global financial observation as a lock.
    return (type(before) is dict and type(after) is dict and set(before)==set(after)
        and FINANCIAL_OBSERVATIONS<=before.keys()
        and all(type(x[k]) is str and bool(re.fullmatch('[a-f0-9]{64}',x[k])) for x in (before,after) for k in FINANCIAL_OBSERVATIONS)
        and {k:v for k,v in before.items() if k not in FINANCIAL_OBSERVATIONS}=={k:v for k,v in after.items() if k not in FINANCIAL_OBSERVATIONS})


def configuration(env,config):
    info=json.loads(env.get('GOOGLE_RECEIPT_OWNER_TOKEN_JSON','null'))
    value=info.get('review_column_no_effect') if type(info) is dict else None
    if value is None:return None
    c.require(type(value) is dict and set(value)=={'schema','record_digest','operation_digest','failed_run_id','approval_reference'}
        and value['schema']==SCHEMA and value['record_digest']==c.digest(config)
        and type(value['operation_digest']) is str and re.fullmatch('[a-f0-9]{64}',value['operation_digest'])
        and type(value['failed_run_id']) is str and re.fullmatch('[1-9][0-9]{0,19}',value['failed_run_id'])
        and type(value['approval_reference']) is str and 1<=len(value['approval_reference'])<=1000
        and 'review_column_restore' not in info)
    return value


def resolved(value,key,operation):
    """Recognize only a completed proof for this immutable failed operation."""
    record=value.get(HISTORY,{}).get(key) if type(value.get(HISTORY,{})) is dict else None
    if type(operation) is not dict or type(record) is not dict:return False
    try:
        approval=record['approval'];config=operation['config']
        return (operation['phase']=='started' and record['phase']=='complete'
            and set(record)=={'phase','approval','operation_digest','legacy_readback','unrelated_sha256','unrelated_before','historical_unrelated_sha256','receiver_readback'}
            and set(approval)=={'schema','record_digest','operation_digest','failed_run_id','approval_reference'}
            and approval['schema']==SCHEMA and approval['record_digest']==key==c.digest(config)
            and approval['operation_digest']==record['operation_digest']==c.digest(operation)
            and type(approval['approval_reference']) is str and bool(approval['approval_reference'])
            and type(approval['failed_run_id']) is str and bool(re.fullmatch('[1-9][0-9]{0,19}',approval['failed_run_id']))
            and record['legacy_readback']==dict(verified=True,source_digest=config['source_digest'],
                cases=c.unpack_archive(operation['archive_packed'])['record']['case_count'],new_uuids=0,financial_write_count=0)
            and record['historical_unrelated_sha256']==c.digest(operation['unrelated_before'])
            and same_target_observations(operation['unrelated_before'],record['unrelated_before'])
            and record['unrelated_sha256']==c.digest(record['unrelated_before'])
            and record['receiver_readback']==dict(registration_enabled=True,backend_enabled=True,stopped=False))
    except (KeyError,TypeError,ValueError,c.StateError):return False


def preflight(native,config,approval):
    c.validate_configuration(config);key=c.digest(config);operation=native.value.get(c.HISTORY,{}).get(key)
    c.require(native.transport.binding.file_id==config['native_file_id'] and native.spreadsheet_id!=config['spreadsheet_id']
        and type(operation) is dict and operation.get('phase')=='started' and operation['config']==config
        and c.digest(operation)==approval['operation_digest'] and approval['record_digest']==key
        and key not in native.value.get(HISTORY,{}))
    # Reconstruct the exact native payload that ordinary preflight validated
    # BEFORE the failed cutover. Any request/financial/UNKNOWN drift blocks.
    prior=deepcopy(native.value);prior[c.HISTORY].pop(key)
    if not prior[c.HISTORY]:prior.pop(c.HISTORY)
    c.require(sha256(encoded(prior)).hexdigest()==operation['native_before_sha256'])
    archive=c.unpack_archive(operation['archive_packed']);c.check_archive(archive,config)
    c.require(native.value['receipt_hosted_v1']['financial_write_enabled'] is False)
    return archive


def reconcile(native,config,approval,*,guard,observe,verify_legacy,status,port,apply):
    c.mark('catalog')
    archive=preflight(native,config,approval);key=c.digest(config);operation=deepcopy(native.value[c.HISTORY][key])
    guard();fresh=deepcopy(observe());c.require(same_target_observations(operation['unrelated_before'],fresh))
    def check(stopped,enabled=False):
        proof=verify_legacy(archive)
        c.require(proof==dict(verified=True,source_digest=config['source_digest'],cases=len(archive['cases']),new_uuids=0,financial_write_count=0))
        c.require(status(enabled,stopped) and observe()==fresh);guard()
        return proof
    guard();proof=check(True);check(True)
    if not apply:return dict(found=len(archive['cases']),written=0,needs_review=len(archive['cases']),unchanged=0,failure=0)
    whole=deepcopy(native.value)
    whole.setdefault(HISTORY,{})[key]=dict(phase='started',approval=deepcopy(approval),operation_digest=c.digest(operation),
        legacy_readback=proof,unrelated_before=fresh,unrelated_sha256=c.digest(fresh),historical_unrelated_sha256=c.digest(operation['unrelated_before']),receiver_readback={})
    c.require(len(encoded(whole))<=1000000);c.mark('state_install');native.save(whole);guard()
    def invoke(action,expected):
        c.mark('owner')
        c.require(port.cutover_columns(action,key,native.transport.binding.file_id,sha256(native.payload).hexdigest())==
            dict(record_digest=key,financial_write_count=0,**expected))
    invoke('no_effect_finish',dict(no_effect_verified=True));c.mark('readback');check(False)
    whole=deepcopy(native.value);whole[HISTORY][key]['phase']='verified';native.save(whole);guard()
    invoke('no_effect_resume',dict(receiver_resumed=True));c.mark('readback');check(False,True)
    whole=deepcopy(native.value);record=whole[HISTORY][key]
    record.update(phase='complete',receiver_readback=dict(registration_enabled=True,backend_enabled=True,stopped=False))
    c.require(whole[c.HISTORY][key]==operation and resolved(whole,key,operation));native.save(whole);guard()
    return dict(found=len(archive['cases']),written=0,needs_review=len(archive['cases']),unchanged=0,failure=0)
