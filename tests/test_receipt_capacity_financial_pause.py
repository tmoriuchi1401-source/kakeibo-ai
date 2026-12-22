"""Original ON restoration only; no canary guard relaxation or financial IO."""
from copy import deepcopy
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import Mock
import json
import pytest
from app import receipt_capacity_financial_pause as pause,receipt_financial_setting as setting
from app import receipt_review_capacity_cutover as capacity,receipt_source_operation as source
from app.drive_run_state import StateError
from test_receipt_financial_setting import prepared
from test_receipt_capacity_cutover import rig as capacity_rig


def rig(monkeypatch):
    _,config,*_=capacity_rig(monkeypatch)
    runtime,transport,ai,_,db,parent,entry,_,_,_,obs,_=prepared(monkeypatch)
    native=runtime.owner.store;whole=deepcopy(native.value);whole['receipt_hosted_v1']['financial_write_enabled']=True;native.save(whole)
    config=deepcopy(config);config['native_file_id']=transport.binding.file_id
    from app.receipt_normal_scope import completed as normal_completed
    config['spreadsheet_id']=normal_completed(native.value)['config']['after_binding']['spreadsheet_id']
    config['backup']['owner_email']=whole['manifest']['owner_email']
    observation=dict(obs,capacity_ui_sha256='c'*64,capacity_preimage_sha256=config['source_digest'])
    record=dict(schema=pause.SCHEMA,native_file_id=transport.binding.file_id,before_native_sha256=sha256(native.payload).hexdigest(),
        financial_write_enabled=False,registration_probe=entry['request_id'],intake_config_sha256=sha256(b'').hexdigest(),
        observations=observation,approval_reference='Synthetic existing ON capacity maintenance',capacity_configuration=config,
        resume_peer_sha256='b'*64,paused_record_digest=None)
    flags=dict(capacity=40,peer='a'*64)
    port=SimpleNamespace(status=lambda:dict(enabled=True,stopped=False,processing_count=0),pending=lambda:[],
        registration_status=lambda _:dict(registration_enabled=True,backend_enabled=True,stopped=False),
        capacity_financial_status=lambda:dict(schema=pause.SCHEMA,capacity=flags['capacity'],peer_properties_sha256=flags['peer'],
            target_peer_properties_sha256='b'*64,financial_write_count=0))
    arguments=dict(intake_raw=None,guard=Mock(),observe=lambda:deepcopy(observation),port=port,apply=True)
    return native,record,arguments,flags,db,parent,ai


def completed(monkeypatch):
    native,record,args,flags,db,parent,ai=rig(monkeypatch);before=deepcopy(native.value)
    setting.operate(native,record,**args)
    whole=deepcopy(native.value);whole.setdefault(capacity.HISTORY,{})[pause.digest(record['capacity_configuration'])]=dict(
        schema=capacity.SCHEMA,phase='complete',config=deepcopy(record['capacity_configuration']),readback=dict(verified=True,postimage_digest='d'*64))
    native.save(whole)
    restore=deepcopy(record);restore.update(before_native_sha256=sha256(native.payload).hexdigest(),financial_write_enabled=True,
        paused_record_digest=pause.digest(record))
    restore['observations'].update(ui_sha256='e'*64,peer_sha256='b'*64,capacity_ui_sha256='d'*64,capacity_preimage_sha256='f'*64)
    flags.update(capacity=100,peer='b'*64);args['observe']=lambda:deepcopy(restore['observations'])
    return native,record,restore,args,flags,db,parent,ai,before


