"""Restore a previously ON receipt setting after verified capacity maintenance.

This is the existing metadata owner, not a financial grant or writer. The old
limited-canary setting remains unchanged. A resume reconstructs the exact Root
that this operation paused, apart from fully verified capacity/draft journals.
"""
from copy import deepcopy
from hashlib import sha256
import re
from .drive_run_state import StateError
from .page_receipt_model import digest
from . import receipt_review_capacity_cutover as c

SCHEMA='receipt-capacity-financial-pause-v1'
KEY='receipt_capacity_financial_pause_history'


def require(value):
    if not value:raise StateError('receipt_capacity_financial_pause_changed')


def checked(record):
    from .receipt_financial_setting import OBS,checked as legacy_checked,SCHEMA as LEGACY
    fields={'schema','native_file_id','before_native_sha256','financial_write_enabled','registration_probe',
        'intake_config_sha256','observations','approval_reference','capacity_configuration','resume_peer_sha256','paused_record_digest'}
    require(type(record)is dict and set(record)in (fields,fields|{'completed_capacity_digest'})and record['schema']==SCHEMA
        and type(record['observations'])is dict and set(record['observations'])==OBS|{'capacity_ui_sha256','capacity_preimage_sha256'}
        and all(type(record[k])is str and re.fullmatch('[a-f0-9]{64}',record[k])for k in ['resume_peer_sha256'])
        and all(type(record['observations'][k])is str and re.fullmatch('[a-f0-9]{64}',record['observations'][k])
            for k in ('capacity_ui_sha256','capacity_preimage_sha256')))
    old={k:deepcopy(record[k])for k in fields-{'capacity_configuration','resume_peer_sha256','paused_record_digest'}}
    old['schema']=LEGACY;old['observations']={k:record['observations'][k]for k in OBS};legacy_checked(old)
    config=c.validate_configuration(record['capacity_configuration'])
    if 'completed_capacity_digest'in record:require(record['completed_capacity_digest']==digest(config))
    require(config['native_file_id']==record['native_file_id']and config['owner_quiescence_confirmed']is True
        and config['receiver_lifecycle']=='pause_and_resume')
    prior=record['paused_record_digest']
    require((type(prior)is str and re.fullmatch('[a-f0-9]{64}',prior))if record['financial_write_enabled']else prior is None)
    return record


def legacy_record(record):
    from .receipt_financial_setting import OBS,SCHEMA as LEGACY
    old={k:deepcopy(v)for k,v in record.items()if k not in {'capacity_configuration','resume_peer_sha256','paused_record_digest','completed_capacity_digest'}}
    old['schema']=LEGACY;old['observations']={k:record['observations'][k]for k in OBS}
    return old


def restored_preimage(root,paused):
    """Reverse only the positively verified metadata deltas in a comparison copy."""
    if 'completed_capacity_digest'in paused['record']:return restored_current_preimage(root,paused)
    from . import receipt_pdf_draft_refresh as refresh,receipt_pdf_draft_refresh_operator as operator
    value=deepcopy(root);config=paused['record']['capacity_configuration'];key=digest(config)
    history=value.get(c.HISTORY,{})
    operation=history.pop(key,None)
    from .receipt_capacity_no_effect import resolved,HISTORY as NO_EFFECT
    unchanged=resolved(root,key,operation)
    if unchanged:
        value[NO_EFFECT].pop(key)
        if not value[NO_EFFECT]:value.pop(NO_EFFECT)
    require(unchanged or (type(operation)is dict and operation.get('schema')==c.SCHEMA and operation.get('phase')=='complete'
        and operation.get('config')==config and operation.get('readback',{}).get('verified')is True))
    rollback=operation.get('restoration')
    if rollback is not None:
        require(type(rollback)is dict and rollback.get('complete')is True and rollback.get('readback',{}).get('verified')is True
            and rollback.get('approval',{}).get('record_digest')==key)
    expected=paused['record']['observations']['capacity_ui_sha256']if rollback is not None or unchanged else operation['readback']['postimage_digest']
    pending=[];seen=set()
    for rid,record in list(history.items()):
        if record.get('schema')!=refresh.BATCH_SCHEMA or record.get('config')!=config:continue
        require(record.get('phase')=='complete'and record.get('readback',{}).get('verified')is True)
        targets=operator.plans(record['batch'])
        require(record['batch']['config']==config and record['readback']['catalog_digest']==record['batch']['catalog_digest']
            and record['readback']['requests_digest']==record['batch']['requests_digest'])
        for plan in targets:
            uid=plan['entry']['request_id'];require(uid not in seen and value['receipt_hosted_v1']['requests'].get(uid)==plan['request'])
            seen.add(uid);value['receipt_hosted_v1']['requests'][uid]=deepcopy(plan['before_request'])
        pending.append(record);history.pop(rid)
    require(not(rollback is not None or unchanged)or not pending)
    while pending:
        matches=[r for r in pending if r['batch']['before_source_digest']==expected]
        require(len(matches)==1);record=matches[0];pending.remove(record);expected=record['readback']['postimage_digest']
    if not history and not paused['column_history_existed']:value.pop(c.HISTORY,None)
    own=value[KEY];own.pop(digest(paused['record']))
    if not own and not paused['history_existed']:value.pop(KEY)
    value['receipt_hosted_v1']['financial_write_enabled']=True
    from .receipt_stopped_parent_recovery import capacity_restore_comparison
    value=capacity_restore_comparison(value,root,paused)
    require(digest(value)==paused['before_root_digest'])
    return expected


