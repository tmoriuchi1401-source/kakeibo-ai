"""Existing fixed-ID native reader -> real column Script -> same validator."""
from copy import deepcopy
import json

import pytest

from app.drive_run_state import StateError
from app.receipt_hosted import KEY
from test_receipt_purpose_owner import rig as native_rig
from test_receipt_column_layout import ColumnScriptReview
from app import receipt_review_layout as layout


def rig(monkeypatch,kind='correction'):
    runtime,transport,ai,_,accounting,args,parent,_,service,before=native_rig(monkeypatch,kind)
    port=ColumnScriptReview();runtime.review=port;runtime.legacy_migration=False
    args.update(review=port,legacy_migration=False)
    return runtime,transport,ai,port,accounting,args,parent,service,before


def test_selected_expense_reaches_existing_column_registration_and_native_validator_once(monkeypatch):
    runtime,transport,ai,port,accounting,_,parent,service,before=rig(monkeypatch)
    original=before();owner=deepcopy(runtime.owner.store.value);parent_before=deepcopy(parent.value)
    target=runtime.correction_target('a')
    assert runtime.owner.store.value==owner and before()==original and not port.calls
    assert runtime.start_correction(target)['status']=='needs_review'
    entry=json.loads(port.state['cases'][1][4]);catalog=deepcopy(port.state['cases'])
    assert entry['native_ref']==target['native_ref'] and entry['source'] is None
    port.register_case(entry,dict(merchant='Corrected synthetic merchant'))
    result=runtime.register(entry['request_id'])
    assert result['state']=='検証済み・未記帳' and result['issues']==[] and result['financial_write_count']==0
    assert json.loads(port.read(entry['request_id'])['row'][8])==result
    saved=transport.read();grid=deepcopy(port.state['column_grid'])
    assert runtime.start_correction(target)==dict(case_id=entry['case_id'],status='already_staged',financial_write_count=0)
    assert transport.read()==saved and port.state['cases']==catalog and port.state['column_grid']==grid
    assert len(port.state['requests'])==2 and port.calls.count('intake')==port.calls.count('claim')==1
    assert before()==original and parent.value==parent_before and accounting.calls==ai.analyze_receipt.call_count==0


def test_reselecting_same_target_preserves_the_current_column_draft_and_uuid(monkeypatch):
    runtime,transport,_,port,_,_,_,_,_=rig(monkeypatch)
    target=runtime.correction_target('a');runtime.start_correction(target)
    entry=json.loads(port.state['cases'][1][4]);notes=next(i for i,(_,key) in enumerate(layout.fields()) if key==7)
    port.state['column_grid'][notes][1]='Retained synthetic in-progress note'
    before=deepcopy(port.state);native=transport.read()
    assert runtime.start_correction(target)['status']=='already_staged'
    assert port.state==before and transport.read()==native
    assert list(runtime.owner.read()['requests'])==[entry['request_id']]


def test_a_later_native_revision_is_not_minted_as_a_replacement_for_an_existing_case(monkeypatch):
    runtime,transport,_,port,_,_,_,service,_=rig(monkeypatch)
    runtime.start_correction(runtime.correction_target('a'))
    service.db.reader.rows[0][2]='New native value after prior selection'
    current=runtime.correction_target('a');before=deepcopy(port.state);native=transport.read()
    with pytest.raises(StateError):runtime.start_correction(current)
    assert port.state==before and transport.read()==native
    assert len(runtime.owner.store.value[KEY]['requests'])==1


def test_missing_script_catalog_does_not_turn_a_native_record_into_verified_intake(monkeypatch):
    runtime,transport,_,port,_,_,_,_,_=rig(monkeypatch)
    selected=runtime.correction_target('a');runtime.start_correction(selected)
    port.state['cases']=port.state['cases'][:1];native=transport.read();before=deepcopy(port.state)
    with pytest.raises(StateError):runtime.start_correction(selected)
    assert transport.read()==native and port.state==before and port.calls.count('intake')==1


@pytest.mark.parametrize('change',['target','snapshot','catalog','ledger','old_request','parent','financial','legacy','native_apply'])
def test_changed_selection_or_existing_native_authority_never_creates_a_case(monkeypatch,change):
    runtime,transport,ai,port,accounting,_,_,service,_=rig(monkeypatch)
    target=runtime.correction_target('a')
    if change=='target':target['expense_id']='b'
    if change=='snapshot':target['native_ref']['snapshot_digest']='0'*64
    if change=='catalog':service.store.data['catalog']['categories'][0]['active']=False
    if change=='ledger':service.db.reader.rows[0][2]='Concurrent synthetic merchant'
    if change=='old_request':service.prepare('REQ-'+'a'*32,'a',dict(merchant='Old pending choice'))
    if change=='parent':runtime.writer.authority.env['RECEIPT_PARENT_ATTEMPT']='revoked'
    if change=='financial':runtime.owner.store.value[KEY]['financial_write_enabled']=True
    if change=='legacy':runtime.legacy_migration=True
    if change=='native_apply':runtime.native_apply=True
    writes=transport.writes;before=deepcopy((runtime.owner.store.value,service.store.data,service.db.reader.rows))
    with pytest.raises(StateError):runtime.start_correction(target)
    assert transport.writes==writes and (runtime.owner.store.value,service.store.data,service.db.reader.rows)==before
    assert not port.calls and not service.db.calls and accounting.calls==ai.analyze_receipt.call_count==0


def test_native_change_after_reservation_keeps_started_fence_without_intake_or_resend(monkeypatch):
    runtime,transport,ai,port,accounting,_,_,service,_=rig(monkeypatch)
    selected=runtime.correction_target('a');read=service._read_target;count=0
    def racing(key):
        nonlocal count
        count+=1
        if count==4:service.db.reader.rows[0][2]='Concurrent synthetic merchant'
        return read(key)
    monkeypatch.setattr(service,'_read_target',racing)
    with pytest.raises(StateError,match='native_snapshot_changed'):runtime.start_correction(selected)
    assert len(runtime.owner.store.value[KEY]['requests'])==1
    assert next(iter(runtime.owner.store.value[KEY]['requests'].values()))['state']=='started'
    saved=transport.read()
    with pytest.raises(StateError,match='unknown_no_retry'):runtime.start_correction(selected)
    assert transport.read()==saved and 'intake' not in port.calls
    assert not service.db.calls and accounting.calls==ai.analyze_receipt.call_count==0


def test_lost_intake_response_preserves_uuid_and_fence_without_retry(monkeypatch):
    runtime,transport,ai,port,accounting,_,_,service,_=rig(monkeypatch)
    selected=runtime.correction_target('a');port.lost_after_write=True
    with pytest.raises(StateError):runtime.start_correction(selected)
    saved=transport.read();catalog=deepcopy(port.state['cases'])
    with pytest.raises(StateError,match='unknown_no_retry'):runtime.start_correction(selected)
    assert transport.read()==saved and port.state['cases']==catalog and port.calls.count('intake')==1
    assert len(runtime.owner.store.value[KEY]['requests'])==1
    assert not service.db.calls and accounting.calls==ai.analyze_receipt.call_count==0