@pytest.mark.parametrize('apply',[False,True])
def test_pause_only_existing_on_with_durable_predecessor_and_no_money(monkeypatch,apply):
    native,record,args,flags,db,parent,ai=rig(monkeypatch);before=deepcopy(native.value)
    assert source.configuration(dict(GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(dict(review_normal_financial_setting=record))))['financial_setting']==record
    result=setting.operate(native,record,**dict(args,apply=apply))
    expected=deepcopy(before)
    if apply:
        expected['receipt_hosted_v1']['financial_write_enabled']=False
        expected[pause.KEY]=deepcopy(native.value[pause.KEY])
        journal=expected[pause.KEY][pause.digest(record)]
        assert journal['before_root_digest']==pause.digest(before)and journal['record']==record and journal['phase']=='paused'
    assert native.value==expected and result['financial_write_count']==0 and db.calls==ai.analyze_receipt.call_count==0


@pytest.mark.parametrize('apply',[False,True])
def test_restores_prior_on_only_after_verified_capacity_and_exact_root_reconstruction(monkeypatch,apply):
    native,record,restore,args,flags,db,parent,ai,before=completed(monkeypatch);paused=deepcopy(native.value)
    assert pause.restored_preimage(native.value,native.value[pause.KEY][pause.digest(record)])=='d'*64
    assert setting.operate(native,restore,**dict(args,apply=apply))['financial_write_count']==0
    expected=deepcopy(paused)
    if apply:
        expected['receipt_hosted_v1']['financial_write_enabled']=True
        expected[pause.KEY][pause.digest(record)]=deepcopy(native.value[pause.KEY][pause.digest(record)])
        with pytest.raises(StateError):setting.operate(native,restore,**args)
    assert native.value==expected and not db.calls and ai.analyze_receipt.call_count==0


@pytest.mark.parametrize('fault',['financial','registry','binding','peer','ui','unfinished','unverified','wrong_config','extra_root','extra_history','missing_pause','intake'])
def test_drift_or_missing_positive_completion_never_enables_finance(monkeypatch,fault):
    native,record,restore,args,flags,db,parent,ai,before=completed(monkeypatch)
    key=pause.digest(record['capacity_configuration']);whole=deepcopy(native.value)
    if fault in {'financial','registry','binding','peer'}:
        field={'financial':'financial_sha256','registry':'registry_sha256','binding':'binding_sha256','peer':'peer_sha256'}[fault]
        restore['observations'][field]='9'*64
    elif fault=='ui':restore['observations']['capacity_ui_sha256']='9'*64
    elif fault=='unfinished':whole[capacity.HISTORY][key]['phase']='started'
    elif fault=='unverified':whole[capacity.HISTORY][key]['readback']['verified']=False
    elif fault=='wrong_config':whole[capacity.HISTORY][key]['config']['approval_reference']='Unrelated synthetic maintenance'
    elif fault=='extra_root':whole['unrelated_new_state']='Must not be overwritten or ignored'
    elif fault=='extra_history':whole.setdefault(capacity.HISTORY,{})['new-unrelated-record']=dict(phase='complete')
    elif fault=='missing_pause':whole[pause.KEY]={}
    else:args['intake_raw']='Changed intake scope'
    if whole!=native.value:native.save(whole);restore['before_native_sha256']=sha256(native.payload).hexdigest()
    unchanged=deepcopy(native.value);save=Mock(wraps=native.save);native.save=save
    with pytest.raises(StateError):setting.operate(native,restore,**args)
    assert native.value==unchanged and native.value['receipt_hosted_v1']['financial_write_enabled']is False and not save.call_count
    assert not db.calls and ai.analyze_receipt.call_count==0


def test_original_off_cannot_obtain_a_resume_grant(monkeypatch):
    native,record,args,*_=rig(monkeypatch)
    whole=deepcopy(native.value);whole['receipt_hosted_v1']['financial_write_enabled']=False;native.save(whole)
    record['before_native_sha256']=sha256(native.payload).hexdigest();before=deepcopy(native.value)
    with pytest.raises(StateError):setting.operate(native,record,**args)
    assert native.value==before and pause.KEY not in native.value


