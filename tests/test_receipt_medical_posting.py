"""Real native Medical writer and Script receiver, synthetic IO only."""
from copy import deepcopy
import json
import pytest
from app.drive_run_state import StateError
from app.receipt_hosted import KEY
from app.receipt_purpose_owner import stage,check_request
from test_receipt_purpose_owner import rig,register


def setup(monkeypatch):
    runtime,transport,ai,port,accounting,_,parent,entry,service,_=rig(monkeypatch,'medical')
    runtime.legacy_migration=False;runtime.native_apply=runtime.owner.financial_apply=True
    runtime._fresh=lambda source: True
    value=deepcopy(runtime.owner.store.value);value[KEY]['financial_write_enabled']=True;runtime.owner.store.save(value)
    stage(runtime,entry,ordinary_question=True)
    register(port,entry,dict(date='2026-01-03',merchant='Synthetic Clinic',amount=1000,category='医療・保険｜病院',payment='現金'))
    return runtime,transport,ai,port,accounting,parent,entry,service


def test_manual_registration_uses_existing_medical_writer_readback_and_same_case(monkeypatch):
    runtime,transport,ai,port,accounting,_,entry,service=setup(monkeypatch)
    result=runtime.register(entry['request_id'])
    assert result['state']=='記帳済み' and result['financial_write_count']==3 and result['exact_readback'] is True
    assert service.items[entry['native_ref']['key']]['status']=='applied'
    assert service.db.writes==3 and ai.analyze_receipt.call_count==accounting.calls==0
    request=runtime.owner.read()['requests'][entry['request_id']];check_request(request,entry['request_id'])
    assert request['result']['state']=='検証済み・未記帳' and request['result']['financial_write_count']==0
    assert request['posting']['phase']=='complete' and request['posting']['result']==result
    assert json.loads(port.read(entry['request_id'])['row'][8])==result
    saved=transport.read();calls=deepcopy(service.db.writes)
    with pytest.raises(StateError):runtime.register(entry['request_id'])
    assert saved==transport.read() and calls==service.db.writes


@pytest.mark.parametrize('when',['before_append','after_append','finish'])
def test_unknown_never_replays_in_unified_or_legacy_medical_worker(monkeypatch,when):
    runtime,transport,ai,port,_,_,entry,service=setup(monkeypatch)
    append=service.db.append_raw
    def fault(*args,**kw):
        if when=='before_append':raise TimeoutError()
        append(*args,**kw)
        if when=='after_append':raise TimeoutError()
    if when!='finish':monkeypatch.setattr(service.db,'append_raw',fault)
    else:
        finish=port.finish
        def lost(*args):finish(*args);raise TimeoutError()
        monkeypatch.setattr(port,'finish',lost)
    with pytest.raises((StateError,TimeoutError)):runtime.register(entry['request_id'])
    calls=deepcopy(service.db.writes);saved=transport.read()
    with pytest.raises(StateError,match='unknown_no_retry'):runtime.owner.read()
    assert service.apply_confirmations()==0
    with pytest.raises(StateError,match='unified_owner_required'):
        service._write_accounting_plan(entry['native_ref']['key'],deepcopy(service.items[entry['native_ref']['key']]))
    assert calls==service.db.writes and saved==transport.read() and ai.analyze_receipt.call_count==0


def test_private_parent_revocation_between_native_appends_stops_without_next_write(monkeypatch):
    runtime,_,_,_,_,parent,entry,service=setup(monkeypatch)
    append=service.db.append_raw
    def revoke(*args,**kw):append(*args,**kw);parent.fail('receipts')
    monkeypatch.setattr(service.db,'append_raw',revoke)
    with pytest.raises(StateError):runtime.register(entry['request_id'])
    assert service.db.writes==1 and service.apply_confirmations()==0


def test_real_service_factory_uses_explicit_existing_financial_db_for_medical(monkeypatch):
    from types import SimpleNamespace
    from app.receipt_purpose_owner import open_services
    runtime,_,ai,_,accounting,_,entry,service=setup(monkeypatch)
    service.db.sid=runtime.owner.store.spreadsheet_id
    monkeypatch.setattr('app.google_clients.read_only_sheets_service',lambda:pytest.fail('normal medical must use the bound existing DB'))
    monkeypatch.setattr('app.receipt_shared_sources.open_existing',lambda *_:None)
    actual=open_services(SimpleNamespace(spreadsheet_id=service.db.sid),runtime.owner.store,service.verify_source,{},financial_db=service.db)
    runtime.purpose_services=actual
    answer=runtime.register(entry['request_id'])
    assert answer['state']=='記帳済み' and actual._get('medical').db is service.db
    assert service.db.writes==3 and ai.analyze_receipt.call_count==accounting.calls==0


def test_off_remains_validation_only_and_does_not_adopt_old_registration(monkeypatch):
    runtime,_,ai,_,_,_,entry,service=setup(monkeypatch)
    value=deepcopy(runtime.owner.store.value);value[KEY]['financial_write_enabled']=False;runtime.owner.store.save(value)
    before=deepcopy(service.items)
    answer=runtime.register(entry['request_id'])
    assert answer['state']=='検証済み・未記帳' and answer['financial_write_count']==0
    assert service.items==before and service.db.writes==ai.analyze_receipt.call_count==0
    assert 'posting' not in runtime.owner.read()['requests'][entry['request_id']]


@pytest.mark.parametrize('field',['parsed','rows','native_readback','finished_row'])
def test_completed_medical_history_rejects_changed_frozen_evidence(monkeypatch,field):
    runtime,transport,_,_,_,_,entry,service=setup(monkeypatch)
    runtime.register(entry['request_id'])
    request=deepcopy(runtime.owner.read()['requests'][entry['request_id']]);intent=request['posting']
    if field=='parsed':intent['plan']['parsed']['total']+=1
    elif field=='rows':intent['plan']['rows'][1][1][4]+=1
    elif field=='native_readback':intent[field]['status']='pending'
    else:intent[field][6]='0'*64
    with pytest.raises(StateError):check_request(request,entry['request_id'])
    before=transport.read();assert not service.refresh_needed();service.mark_refreshed();assert transport.read()==before


def test_medical_revalidation_crosses_seconds_without_changing_frozen_server_plan(monkeypatch):
    calls=[]
    def clock():
        calls.append(len(calls))
        return '2026-12-12 00:00:'+str(len(calls)-1).zfill(2)
    monkeypatch.setattr('app.receipt_confirmation.now_jst_string',clock)
    runtime,_,ai,port,_,_,entry,service=setup(monkeypatch)
    answer=runtime.register(entry['request_id'])
    assert answer['state']=='記帳済み' and answer['exact_readback'] and service.db.writes==3
    plan=runtime.owner.read()['requests'][entry['request_id']]['posting']['plan']
    assert plan['rows'][0][1][7]=='2026-12-12 00:00:00'
    assert plan['rows'][-1][1][1]=='2026-12-12 00:00:01'
    assert len(calls)==2 and ai.analyze_receipt.call_count==0
    assert json.loads(port.read(entry['request_id'])['row'][8])==answer
