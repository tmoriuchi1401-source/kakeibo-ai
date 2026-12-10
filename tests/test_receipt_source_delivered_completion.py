"""One acknowledgment after delivered registration, never another registration."""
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


def checks(bridge,record,completion):
    def observe():
        return dict(record['observations'],script_peer_sha256=bridge.status()['source_binding_operator']['peer_properties_sha256'])
    def inspect():
        rid=record['registration']['entry']['request_id']
        restoration.require(bridge.pending()==[rid] and digest(bridge.read(rid)['row'])==completion['row_digest'])
    return dict(guard=lambda:None,observe=observe,inspect=inspect)


def test_delivered_configuration_uses_existing_metadata_route_and_refuses_financial_mix(monkeypatch):
    from app.receipt_source_operation import configuration,preflight
    from app.receipt_shared_sources import KEY
    runtime,bridge,entry,service,db,accounting,ai,record,completion=delivered(monkeypatch)
    native=runtime.owner.store;before=deepcopy(native.value)
    owner=dict(review_source_binding_installation=completion,review_shared_sources=dict(schema=KEY,
        native_file_id=native.transport.binding.file_id,digest=native.value[KEY]['digest']))
    config=configuration(dict(GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(owner)))
    assert config['mode']=='restore' and config['record']==record and config['completion']==completion
    assert preflight(native,config)==native.value[KEY] and native.value==before
    for forbidden in ('review_pdf_posting','review_manual_posting','review_only_plan','review_shared_source_migration'):
        changed=dict(owner,**{forbidden:True})
        with pytest.raises(StateError):configuration(dict(GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(changed)))
    assert native.value==before and not db.writes


def test_lost_registration_response_is_acknowledged_once_and_preserves_failure_evidence(monkeypatch):
    runtime,bridge,entry,service,db,accounting,ai,record,completion=delivered(monkeypatch)
    native=runtime.owner.store;before=deepcopy((native.value,bridge.state,service.store.load(),db.data));calls=bridge.calls.count('restore_registration')
    from app.receipt_hosted import ReceiptOwner
    with pytest.raises(StateError,match='unknown_no_retry'):ReceiptOwner(native)
    kw=checks(bridge,record,completion)
    assert restoration.complete_delivered(native,completion,**kw,apply=False)['registrations']==0
    assert (native.value,bridge.state,service.store.load(),db.data)==before
    saves=[];save=native.save
    def counted(value):saves.append(deepcopy(value));return save(value)
    monkeypatch.setattr(native,'save',counted)
    assert restoration.complete_delivered(native,completion,**kw,apply=True)['financial_write_count']==0
    assert len(saves)==1 and bridge.calls.count('restore_registration')==calls==1
    archive=native.value[restoration.HISTORY][digest(record)]
    assert archive['phase']=='complete' and archive['record_packed']==before[0][restoration.HISTORY][digest(record)]['record_packed']
    assert archive['delivered_readback']==completion and archive['delivered_readback']['failed_run_id']=='12345'
    assert {k:v for k,v in native.value.items()if k!=restoration.HISTORY}=={k:v for k,v in before[0].items()if k!=restoration.HISTORY}
    assert ReceiptOwner(native).read()['financial_write_enabled'] is False
    assert (bridge.state,service.store.load(),db.data)==before[1:]
    with pytest.raises(StateError):restoration.complete_delivered(native,completion,**kw,apply=True)
    assert len(saves)==1 and bridge.calls.count('restore_registration')==1
    assert not db.writes and accounting.calls==ai.analyze_receipt.call_count==0


@pytest.mark.parametrize('change',['Root','wire','row','peer','credential','other_unknown','pending','source_observation','financial_observation','lost_ack'])
def test_delivered_completion_refuses_changes_and_never_resends(monkeypatch,change):
    runtime,bridge,entry,service,db,accounting,ai,record,completion=delivered(monkeypatch)
    native=runtime.owner.store;kw=checks(bridge,record,completion)
    if change=='Root':completion['before_root_digest']='0'*64
    elif change=='wire':completion['before_native_sha256']='0'*64
    elif change=='row':completion['row_digest']='0'*64
    elif change=='peer':completion['peer_properties']['RECEIPT_REVIEW_REGISTER_ENABLED']='false'
    elif change=='credential':completion['peer_properties']['PRIVATE_TOKEN']='synthetic-forbidden';record['observations']['script_peer_sha256']=digest(completion['peer_properties']);completion['record_packed']=restoration.packed(record)
    elif change=='other_unknown':
        native.value['receipt_hosted_v1']['stopped']=True;completion['before_native_sha256']=sha256(native.payload).hexdigest();completion['before_root_digest']=digest(native.value)
    elif change=='pending':kw['inspect']=lambda:restoration.require(False)
    elif change=='source_observation':kw['observe']=lambda:dict(record['observations'],originals_sha256='0'*64)
    elif change=='financial_observation':kw['observe']=lambda:dict(record['observations'],financial_sha256='0'*64)
    else:
        save=native.save
        def lost(value):save(value);raise TimeoutError('Synthetic lost acknowledgment save response')
        monkeypatch.setattr(native,'save',lost)
    before=deepcopy((native.value,bridge.state,service.store.load(),db.data));calls=bridge.calls.count('restore_registration')
    with pytest.raises((StateError,TimeoutError)):
        restoration.complete_delivered(native,completion,**kw,apply=True)
    assert bridge.calls.count('restore_registration')==calls==1 and (bridge.state,service.store.load(),db.data)==before[1:]
    if change!='lost_ack':assert native.value==before[0]
    else:
        with pytest.raises(StateError):restoration.complete_delivered(native,completion,**kw,apply=True)
    assert not db.writes and accounting.calls==ai.analyze_receipt.call_count==0