def test_root_capacity_limit_preserves_original_on_before_any_pause_effect(monkeypatch):
    native,record,args,*_=rig(monkeypatch);before=deepcopy(native.value)
    monkeypatch.setattr('app.receipt_storage.MAX_TEXT_UNITS',1)
    with pytest.raises(StateError):setting.operate(native,record,**args)
    assert native.value==before and native.value['receipt_hosted_v1']['financial_write_enabled']is True


@pytest.mark.parametrize('verified',[False,True])
def test_only_verified_exact_original_grid_rollback_can_restore_original_on(monkeypatch,verified):
    native,record,resume,args,flags,*_=completed(monkeypatch)
    key=pause.digest(record['capacity_configuration']);whole=deepcopy(native.value)
    whole[capacity.HISTORY][key]['restoration']=dict(complete=True,approval=dict(record_digest=key),readback=dict(verified=verified))
    native.save(whole);resume['before_native_sha256']=sha256(native.payload).hexdigest()
    resume['observations'].update(ui_sha256=record['observations']['ui_sha256'],peer_sha256=record['observations']['peer_sha256'],
        capacity_ui_sha256=record['observations']['capacity_ui_sha256'],capacity_preimage_sha256=record['observations']['capacity_preimage_sha256'])
    flags.update(capacity=40,peer='a'*64)
    if not verified:
        with pytest.raises(StateError):setting.operate(native,resume,**args)
        assert native.value['receipt_hosted_v1']['financial_write_enabled']is False
    else:assert setting.operate(native,resume,**args)['financial_write_count']==0


@pytest.mark.parametrize('tamper',[False,True])
@pytest.mark.parametrize('already100',[False,True])
def test_resume_reconstructs_same_uuid_refresh_predecessor_without_ignoring_other_request_changes(monkeypatch,tamper,already100):
    from app import receipt_pdf_draft_refresh as refresh
    from test_receipt_pdf_draft_refresh import rig as pdf_rig
    native,record,args,flags,*_=rig(monkeypatch)
    service,entry,request,observation,_=pdf_rig(monkeypatch)
    plan=refresh.prepare(service,entry,request,observation,capacity=100)
    whole=deepcopy(native.value);whole['receipt_hosted_v1']['requests'][entry['request_id']]=request;native.save(whole)
    if already100:
        whole=deepcopy(native.value);key=pause.digest(record['capacity_configuration'])
        whole.setdefault(capacity.HISTORY,{})[key]=dict(schema=capacity.SCHEMA,phase='complete',config=deepcopy(record['capacity_configuration']),
            readback=dict(verified=True,postimage_digest='d'*64))
        native.save(whole);record['completed_capacity_digest']=key
        record['observations'].update(peer_sha256='b'*64,capacity_ui_sha256='d'*64,capacity_preimage_sha256='f'*64)
        flags.update(capacity=100,peer='b'*64);args['observe']=lambda:deepcopy(record['observations'])
    record['before_native_sha256']=sha256(native.payload).hexdigest()
    setting.operate(native,record,**args)
    config=record['capacity_configuration'];key=pause.digest(config)
    selected=dict(record_digest=key,approval_reference='Synthetic same-UUID refresh',owner_quiescence_confirmed=True,receiver_lifecycle='pause_and_resume')
    batch=refresh.bundle([plan],config,selected,catalog_rows=[['header'],refresh.case_row(entry)],request_rows=[['header']],source_digest='d'*64)
    whole=deepcopy(native.value)
    if not already100:whole.setdefault(capacity.HISTORY,{})[key]=dict(schema=capacity.SCHEMA,phase='complete',config=deepcopy(config),
        readback=dict(verified=True,postimage_digest='d'*64))
    whole[capacity.HISTORY][batch['digest']]=dict(schema=refresh.BATCH_SCHEMA,phase='complete',config=deepcopy(config),batch=batch,
        readback=dict(verified=True,catalog_digest=batch['catalog_digest'],requests_digest=batch['requests_digest'],postimage_digest='e'*64))
    whole['receipt_hosted_v1']['requests'][entry['request_id']]=deepcopy(plan['request'])
    if tamper:whole['unrelated_changed_request_evidence']='Retain; never ignore'
    native.save(whole);resume=deepcopy(record)
    resume.update(before_native_sha256=sha256(native.payload).hexdigest(),financial_write_enabled=True,paused_record_digest=pause.digest(record))
    resume['observations'].update(ui_sha256='e'*64,peer_sha256='b'*64,capacity_ui_sha256='e'*64,capacity_preimage_sha256='f'*64)
    flags.update(capacity=100,peer='b'*64);args['observe']=lambda:deepcopy(resume['observations'])
    if tamper:
        with pytest.raises(StateError):setting.operate(native,resume,**args)
        assert native.value['receipt_hosted_v1']['financial_write_enabled']is False
    else:
        assert setting.operate(native,resume,**args)['financial_write_count']==0
        assert native.value['receipt_hosted_v1']['requests'][entry['request_id']]==plan['request']


