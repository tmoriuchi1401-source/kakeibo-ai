"""Actual owner RPC, ScriptLock, same-tab insertion and independent REST proof."""
from copy import deepcopy
from hashlib import sha256
from types import SimpleNamespace
import json
import pytest
from app import receipt_review_capacity_cutover as c
from app.receipt_reimport_production import ReimportStore,encoded as encode_native
from app.receipt_review_cases import make_row
from app.receipt_review_column_migration import literal
from app.receipt_review_layout import fields
from app.drive_run_state import StateError
from test_receipt_reimport_production import MemoryTransport
from test_receipt_capacity_backup import encoded,metadata
from test_receipt_capacity_cutover import rig
from test_receipt_column_layout import ColumnScriptReview,ordinary
from test_receipt_column_cutover import ScriptObserver


def setup(monkeypatch):
    native,_,old,_,_,runtime,db,parent,ai,_,_=rig(monkeypatch)
    value=deepcopy(native.value);value['manifest']['owner_email']='owner@synthetic.invalid'
    binding=native.transport.binding
    native=ReimportStore(MemoryTransport(encode_native(value)),c.digest(value['manifest']),native.spreadsheet_id);native.transport.binding=binding
    port=ColumnScriptReview(40)
    port.state['column_cells']={f'{r+1}:1':dict(userEnteredValue=literal(label))for r,(label,_)in enumerate(fields(40))}
    entry=ordinary(42);row=make_row(entry,capacity=40);row[7]='Preserved unsent owner note'
    port.intake(entry,row);port.bootstrap_transport=native.transport
    observer=ScriptObserver(port);plan=c.capture(observer)
    archive=dict(schema='receipt-review-capacity-backup-v1',source=c.source_guard(plan['before']),catalog_rows=plan['catalog_rows'],request_rows=plan['request_rows'],
        record=dict(captured_at='2026-01-01T00:00:00Z',source_digest=c.digest(c.source_guard(plan['before'])),catalog_digest=c.digest(plan['catalog_rows']),
            requests_digest=c.digest(plan['request_rows']),new_uuids=0,financial_write_count=0))
    packed,ref=encoded(archive);ref['owner_email']=value['manifest']['owner_email']
    port.flags.update(drive_metadata_by_id={ref['file_id']:metadata(ref)},drive_bytes_by_id={ref['file_id']:list(packed)})
    config=c.configuration(plan,ref,'Synthetic approved one-column hundred-slot maintenance',binding.file_id,
        owner_quiescence_confirmed=True,receiver_lifecycle='pause_and_resume')
    calls=[]
    def invoke(action,key,file_id,payload_sha256):
        calls.append(action)
        return port.call(dict(action='column_cutover',command=dict(action=action,record_digest=key,file_id=file_id,payload_sha256=payload_sha256)))
    port.cutover_columns=invoke
    def status(enabled,stopped):
        value=observer.registration_status(entry['request_id'])
        return value['registration_enabled']is enabled and value['backend_enabled']is enabled and value['stopped']is stopped
    callbacks=dict(load_backup=lambda _:deepcopy(archive),capture=lambda:c.capture(observer),observe=old['observe'],guard=old['guard'],port=port,
        verify=lambda plan,enabled,stopped:c.independent_readback(observer,plan,enabled,stopped),status=status,apply=True)
    return native,config,callbacks,calls,port,observer,plan,db,parent,ai


def test_actual_script_migrates_all_forty_two_lines_and_same_uuid_with_no_registration_or_financial_authority(monkeypatch):
    native,config,args,calls,port,observer,plan,db,parent,ai=setup(monkeypatch)
    protected=deepcopy((db.rows,parent.value,native.value['receipt_hosted_v1']));requests=deepcopy(port.state['requests'])
    assert c.cutover(native,config,**args)['written']==0
    assert calls==['capacity_pause','capacity_apply','capacity_finish','capacity_resume']
    assert c.independent_readback(observer,plan,True,False)['verified']
    assert port.state['requests']==requests and (db.rows,parent.value,native.value['receipt_hosted_v1'])==protected
    assert db.calls==ai.analyze_receipt.call_count==0
    assert port.state['column_grid_properties']['rowCount']==1600
    assert native.value[c.HISTORY][c.digest(config)]['phase']=='complete'
    old=deepcopy(calls)
    with pytest.raises(StateError):c.cutover(native,config,**args)
    assert calls==old


def test_readonly_no_effect_check_preserves_new_owner_note_and_refuses_continuation(monkeypatch):
    native,config,args,calls,port,observer,plan,db,parent,ai=setup(monkeypatch)
    port.flags['drive_fail_bytes_id']=config['backup']['file_id']
    with pytest.raises(StateError):c.cutover(native,config,**args)
    port.flags.pop('drive_fail_bytes_id')
    assert calls==['capacity_pause']
    before=deepcopy(native.value)
    port.state['column_cells'].setdefault('10:2',{})['note']='New owner note after failure'
    with pytest.raises(StateError,match='receipt_capacity_recovery_preimage_changed'):
        port.cutover_columns('capacity_verify_no_effect',c.digest(config),native.transport.binding.file_id,sha256(native.payload).hexdigest())
    assert native.value==before and port.state['column_cells']['10:2']['note']=='New owner note after failure'
    status=observer.registration_status(plan['cases'][0]['entry']['request_id'])
    assert status['registration_enabled']and status['backend_enabled']and not status['stopped']
    assert db.calls==ai.analyze_receipt.call_count==0
