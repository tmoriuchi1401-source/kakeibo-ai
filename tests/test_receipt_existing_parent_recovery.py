"""Synthetic native v2 archive/release; no production credentials or replay."""
import base64,json
from copy import deepcopy
from hashlib import sha256
from unittest.mock import Mock

import pytest

from app import receipt_existing_parent_recovery as r,receipt_normal_cutover as cut
from app.drive_run_state import StateBinding,StateError
from app.page_receipt_model import digest
from app.production_ledger import ProductionLedger,initial_ledger
from app.receipt_reimport_production import ReimportStore,encoded
from app.receipt_storage import encode_root,MARKER,SCHEMA
from test_receipt_reimport_production import MemoryTransport
from test_receipt_normal_cutover import rig


def fixture(monkeypatch):
    native,config,settings,args,_,_,_,ai,_,db,_,_=rig(monkeypatch)
    cut.cutover(native,config,settings,**args)
    whole=deepcopy(native.value);whole[MARKER]=dict(schema=SCHEMA)
    transport=MemoryTransport(encoded(encode_root(whole)))
    native=ReimportStore(transport,native.expected_digest,native.spreadsheet_id)
    binding=StateBinding('production_run','synthetic-sheet','synthetic-folder','synthetic-parent')
    initial=initial_ledger(binding);parent=MemoryTransport(initial);ledger=ProductionLedger(parent,binding)
    ledger.begin('receipts','c'*32);ledger.fail('receipts')
    record=dict(schema=r.SCHEMA,failed_run=123,failed_sha='a'*40,parent_sha256=sha256(parent.read()).hexdigest(),
        parent_attempt='c'*32,native_sha256=sha256(native.payload).hexdigest(),manifest_digest=digest(native.value['manifest']),
        initial_parent_exact_b64=base64.b64encode(initial).decode(),failure_evidence_sha256='e'*64,case_count=2,
        **{key:str(i+1)*64 for i,key in enumerate(r.OBSERVATIONS)})
    record['evidence_reference']=digest(record)
    return dict(record=record,parent=parent,binding=binding,native=native,
        observe=Mock(return_value={k:record[k] for k in r.OBSERVATIONS}),guard=Mock(),apply=True,
        operator=dict(run_id=456,sha='b'*40,attempt=1)),ai,db


def test_real_v2_archive_then_exact_release_preserves_old_root_and_every_other_source(monkeypatch):
    k,ai,db=fixture(monkeypatch);native=k['native'];transport=native.transport;before=deepcopy(native.value);raw=k['parent'].read();pw=k['parent'].writes
    assert r.reconcile(**dict(k,apply=False))['mode']=='preview'
    assert native.transport.writes==0 and k['parent'].writes==pw
    assert r.reconcile(**k)['automatic_resume'] is False
    fresh=ReimportStore(native.transport,native.expected_digest,native.spreadsheet_id)
    assert fresh.storage_enabled
    archive=fresh.value.pop(r.HISTORY)[digest(k['record'])]
    assert fresh.value==before and base64.b64decode(archive['original_parent_exact_b64'])==raw
    assert archive['record']==k['record']
    expected=json.loads(raw);expected['generation']+=1;expected['sources']['receipts'].update(phase='ready',attempt='',error='')
    assert json.loads(k['parent'].read())==expected and transport.writes==1 and k['parent'].writes==pw+1
    assert db.calls==ai.analyze_receipt.call_count==0
    with pytest.raises(StateError):r.reconcile(**k)


@pytest.mark.parametrize('change',[*r.OBSERVATIONS,'native','parent','other_parent_change','pending_request','financial','stopped','legacy','record'])
def test_changed_evidence_or_unresolved_state_prevents_any_write(monkeypatch,change):
    k,_,_=fixture(monkeypatch);native=k['native']
    if change in r.OBSERVATIONS:k['observe'].return_value[change]='f'*64
    if change=='native':native.payload+=b' '
    if change=='parent':k['parent'].payload+=b' '
    if change=='other_parent_change':ProductionLedger(k['parent'],k['binding']).begin('bank','d'*32)
    if change=='pending_request':next(iter(native.value['receipt_hosted_v1']['requests'].values()))['state']='started'
    if change=='financial':native.value['receipt_hosted_v1']['financial_write_enabled']=True
    if change=='stopped':native.value['receipt_hosted_v1']['stopped']=True
    if change=='legacy':native.value['receipt_hosted_v1']['review_only_plan']={}
    if change=='record':k['record']['case_count']+=1
    nw=native.transport.writes;pw=k['parent'].writes
    with pytest.raises(StateError):r.reconcile(**k)
    assert native.transport.writes==nw and k['parent'].writes==pw


@pytest.mark.parametrize('fault',['native_before','native_after','parent_before','parent_after','after_archive_guard','after_archive_evidence'])
def test_lost_write_or_changed_guard_never_replays_failed_source(monkeypatch,fault):
    k,_,_=fixture(monkeypatch);transport=k['native'].transport;pw=k['parent'].writes
    if fault.startswith('native_'):setattr(transport,'fail_'+fault.split('_')[1],True)
    if fault.startswith('parent_'):setattr(k['parent'],'fail_'+fault.split('_')[1],True)
    if fault=='after_archive_guard':k['guard'].side_effect=[None,None,StateError('synthetic_stop')]
    if fault=='after_archive_evidence':k['observe'].side_effect=[k['observe'].return_value,k['observe'].return_value,{}]
    if fault=='native_after':assert r.reconcile(**k)['mode']=='reconciled_stop'
    else:
        with pytest.raises((StateError,OSError)):r.reconcile(**k)
    assert transport.writes==1 and k['parent'].writes<=pw+1
    if fault!='native_before':
        k['guard'].side_effect=None;k['observe'].side_effect=None
        nw=transport.writes;pw=k['parent'].writes
        with pytest.raises(StateError):r.reconcile(**k)
        assert transport.writes==nw and k['parent'].writes==pw


def test_router_keeps_existing_operator_scope_and_no_source_execution(monkeypatch):
    from app import receipt_parent_recovery as existing
    k,_,_=fixture(monkeypatch);env=dict(GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(dict(receipt_parent_reconciliation=k['record'])))
    called=Mock(return_value=dict(success=True));monkeypatch.setattr(r,'run_from_environment',called)
    assert existing._run_from_environment(env,apply=False)==dict(success=True)
    called.assert_called_once_with(env,apply=False)