def current100(monkeypatch):
    native,old,resume,args,flags,db,parent,ai,_=completed(monkeypatch)
    setting.operate(native,resume,**args)
    record=deepcopy(old);record.update(before_native_sha256=sha256(native.payload).hexdigest(),
        completed_capacity_digest=pause.digest(old['capacity_configuration']))
    record['observations'].update(peer_sha256='b'*64,capacity_ui_sha256='d'*64,capacity_preimage_sha256='f'*64)
    args['observe']=lambda:deepcopy(record['observations'])
    return native,record,args,flags,db,parent,ai


def test_current100_noop_window_restores_exact_prior_on_and_preserves_completed_migration(monkeypatch):
    native,record,args,flags,db,parent,ai=current100(monkeypatch)
    before=deepcopy(native.value);history=deepcopy(before[capacity.HISTORY]);parent_before=deepcopy(parent.value)
    assert setting.operate(native,record,**args)['financial_write_count']==0
    paused=deepcopy(native.value);key=pause.digest(record)
    assert paused[pause.KEY][key]['column_history_keys']==sorted(history)
    assert pause.restored_preimage(paused,paused[pause.KEY][key])=='d'*64
    resume=deepcopy(record);resume.update(before_native_sha256=sha256(native.payload).hexdigest(),financial_write_enabled=True,paused_record_digest=key)
    args['observe']=lambda:deepcopy(resume['observations'])
    assert setting.operate(native,resume,**args)['financial_write_count']==0
    expected=deepcopy(before);expected[pause.KEY][key]=deepcopy(native.value[pause.KEY][key])
    assert native.value==expected and native.value[capacity.HISTORY]==history and parent.value==parent_before
    assert not db.calls and ai.analyze_receipt.call_count==0


@pytest.mark.parametrize('fault',['missing','unfinished','unverified','rollback','wrong_config','physical40','not_prior_ON'])
def test_current100_pause_requires_completed_migration_and_current100_receiver(monkeypatch,fault):
    native,record,args,flags,db,parent,ai=current100(monkeypatch)
    whole=deepcopy(native.value);key=record['completed_capacity_digest']
    if fault=='missing':whole[capacity.HISTORY].pop(key)
    elif fault=='unfinished':whole[capacity.HISTORY][key]['phase']='started'
    elif fault=='unverified':whole[capacity.HISTORY][key]['readback']['verified']=False
    elif fault=='rollback':whole[capacity.HISTORY][key]['restoration']={}
    elif fault=='wrong_config':record['completed_capacity_digest']='0'*64
    elif fault=='physical40':flags['capacity']=40
    else:whole['receipt_hosted_v1']['financial_write_enabled']=False
    if whole!=native.value:native.save(whole);record['before_native_sha256']=sha256(native.payload).hexdigest()
    before=deepcopy(native.value);save=Mock(wraps=native.save);native.save=save
    with pytest.raises(StateError):setting.operate(native,record,**args)
    assert native.value==before and not save.call_count and not db.calls and ai.analyze_receipt.call_count==0