def restored_current_preimage(root,paused):
    """An already100 display window cannot reverse an older migration/posting."""
    from . import receipt_pdf_draft_refresh as refresh,receipt_pdf_draft_refresh_operator as operator
    value=deepcopy(root);config=paused['record']['capacity_configuration'];history=value[c.HISTORY]
    keys=paused['column_history_keys']
    require(type(keys)is list and keys==sorted(set(keys))and set(keys)<=set(history)
        and digest({key:history[key]for key in keys})==paused['before_column_history_digest'])
    expected=paused['record']['observations']['capacity_ui_sha256'];pending=[];seen=set()
    for key in set(history)-set(keys):
        record=history[key]
        require(record.get('schema')==refresh.BATCH_SCHEMA and record.get('phase')=='complete'
            and record.get('config')==config and record.get('readback',{}).get('verified')is True)
        targets=operator.plans(record['batch'])
        require(record['batch']['config']==config and record['batch']['digest']==key
            and record['readback']['catalog_digest']==record['batch']['catalog_digest']
            and record['readback']['requests_digest']==record['batch']['requests_digest'])
        for plan in targets:
            rid=plan['entry']['request_id'];require(rid not in seen and value['receipt_hosted_v1']['requests'].get(rid)==plan['request'])
            seen.add(rid);value['receipt_hosted_v1']['requests'][rid]=deepcopy(plan['before_request'])
        pending.append(record);history.pop(key)
    while pending:
        matches=[record for record in pending if record['batch']['before_source_digest']==expected]
        require(len(matches)==1);record=matches[0];pending.remove(record);expected=record['readback']['postimage_digest']
    own=value[KEY];own.pop(digest(paused['record']))
    if not own and not paused['history_existed']:value.pop(KEY)
    value['receipt_hosted_v1']['financial_write_enabled']=True
    from .receipt_stopped_parent_recovery import capacity_restore_comparison
    value=capacity_restore_comparison(value,root,paused)
    require(digest(value)==paused['before_root_digest'])
    return expected


