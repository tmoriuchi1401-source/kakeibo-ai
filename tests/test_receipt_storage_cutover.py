"""One-shot format migration through existing real store/Script, fake Google only."""
from copy import deepcopy
from hashlib import sha256
import json

import pytest

from app import receipt_storage as storage,receipt_normal_cutover as c,receipt_normal_scope as scope
from app.drive_run_state import StateError
from app.receipt_hosted import ReceiptOwner
from app.receipt_reimport_production import ReimportStore,encoded
from test_receipt_normal_cutover import rig as cutover_rig


def rig(monkeypatch):
    native,config,settings,args,calls,fault,runtime,ai,port,db,parent,entry=cutover_rig(monkeypatch)
    proposal=c.approval_configuration(native,config['before_binding'],settings.receipt_drive_folder_id,config['evidence'],
        config['approval_reference'],owner_quiescence_confirmed=True,storage_approval_reference='Synthetic format approval; never production')
    config.update(proposal)
    return native,config,settings,args,calls,fault,runtime,ai,port,db,parent,entry


@pytest.mark.parametrize('apply',[False,True])
def test_existing_pause_migration_cutover_retains_all_data_without_finance_or_original_operation(monkeypatch,apply):
    native,config,settings,args,calls,_,_,ai,port,db,parent,_=rig(monkeypatch)
    before=deepcopy((native.value,port.state['cases'],port.state['requests'],db.rows,parent.value));raw=native.payload;writes=native.transport.writes
    args['apply']=apply
    assert c.cutover(native,config,settings,**args)['written']==0
    if not apply:
        assert native.payload==raw and native.transport.writes==writes and calls==[]
    else:
        assert calls==['pause','apply','resume'] and native.storage_enabled
        assert json.loads(native.transport.read())['schema']==storage.PHYSICAL_SCHEMA
        assert c.peers(native.value,storage_migration=config[scope.STORAGE])==c.peers(before[0])
        fresh=ReimportStore(native.transport,native.expected_digest,native.spreadsheet_id)
        assert encoded(fresh.value)==encoded(native.value)
        assert scope.completed(fresh.value)['readback']['storage_format']==storage.SCHEMA
        ReceiptOwner(fresh).read()
        with pytest.raises(StateError):c.cutover(native,config,settings,**args)
        assert calls==['pause','apply','resume']
    assert (port.state['cases'],port.state['requests'],db.rows,parent.value)==before[1:]
    assert db.calls==ai.analyze_receipt.call_count==0


@pytest.mark.parametrize('fault',['before','delivered','different'])
def test_format_write_is_once_and_unknown_delivery_preserves_existing_stop_and_owner_fence(monkeypatch,fault):
    native,config,settings,args,calls,_,_,ai,port,db,_,_=rig(monkeypatch)
    original_write=native.transport.write;format_writes=[]
    def write(payload):
        if json.loads(payload)['schema']!=storage.PHYSICAL_SCHEMA:return original_write(payload)
        if not format_writes:
            format_writes.append(payload)
            if fault=='delivered':original_write(payload)
            elif fault=='different':native.transport.payload=b'Unknown synthetic delivery'
            raise TimeoutError('Synthetic one-shot delivery')
        format_writes.append(payload);return original_write(payload)
    native.transport.write=write
    if fault=='delivered':
        assert c.cutover(native,config,settings,**args)['written']==0
        assert native.storage_enabled and calls==['pause','apply','resume']
    else:
        with pytest.raises(StateError,match='write_unknown'):c.cutover(native,config,settings,**args)
        assert calls==['pause']
        assert args['status']()['stopped'] is True and args['status']()['registration_enabled'] is False
        with pytest.raises(StateError,match='review_disabled_or_unknown'):args['port'].status()
        with pytest.raises(StateError,match='unknown_no_retry'):ReceiptOwner(native).read()
    previous=len(format_writes)
    with pytest.raises(StateError):c.cutover(native,config,settings,**args)
    assert len(format_writes)==previous and format_writes.count(format_writes[0])==1
    assert db.calls==ai.analyze_receipt.call_count==0


@pytest.mark.parametrize('change',['approval','schema','preimage','reader','maintenance_reader'])
def test_missing_or_changed_fixed_evidence_denies_before_initial_native_save(monkeypatch,change):
    native,config,settings,args,calls,_,_,ai,_,db,_,_=rig(monkeypatch)
    if change=='approval':config[scope.STORAGE]['approval_reference']=''
    elif change=='schema':config[scope.STORAGE]['schema']='unsupported'
    elif change=='preimage':config[scope.STORAGE]['before_native_sha256']='0'*64
    elif change=='reader':
        status=args['port'].status
        args['port'].status=lambda:dict(status(),native_storage_reader='old-reader')
    else:
        status=args['status']
        args['status']=lambda:{k:v for k,v in status().items() if k!='native_storage_reader'}
    before=native.transport.read();writes=native.transport.writes
    with pytest.raises(StateError):c.cutover(native,config,settings,**args)
    assert native.transport.read()==before and native.transport.writes==writes and calls==[]
    assert db.calls==ai.analyze_receipt.call_count==0


def test_generic_store_has_no_format_migration_without_existing_explicit_cutover_record(monkeypatch):
    native,_,_,_,_,_,_,_,_,_,_,_=cutover_rig(monkeypatch)
    before=native.transport.read();writes=native.transport.writes
    with pytest.raises(StateError):native.migrate_storage()
    assert native.transport.read()==before and native.transport.writes==writes


def test_concurrent_native_change_is_not_overwritten_and_does_not_release_pause(monkeypatch):
    native,config,settings,args,calls,_,_,ai,_,db,_,_=rig(monkeypatch)
    original=args['port'].normal_scope;changed=[]
    def invoke(action,*parameters):
        result=original(action,*parameters)
        if action=='pause':
            value=json.loads(native.transport.payload);value['synthetic_peer_change']='must survive'
            native.transport.payload=encoded(value);changed.append(native.transport.payload)
        return result
    args['port'].normal_scope=invoke
    with pytest.raises(StateError,match='result_changed'):c.cutover(native,config,settings,**args)
    assert calls==['pause'] and native.transport.read()==changed[0]
    assert args['status']()['stopped'] is True and args['status']()['backend_enabled'] is False
    with pytest.raises(StateError):c.cutover(native,config,settings,**args)
    assert native.transport.read()==changed[0] and db.calls==ai.analyze_receipt.call_count==0


def test_lost_format_readback_leaves_durable_started_state_even_when_delivery_succeeded(monkeypatch):
    native,config,settings,args,calls,_,_,ai,_,db,_,_=rig(monkeypatch)
    original_write,original_read=native.transport.write,native.transport.read;pending=[];sent=[]
    def write(payload):
        original_write(payload)
        if json.loads(payload)['schema']==storage.PHYSICAL_SCHEMA:
            sent.append(payload);pending.append(True)
    def read():
        if pending:pending.pop();raise TimeoutError('Synthetic lost format readback')
        return original_read()
    native.transport.write,native.transport.read=write,read
    with pytest.raises(TimeoutError):c.cutover(native,config,settings,**args)
    assert len(sent)==1 and calls==['pause'] and args['status']()['stopped'] is True
    fresh=ReimportStore(native.transport,native.expected_digest,native.spreadsheet_id)
    assert fresh.storage_enabled
    with pytest.raises(StateError,match='unknown_no_retry'):ReceiptOwner(fresh).read()
    with pytest.raises(StateError):c.cutover(native,config,settings,**args)
    assert len(sent)==1 and db.calls==ai.analyze_receipt.call_count==0