@pytest.mark.parametrize('fault',['old_history','extra_history','extra_root','wrong_ui','downgrade'])
def test_current100_resume_never_ignores_old_history_or_unrelated_changes(monkeypatch,fault):
    native,record,args,flags,db,parent,ai=current100(monkeypatch)
    setting.operate(native,record,**args);whole=deepcopy(native.value)
    if fault=='old_history':whole[capacity.HISTORY][record['completed_capacity_digest']]['readback']['postimage_digest']='9'*64
    elif fault=='extra_history':whole[capacity.HISTORY]['extra-new-record']={'phase':'complete'}
    elif fault=='extra_root':whole['unexpected_prior_input_change']='preserve'
    if whole!=native.value:native.save(whole)
    resume=deepcopy(record);resume.update(before_native_sha256=sha256(native.payload).hexdigest(),financial_write_enabled=True,paused_record_digest=pause.digest(record))
    if fault=='wrong_ui':resume['observations']['capacity_ui_sha256']='9'*64
    if fault=='downgrade':resume.pop('completed_capacity_digest')
    args['observe']=lambda:deepcopy(resume['observations']);before=deepcopy(native.value);save=Mock(wraps=native.save);native.save=save
    with pytest.raises(StateError):setting.operate(native,resume,**args)
    assert native.value==before and native.value['receipt_hosted_v1']['financial_write_enabled']is False
    assert not save.call_count and not db.calls and ai.analyze_receipt.call_count==0


def test_script_peer_projection_is_get_only_and_exact_for_the_one_layout_property():
    from test_receipt_column_layout import ColumnScriptReview
    from app.receipt_review_layout import manifest
    port=ColumnScriptReview(40);before=deepcopy(port.state)
    result=port.call(dict(action='capacity_financial_status'))
    assert result['capacity']==40 and port.last_reply['writes']==port.last_reply['driveGets']==port.last_reply['restGets']==0
    assert all(port.state[k]==v for k,v in before.items())
    warmed=deepcopy(port.state)
    assert port.call(dict(action='capacity_financial_status'))==result and port.state==warmed
    target=manifest();port.state['properties']['RECEIPT_REVIEW_LAYOUT_JSON']=json.dumps({k:target[k]for k in ('schema','digest')},separators=(',',':'))
    after=port.call(dict(action='capacity_financial_status'))
    assert after['capacity']==100 and after['peer_properties_sha256']==after['target_peer_properties_sha256']==result['target_peer_properties_sha256']


@pytest.mark.parametrize('fault',[None,'kind','inbox','active','legacy'])
def test_capacity_setting_preserves_checked_normal_owner_passive_answers_only(monkeypatch,fault):
    from app.receipt_intake_application import KEY as KIND,SCHEMA as KIND_SCHEMA
    from app.receipt_inbox_confirmation import KEY as INBOX
    from test_receipt_inbox_confirmation import config as inbox_config
    _,record,*_=rig(monkeypatch)
    if fault=='legacy':record=pause.legacy_record(record)
    info=dict(type='authorized_user',refresh_token='SYNTHETIC_NO_CREDENTIAL',review_shared_sources={'retained':'synthetic-pointer'},
        review_normal_financial_setting=record)
    info[KIND]=dict(schema=KIND_SCHEMA,approval_reference='Synthetic retained owner kind configuration')
    info[INBOX]=inbox_config()
    if fault=='kind':info[KIND]['schema']='unrecognized'
    elif fault=='inbox':info[INBOX]['sources']={}
    elif fault=='active':info['review_column_cutover']=record['capacity_configuration']
    before=deepcopy(info);env=dict(GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(info))
    if fault is None:assert source.configuration(env)==dict(mode='restore',financial_setting=record)
    else:
        with pytest.raises(StateError):source.configuration(env)
    assert info==before and json.loads(env['GOOGLE_RECEIPT_OWNER_TOKEN_JSON'])==before
