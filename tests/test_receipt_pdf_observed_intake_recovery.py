"""Ordinary delivery already exists: strict proof, no delivery capability."""
from copy import deepcopy
from hashlib import sha256
from unittest.mock import Mock
import pytest

from app import receipt_pdf_intake_recovery as r
from app.page_receipt_model import digest
from app.drive_run_state import StateError
from app.receipt_hosted import ReceiptOwner
from test_receipt_pdf_intake_recovery import fixture


def observed(monkeypatch):
    k,ai,db=fixture(monkeypatch)
    k['record']['schema']=r.OBSERVED
    k['record']['evidence_reference']=digest({key:value for key,value in k['record'].items()if key!='evidence_reference'})
    k['deliver']=None
    k['verify']=Mock(side_effect=lambda delivered:deepcopy(k['record']['entry'])if delivered is True else None)
    return k,ai,db


def test_ordinary_delivered_without_operator_archive_completes_with_zero_UI_calls(monkeypatch):
    k,ai,db=observed(monkeypatch);native=k['native'];transport=native.transport
    original=deepcopy(native.value);raw=k['parent'].read();nw=transport.writes;pw=k['parent'].writes
    with pytest.raises(StateError,match='unknown_no_retry'):ReceiptOwner(native,financial_apply=True)
    assert r.reconcile(**dict(k,apply=False))['intake_requests']==0
    assert transport.writes==nw and k['parent'].writes==pw
    result=r.reconcile(**k)
    assert result['intake_requests']==result['financial_write_requests']==result['registry_write_requests']==0
    assert result['native_archive_write_requests']==2 and result['parent_write_requests']==1
    assert transport.writes==nw+2 and k['parent'].writes==pw+1
    expected=deepcopy(native.value);archive=expected.pop(r.HISTORY)[k['record']['evidence_reference']]
    expected['receipt_hosted_v1']['requests'][k['record']['entry']['request_id']]['state']='started'
    assert expected==original and archive['schema']==r.OBSERVED and archive['delivery_phase']=='complete'
    assert archive['after_ui_sha256']==k['record']['ui_sha256'] and not archive['financial_write_reached']
    assert all(call.args==(True,)for call in k['verify'].call_args_list)
    assert ai.analyze_receipt.call_count==db.calls==0
    ReceiptOwner(native,financial_apply=True).read()
    with pytest.raises(StateError):r.reconcile(**k)


@pytest.mark.parametrize('fault',['delivery_capability','unproved_UI',*r.OBS,'parent','native','record_mode'])
def test_observed_mode_denies_unproved_changes_before_all_writes(monkeypatch,fault):
    k,_,_=observed(monkeypatch);native=k['native']
    if fault=='delivery_capability':k['deliver']=Mock(side_effect=AssertionError('no delivery'))
    if fault=='unproved_UI':k['verify'].return_value=None;k['verify'].side_effect=None
    if fault in r.OBS:k['observe'].return_value[fault]='0'*64
    if fault=='parent':k['parent'].payload+=b' '
    if fault=='native':native.payload+=b' '
    if fault=='record_mode':k['record']['schema']=r.SCHEMA
    nw=native.transport.writes;pw=k['parent'].writes
    with pytest.raises(StateError):r.reconcile(**k)
    assert native.transport.writes==nw and k['parent'].writes==pw
    if k['deliver']is not None:k['deliver'].assert_not_called()


def test_existing_operator_archive_cannot_be_rearmed_as_observed_mode(monkeypatch):
    from test_receipt_pdf_intake_recovery import delivered_fixture
    k,_,_=delivered_fixture(monkeypatch);native=k['native'];record=deepcopy(k['record'])
    record.update(schema=r.OBSERVED,native_sha256=sha256(native.payload).hexdigest(),
        native_logical_sha256=digest(native.value),history_present=True)
    before=deepcopy(native.value);before['receipt_hosted_v1']['requests'].pop(record['entry']['request_id'])
    record['before_native_logical_sha256']=digest(before)
    record['evidence_reference']=digest({key:value for key,value in record.items()if key!='evidence_reference'})
    k={key:value for key,value in k.items()if key!='completion'};k.update(record=record,deliver=None)
    nw=native.transport.writes;pw=k['parent'].writes
    with pytest.raises(StateError):r.reconcile(**k)
    assert native.transport.writes==nw and k['parent'].writes==pw
