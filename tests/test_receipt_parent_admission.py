"""The real parent boundary must not poison READY during native maintenance."""
from copy import deepcopy
from unittest.mock import Mock
import pytest
from app import production_flow as flow, receipt_confirmation_production as confirmation
from app.drive_run_state import StateError
from test_receipt_capacity_normal_maintenance import setup


@pytest.mark.parametrize('kind', ['financial_off', 'stopped', 'unresolved_capacity'])
def test_native_maintenance_denies_before_parent_begin_or_child(monkeypatch, tmp_path, kind):
    native, _, env, db, parent, ai, _, _ = setup(monkeypatch)
    env['GOOGLE_RECEIPT_OWNER_TOKEN_JSON']='{}'
    root=deepcopy(native.value)
    if kind=='stopped':root['receipt_hosted_v1'].update(financial_write_enabled=True,stopped=True)
    elif kind=='unresolved_capacity':
        root['receipt_review_column_cutover_history']={'synthetic-unresolved':dict(phase='started')}
    native.save(root)
    monkeypatch.setattr(confirmation,'open_context',lambda current,apply:(None,native,None,None))
    child=Mock(side_effect=AssertionError('must_not_invoke_child'))
    monkeypatch.setattr(flow,'invoke',child)
    before=deepcopy((native.value,db.rows,parent.value));wire=parent.payload
    with pytest.raises(StateError):
        flow.assemble(env,tmp_path,apply=True,bank_apply=False,ledger=parent)['receipts']()
    assert (native.value,db.rows,parent.value)==before and parent.payload==wire
    assert not child.called and db.calls==ai.analyze_receipt.call_count==0


def test_ready_financial_parent_still_begins_and_reads_back_child(monkeypatch,tmp_path):
    native, _, env, db, parent, ai, _, _ = setup(monkeypatch)
    env['GOOGLE_RECEIPT_OWNER_TOKEN_JSON']='{}'
    root=deepcopy(native.value);root['receipt_hosted_v1']['financial_write_enabled']=True;native.save(root)
    monkeypatch.setattr(confirmation,'open_context',lambda current,apply:(None,native,None,None))
    seen=[]
    def child(source,*,apply,env):
        assert source=='receipts'and apply
        assert parent.value['sources']['receipts']['phase']=='pending'
        assert env['RECEIPT_PARENT_ATTEMPT']==parent.value['sources']['receipts']['attempt']
        seen.append(source);return dict(written=0,needs_review=1)
    monkeypatch.setattr(flow,'invoke',child)
    result=flow.assemble(env,tmp_path,apply=True,bank_apply=False,ledger=parent)['receipts']()
    assert result==dict(written=0,needs_review=1)and seen==['receipts']
    assert parent.value['sources']['receipts']['phase']=='ready'
    assert db.calls==ai.analyze_receipt.call_count==0


def test_existing_pending_is_never_released_or_replayed(monkeypatch,tmp_path):
    native, _, env, db, parent, ai, _, _ = setup(monkeypatch)
    env['GOOGLE_RECEIPT_OWNER_TOKEN_JSON']='{}'
    root=deepcopy(native.value);root['receipt_hosted_v1']['financial_write_enabled']=True;native.save(root)
    monkeypatch.setattr(confirmation,'open_context',lambda current,apply:(None,native,None,None))
    parent.begin('receipts','e'*32);parent.fail('receipts')
    wire=parent.payload;child=Mock();monkeypatch.setattr(flow,'invoke',child)
    with pytest.raises(StateError,match='source_reconciliation_required'):
        flow.assemble(env,tmp_path,apply=True,bank_apply=False,ledger=parent)['receipts']()
    assert parent.payload==wire and not child.called
    assert db.calls==ai.analyze_receipt.call_count==0


def test_child_failure_after_reservation_retains_pending(monkeypatch,tmp_path):
    native, _, env, db, parent, ai, _, _ = setup(monkeypatch)
    env['GOOGLE_RECEIPT_OWNER_TOKEN_JSON']='{}'
    root=deepcopy(native.value);root['receipt_hosted_v1']['financial_write_enabled']=True;native.save(root)
    monkeypatch.setattr(confirmation,'open_context',lambda current,apply:(None,native,None,None))
    def child(*a,**k):raise StateError('synthetic_later_failure')
    monkeypatch.setattr(flow,'invoke',child)
    with pytest.raises(StateError,match='synthetic_later_failure'):
        flow.assemble(env,tmp_path,apply=True,bank_apply=False,ledger=parent)['receipts']()
    assert parent.value['sources']['receipts']['phase']=='pending'
    assert parent.value['sources']['receipts']['error']=='source_execution_failed'
    assert db.calls==ai.analyze_receipt.call_count==0


def test_ordinary_preview_does_not_open_apply_admission(monkeypatch,tmp_path):
    def forbidden(*a,**k):raise AssertionError('preview_must_not_open_apply_admission')
    monkeypatch.setattr(flow,'verify_receipt_parent_admission',forbidden)
    monkeypatch.setattr(flow,'invoke',lambda source,*,apply,env:dict(written=0))
    assert flow.assemble({},tmp_path,apply=False,bank_apply=False)['receipts']()==dict(written=0)


def test_changed_native_wire_denies_before_reservation(monkeypatch,tmp_path):
    native, _, env, db, parent, ai, _, _ = setup(monkeypatch)
    env['GOOGLE_RECEIPT_OWNER_TOKEN_JSON']='{}'
    root=deepcopy(native.value);root['receipt_hosted_v1']['financial_write_enabled']=True;native.save(root)
    monkeypatch.setattr(confirmation,'open_context',lambda current,apply:(None,native,None,None))
    monkeypatch.setattr(native.transport,'read',lambda:b'synthetic_concurrent_change')
    child=Mock();monkeypatch.setattr(flow,'invoke',child);wire=parent.payload
    with pytest.raises(StateError,match='receipt_parent_admission_changed'):
        flow.assemble(env,tmp_path,apply=True,bank_apply=False,ledger=parent)['receipts']()
    assert parent.payload==wire and not child.called
    assert db.calls==ai.analyze_receipt.call_count==0


@pytest.mark.parametrize('purpose',['manual','pdf'])
def test_typed_posting_still_requires_its_native_preflight_before_reservation(monkeypatch,tmp_path,purpose):
    from app import receipt_manual_posting as manual,receipt_pdf_posting as pdf
    native,_,env,db,parent,ai,_,_=setup(monkeypatch)
    env['GOOGLE_RECEIPT_OWNER_TOKEN_JSON']='{}'
    selected=manual if purpose=='manual'else pdf
    other=pdf if purpose=='manual'else manual
    monkeypatch.setattr(selected,'configuration',lambda _:dict(synthetic='invalid_native'))
    monkeypatch.setattr(other,'configuration',lambda _:None)
    monkeypatch.setattr(selected,'execution_request',lambda *a,**k:None)
    monkeypatch.setattr(confirmation,'open_context',lambda *a:(None,native,None,None))
    def reject(*a,**k):raise StateError('synthetic_posting_native_fence')
    monkeypatch.setattr(selected,'preflight',reject)
    monkeypatch.setattr(flow,'verify_receipt_parent_admission',lambda *_:pytest.fail('ordinary_admission_reached'))
    child=Mock();monkeypatch.setattr(flow,'invoke',child);wire=parent.payload
    with pytest.raises(StateError,match='synthetic_posting_native_fence'):
        flow.assemble(env,tmp_path,apply=True,bank_apply=False,ledger=parent)['receipts']()
    assert parent.payload==wire and not child.called
    assert db.calls==ai.analyze_receipt.call_count==0
