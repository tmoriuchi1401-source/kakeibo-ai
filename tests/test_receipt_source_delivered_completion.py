"""Archived delivered-registration evidence survives retired execution entry."""
from copy import deepcopy
from hashlib import sha256
import json
from types import SimpleNamespace

import pytest

from app import receipt_source_restoration as restoration
from app.drive_run_state import StateError
from app.page_receipt_model import digest
from test_receipt_column_layout import ColumnScriptReview
from test_receipt_source_restoration import recover_fixture
from test_shared_original_script_boundary import rig


def delivered(monkeypatch):
    from app.receipt_purpose_owner import make_pdf_case
    runtime,transport,ai,old,accounting,args,parent,service,_,db,meta,flags=rig(monkeypatch,'pdf_accounting',item_count=1,classification='normal')
    service.read_categories=db.categories;uid=next(uid for p in service.store.load()['pages'].values() for uid in p['units'])
    entry=make_pdf_case(service,'pdf_accounting',uid);bridge=ColumnScriptReview();bridge.state['config']=old.state['config']
    bridge.bootstrap_transport=transport;bridge.flags=flags
    config=json.loads(bridge.state['properties']['RECEIPT_REVIEW_CONFIG_JSON']);config.update(old.state['config'])
    bridge.state['properties']['RECEIPT_REVIEW_CONFIG_JSON']=json.dumps(config)
    bridge.state['properties']['RECEIPT_REVIEW_SHARED_SOURCES_JSON']=old.state['properties']['RECEIPT_REVIEW_SHARED_SOURCES_JSON']
    runtime.review=bridge;runtime.stage_native(entry)
    with pytest.raises(TimeoutError):
        recover_fixture(runtime,bridge,entry,service,metadata=meta,flags=flags,
            register=lambda:bridge.register_case(entry,dict(action='原本と全商品を確認',amount=100)),fault='lost')
    record=bridge.restoration_record;native=runtime.owner.store
    completion=completion_for(native,bridge,record)
    return runtime,bridge,entry,service,db,accounting,ai,record,completion


def completion_for(native,bridge,record):
    rid=record['registration']['entry']['request_id']
    peers=deepcopy(bridge.state['properties']);peers.pop('RECEIPT_REVIEW_SHARED_SOURCES_JSON');peers.pop('RECEIPT_REVIEW_RECOVERED:'+rid)
    row=bridge.read(rid)['row']
    completion=dict(schema=restoration.COMPLETION_SCHEMA,record_packed=restoration.packed(record),before_native_sha256=sha256(native.payload).hexdigest(),
        before_root_digest=digest(native.value),row_digest=digest(row),peer_properties=peers,failed_run_id='12345',approval_reference='Synthetic explicit delivered-readback approval',
        financial_sha256=record['observations']['financial_sha256'],financial_metadata_sha256=record['observations']['financial_metadata_sha256'],financial_evidence_digest=digest('Synthetic exact unchanged ledger proof'))
    return completion


def historical_completed(native,record,completion):
    """Test-only archived fixture, not a callable production recovery path."""
    value=deepcopy(native.value)
    value[restoration.HISTORY][digest(record)]=dict(phase='complete',record_packed=restoration.packed(record),
        verified=True,row_digest=completion['row_digest'],delivered_readback=deepcopy(completion))
    restoration.guard_history(value);native.save(value)


def test_retired_completion_configuration_cannot_write_or_replay(monkeypatch):
    from app.receipt_source_operation import configuration,preflight
    from app.receipt_shared_sources import KEY
    runtime,bridge,entry,service,db,accounting,ai,record,completion=delivered(monkeypatch)
    native=runtime.owner.store;before=deepcopy((native.value,bridge.state,service.store.load(),db.data))
    owner=dict(review_source_binding_installation=completion,review_shared_sources=dict(schema=KEY,
        native_file_id=native.transport.binding.file_id,digest=native.value[KEY]['digest']))
    with pytest.raises(StateError,match='completion_retired'):
        configuration(dict(GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(owner)))
    with pytest.raises(StateError):preflight(native,dict(mode='restore',record=record,completion=completion))
    assert not hasattr(restoration,'complete_delivered')and not hasattr(restoration,'completion_preflight')
    assert (native.value,bridge.state,service.store.load(),db.data)==before
    assert bridge.calls.count('historical_registration_fixture')==1 and not db.writes and accounting.calls==ai.analyze_receipt.call_count==0


def test_archived_completion_keeps_existing_receipt_owner_readable(monkeypatch):
    from app.receipt_hosted import ReceiptOwner
    runtime,bridge,entry,service,db,accounting,ai,record,completion=delivered(monkeypatch)
    native=runtime.owner.store
    with pytest.raises(StateError,match='unknown_no_retry'):ReceiptOwner(native)
    historical_completed(native,record,completion)
    before=deepcopy((native.value,bridge.state,service.store.load(),db.data))
    assert ReceiptOwner(native).read()['financial_write_enabled']is False
    assert restoration.completion_record(native.value[restoration.HISTORY][digest(record)]['delivered_readback'])==record
    assert (native.value,bridge.state,service.store.load(),db.data)==before
    assert bridge.calls.count('historical_registration_fixture')==1 and not db.writes and accounting.calls==ai.analyze_receipt.call_count==0


@pytest.mark.parametrize('change',['phase','verified','row','delivered_row','packed','credential','failed_run'])
def test_archived_completion_fence_still_rejects_tampered_evidence(monkeypatch,change):
    runtime,bridge,entry,service,db,accounting,ai,record,completion=delivered(monkeypatch)
    native=runtime.owner.store;historical_completed(native,record,completion)
    root=deepcopy(native.value);archive=root[restoration.HISTORY][digest(record)]
    if change=='phase':archive['phase']='started'
    elif change=='verified':archive['verified']=False
    elif change=='row':archive['row_digest']='0'*64
    elif change=='delivered_row':archive['delivered_readback']['row_digest']='0'*64
    elif change=='packed':archive['delivered_readback']['record_packed']={}
    elif change=='credential':archive['delivered_readback']['peer_properties']['PRIVATE_TOKEN']='synthetic-forbidden'
    else:archive['delivered_readback']['failed_run_id']=''
    with pytest.raises(StateError):restoration.guard_history(root)
    assert bridge.calls.count('historical_registration_fixture')==1 and not db.writes and accounting.calls==ai.analyze_receipt.call_count==0
