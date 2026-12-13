"""Retired context rejects before IO; baseline-only inspection remains."""
from copy import deepcopy
from types import SimpleNamespace
import pytest
from app import receipt_source_restoration as restoration
from app.drive_run_state import StateError
from test_receipt_pdf_posting import financial_args


@pytest.mark.parametrize('apply',[False,True])
def test_real_context_rejects_historic_registration_before_any_provider_or_operation(monkeypatch,apply):
    values,_=financial_args(monkeypatch,1,recovery=True)
    runtime,bridge,entry,service,db,accounting,ai,_,_,_=values
    record=bridge.restoration_record
    before=deepcopy((runtime.owner.store.value,bridge.state,service.store.load(),db.data))
    def denied(*args,**kwargs):pytest.fail('retired context must reject before any provider, operation or authority')
    monkeypatch.setattr('app.google_clients.read_only_drive_service',denied)
    monkeypatch.setattr('app.google_clients.read_only_sheets_service',denied)
    monkeypatch.setattr(restoration,'operate',denied)
    with pytest.raises(StateError,match='receipt_registration_restoration_retired'):
        restoration.run_context(SimpleNamespace(),runtime.owner.store,record,
            authority=SimpleNamespace(check=denied),port=None,observer=None,apply=apply)
    assert (runtime.owner.store.value,bridge.state,service.store.load(),db.data)==before
    assert not db.writes and accounting.calls==ai.analyze_receipt.call_count==0


@pytest.mark.parametrize('busy',[False,True])
def test_baseline_only_context_keeps_pending_exclusion(monkeypatch,busy):
    values,_=financial_args(monkeypatch,1,recovery=True)
    runtime,bridge,entry,service,db,accounting,ai,_,_,_=values
    record=deepcopy(bridge.restoration_record);record['registration']=None
    monkeypatch.setattr('app.google_clients.read_only_drive_service',lambda:object())
    monkeypatch.setattr('app.google_clients.read_only_sheets_service',lambda:object())
    def inspect_only(native,record,*,inspect,**kwargs):
        inspect();return dict(registrations=0,financial_write_count=0)
    monkeypatch.setattr(restoration,'operate',inspect_only)
    port=SimpleNamespace(pending=lambda:['synthetic-pending']if busy else[],status=lambda:dict(processing_count=0))
    before=deepcopy((runtime.owner.store.value,service.store.load(),db.data))
    def call():return restoration.run_context(SimpleNamespace(),runtime.owner.store,record,
        authority=SimpleNamespace(check=lambda:None),port=port,observer=None,apply=False)
    if busy:
        with pytest.raises(StateError):call()
    else:assert call()['registrations']==0
    assert (runtime.owner.store.value,service.store.load(),db.data)==before
    assert not db.writes and accounting.calls==ai.analyze_receipt.call_count==0