def preflight(native,record):
    from .receipt_financial_setting import preflight as legacy_preflight
    from .receipt_normal_scope import completed
    checked(record);proposed=legacy_preflight(native,legacy_record(record));config=record['capacity_configuration']
    normal=completed(native.value)
    require(normal is not None and native.value['manifest']['owner_email']==config['backup']['owner_email']
        and config['spreadsheet_id']==normal['config']['after_binding']['spreadsheet_id']
        and native.spreadsheet_id!=config['spreadsheet_id'])
    history=proposed.setdefault(KEY,{})
    require(type(history)is dict)
    if not record['financial_write_enabled']:
        key=digest(record)
        require(key not in history and all(type(v)is dict and v.get('phase')=='complete'for v in history.values()))
        current='completed_capacity_digest'in record
        if current:
            operation=proposed.get(c.HISTORY,{}).get(digest(config))
            require(type(operation)is dict and operation.get('schema')==c.SCHEMA and operation.get('phase')=='complete'
                and operation.get('config')==config and operation.get('readback',{}).get('verified')is True
                and 'restoration'not in operation)
        else:require(digest(config)not in proposed.get(c.HISTORY,{})and record['observations']['capacity_preimage_sha256']==config['source_digest'])
        history[key]=dict(schema=SCHEMA,phase='paused',record=deepcopy(record),before_root_digest=digest(native.value),
            history_existed=KEY in native.value,column_history_existed=c.HISTORY in native.value)
        if current:history[key].update(column_history_keys=sorted(native.value[c.HISTORY]),
            before_column_history_digest=digest(native.value[c.HISTORY]))
    else:
        paused=history.get(record['paused_record_digest'])
        fields={'schema','phase','record','before_root_digest','history_existed','column_history_existed'}
        if 'completed_capacity_digest'in record:fields|={'column_history_keys','before_column_history_digest'}
        require(type(paused)is dict and set(paused)==fields
            and paused['schema']==SCHEMA and paused['phase']=='paused'and checked(paused['record'])['financial_write_enabled']is False
            and type(paused['history_existed'])is type(paused['column_history_existed'])is bool
            and digest(paused['record'])==record['paused_record_digest']and paused['record']['capacity_configuration']==config
            and paused['record']['intake_config_sha256']==record['intake_config_sha256']
            and paused['record']['registration_probe']==record['registration_probe']
            and paused['record']['resume_peer_sha256']==record['resume_peer_sha256'])
        require(paused['record'].get('completed_capacity_digest')==record.get('completed_capacity_digest'))
        for key in record['observations'].keys()-{'ui_sha256','peer_sha256','capacity_ui_sha256','capacity_preimage_sha256'}:
            require(record['observations'][key]==paused['record']['observations'][key])
        original_layout=False if 'completed_capacity_digest'in record else is_original_layout(native.value,config)
        require(restored_preimage(native.value,paused)==record['observations']['capacity_ui_sha256']
            and record['observations']['peer_sha256']==(paused['record']['observations']['peer_sha256']if original_layout else record['resume_peer_sha256']))
        history[record['paused_record_digest']]=dict(paused,phase='complete',restoration=dict(record_digest=digest(record),
            capacity_ui_sha256=record['observations']['capacity_ui_sha256'],financial_write_count=0))
    return proposed


def operate(native,record,*,intake_raw,guard,observe,port,apply):
    require(type(apply)is bool);proposed=preflight(native,record)
    require(sha256((intake_raw or '').encode()).hexdigest()==record['intake_config_sha256'])
    before=native.payload
    def inspect():
        status=port.status();registration=port.registration_status(record['registration_probe']);peers=port.capacity_financial_status()
        original_layout=False if 'completed_capacity_digest'in record else(not record['financial_write_enabled']or is_original_layout(native.value,record['capacity_configuration']))
        require(status.get('enabled')is True and status.get('stopped')is False and status.get('processing_count')==0
            and port.pending()==[]and registration['registration_enabled']is True
            and registration['backend_enabled']is True and registration['stopped']is False
            and peers==dict(schema=SCHEMA,capacity=40 if original_layout else 100,
                peer_properties_sha256=record['observations']['peer_sha256'],target_peer_properties_sha256=record['resume_peer_sha256'],financial_write_count=0))
    for _ in range(2):
        guard();inspect();require(native.transport.read()==before and observe()==record['observations'])
    if apply:
        c.save(native,proposed);guard();inspect()
        require(native.value==proposed and native.transport.read()==native.payload and observe()==record['observations'])
    return dict(found=1,written=0,needs_review=0,financial_write_count=0)


def is_original_layout(root,config):
    from .receipt_capacity_no_effect import resolved
    key=digest(config);operation=root[c.HISTORY][key]
    return operation.get('restoration')is not None or resolved(root,key,operation)
