"""Exercise the production context inspection, not the test-only inspector."""
from copy import deepcopy
import json
from types import SimpleNamespace

import pytest

from app import receipt_source_restoration as restoration
from app.drive_run_state import StateError
from app.receipt_purpose_owner import make_pdf_case,observe_pdf
from test_shared_original_script_boundary import rig


@pytest.mark.parametrize('pending',['none','intent','authority','imported'])
def test_real_context_accepts_unclaimed_registry_and_refuses_existing_effect(monkeypatch,pending):
    runtime,_,ai,_,accounting,_,_,service,entry,db,_,_=rig(monkeypatch,'pdf_accounting',item_count=1,classification='normal')
    uid=entry['native_ref']['key'];image=service.store.load()
    unit=next(page['units'][uid] for page in image['pages'].values() if uid in page['units'])
    assert 'intent' in unit and unit['intent'] is None and unit['posting_authority'] is None
    if pending=='intent':unit['intent']={'status':'claimed'}
    if pending=='authority':unit['posting_authority']={'status':'issued'}
    if pending=='imported':unit['status']='imported'
    monkeypatch.setattr(service.store,'load',lambda:deepcopy(image))
    # Freeze the real observed native snapshot for this exact state. This
    # reaches the context's intent check even when the project view is held.
    entry=deepcopy(entry)
    entry['native_snapshot_json']=json.dumps(observe_pdf(service.store,'pdf_accounting',uid))
    port=SimpleNamespace(pending=lambda:[],status=lambda:dict(processing_count=0),
        registration_status=lambda rid:dict(target_request_count=0,registration_enabled=True,backend_enabled=True,stopped=False),
        lookup_case=lambda case,rid:entry)
    financial=dict(financial_sha256='a'*64,financial_metadata_sha256='b'*64)
    monkeypatch.setattr('app.google_clients.read_only_drive_service',lambda:object())
    monkeypatch.setattr('app.google_clients.read_only_sheets_service',lambda:object())
    monkeypatch.setattr('app.receipt_parent_recovery.financial_observation',lambda *_:deepcopy(financial))
    monkeypatch.setattr('app.receipt_pdf_review.open_reviews',lambda *_:service)
    monkeypatch.setattr('app.sheets.SheetsDB',lambda *a,**k:SimpleNamespace(get_raw=lambda _:[]))
    def inspect_only(native,record,*,inspect,**kwargs):
        inspect()
        return dict(found=1,written=0,registrations=0,financial_write_count=0)
    monkeypatch.setattr(restoration,'operate',inspect_only)
    record=dict(registration=dict(entry=entry),observations=financial)
    before=deepcopy((runtime.owner.store.value,service.store.load(),db.data,accounting.rows))
    call=lambda:restoration.run_context(SimpleNamespace(spreadsheet_id='synthetic-book'),runtime.owner.store,
        record,authority=SimpleNamespace(env={},check=lambda:None),port=port,observer=None,apply=False)
    if pending=='none':assert call()['registrations']==0
    else:
        with pytest.raises(StateError):call()
    assert (runtime.owner.store.value,service.store.load(),db.data,accounting.rows)==before
    assert ai.analyze_receipt.call_count==0
