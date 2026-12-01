"""Real owner/Script/store composition; synthetic data and transports only."""
from copy import deepcopy
from hashlib import sha256
from unittest.mock import Mock

import pytest

from app import production_flow as flow,receipt_hosted as hosted
from app.drive_run_state import StateError
from app.production_ledger import ProductionLedger,initial_ledger
from app.receipt_hosted_writer import ReviewOnlyReceiptAuthority
from test_receipt_purpose_owner import bootstrap_rig
from test_receipt_reimport_production import MemoryTransport


def fixture(monkeypatch):
    runtime,transport,ai,port,db,args,old_parent,entry,service,settings,plan_env,pdf=bootstrap_rig(monkeypatch)
    parent=ProductionLedger(MemoryTransport(initial_ledger(old_parent.binding)),old_parent.binding)
    env={**runtime.writer.authority.env,**plan_env};env.pop('RECEIPT_PARENT_ATTEMPT')
    env.update(GEMINI_API_KEY='SYNTHETIC_KEY_MUST_BE_REMOVED',GOOGLE_GMAIL_TOKEN_JSON='SYNTHETIC_GMAIL')
    env.update(SPREADSHEET_ID='synthetic-sheet',KAKEIBO_STATE_FOLDER_ID='synthetic-folder',
        AMAZON_STATE_FILE_ID='synthetic-amazon-state',AUPAY_CARD_STATE_FILE_ID='synthetic-card-state',
        BANK_STATE_FILE_ID='synthetic-bank-state')
    def authority(_settings,current):
        runtime.writer.authority=ReviewOnlyReceiptAuthority(current,parent)
        return runtime.writer.authority
    monkeypatch.setattr(hosted,'production_authority',authority)
    def invoke(source,*,apply,env):
        assert source=='receipts' and apply
        assert 'GEMINI_API_KEY' not in env and 'GOOGLE_GMAIL_TOKEN_JSON' not in env
        assert 'RECEIPT_PARENT_ATTEMPT' not in env
        assert env['RECEIPT_REVIEW_ONLY_PARENT_SHA256']==sha256(parent.payload).hexdigest()
        hosted.ensure_review_namespace(settings,env)
        return dict(written=0,review=runtime.process_pending(),needs_review=runtime.last_staged_count)
    monkeypatch.setattr(flow,'invoke',invoke)
    return runtime,transport,ai,port,db,parent,env


@pytest.mark.parametrize('fault',['none','owner','state_before','intake_after','bootstrap_begin_after','bootstrap_finish_after'])
def test_metadata_failure_preserves_parent_and_own_unknown_without_replay(monkeypatch,tmp_path,fault):
    runtime,transport,ai,port,db,parent,env=fixture(monkeypatch)
    before_parent=parent.transport.read();writes=parent.transport.writes;before_finance=deepcopy(db.rows)
    if fault=='owner':port.status=Mock(side_effect=TimeoutError('synthetic lost owner response'))
    if fault=='state_before':transport.fail_before=True
    if fault=='intake_after':
        original=port.intake
        def intake(*a):original(*a);raise TimeoutError('synthetic intake response lost')
        port.intake=Mock(side_effect=intake)
    if fault=='bootstrap_begin_after':
        original=port.begin_bootstrap
        def begin(*a):original(*a);raise TimeoutError('synthetic reservation response lost')
        port.begin_bootstrap=Mock(side_effect=begin)
    if fault=='bootstrap_finish_after':
        original=port.finish_bootstrap
        def finish(*a):original(*a);raise TimeoutError('synthetic completion response lost')
        port.finish_bootstrap=Mock(side_effect=finish)
    runners=flow.assemble(env,tmp_path,apply=True,bank_apply=False,ledger=parent)
    if fault=='none':assert runners['receipts']()['needs_review']==1
    else:
        with pytest.raises((StateError,TimeoutError)):runners['receipts']()
    assert parent.transport.read()==before_parent and parent.transport.writes==writes
    assert db.rows==before_finance and db.calls==ai.analyze_receipt.call_count==0
    if fault in {'state_before','bootstrap_begin_after'}:
        assert 'receipt_hosted_v1' not in runtime.owner.store.value
        assert port.state['properties']['RECEIPT_REVIEW_STOPPED'].startswith('review_state_install:')
        attempts=transport.writes
        with pytest.raises(StateError):runners['receipts']()
        assert transport.writes==attempts and port.calls.count('bootstrap')==1
    if fault=='intake_after':
        calls=port.intake.call_count
        with pytest.raises(StateError,match='unknown_no_retry'):runtime.owner.read()
        assert port.intake.call_count==calls==1
    monkeypatch.setattr('app.google_clients.read_only_drive_service',lambda:object())
    monkeypatch.setattr(flow,'DurableState',lambda *a:Mock(inspect=lambda:dict(phase='ready')))
    flow.verify_source_readiness(env,ProductionLedger(parent.transport,parent.binding).value['sources'])


@pytest.mark.parametrize('change',['pending','other_pending','stale_sha','self_hosted','wrong_workflow','malformed_plan'])
def test_review_metadata_does_not_bypass_any_existing_upstream_guard(monkeypatch,tmp_path,change):
    runtime,transport,ai,port,db,parent,env=fixture(monkeypatch)
    if change=='pending':parent.begin('receipts','c'*32);parent.fail('receipts')
    if change=='other_pending':parent.begin('bank','d'*32)
    if change=='stale_sha':env['KAKEIBO_VALIDATED_MAIN_SHA']='d'*40
    if change=='self_hosted':env['RUNNER_ENVIRONMENT']='self-hosted'
    if change=='wrong_workflow':env['WORKFLOW_REF']='synthetic-other-workflow'
    if change=='malformed_plan':env['GOOGLE_RECEIPT_OWNER_TOKEN_JSON']='{"review_only_plan":{}}'
    before=parent.transport.read();native=transport.read()
    with pytest.raises(StateError):flow.assemble(env,tmp_path,apply=True,bank_apply=False,ledger=parent)['receipts']()
    assert parent.transport.read()==before and transport.read()==native and not port.state.get('ui')
    assert db.calls==ai.analyze_receipt.call_count==0


def test_metadata_execution_can_never_apply_a_financial_plan(monkeypatch,tmp_path):
    runtime,_,ai,_,db,parent,env=fixture(monkeypatch)
    flow.assemble(env,tmp_path,apply=True,bank_apply=False,ledger=parent)['receipts']()
    with pytest.raises(StateError,match='review_financial_write_forbidden'):
        runtime.writer.apply({},verify_intent=lambda _:pytest.fail('financial intent'))
    assert db.calls==ai.analyze_receipt.call_count==0


@pytest.mark.parametrize('fault',['records_array','requests_array','financial_on','wrong_owner','wrong_hash','wrong_stop'])
def test_initial_script_stop_cannot_clear_without_exact_native_readback(monkeypatch,tmp_path,fault):
    import json
    from app.receipt_reimport_production import encoded
    runtime,transport,ai,port,db,parent,env=fixture(monkeypatch)
    original=port.finish_bootstrap
    def finish(rid,plan,file_id,hashed):
        value=json.loads(transport.read())
        if fault=='records_array':value['receipt_hosted_v1']['records']=[]
        if fault=='requests_array':value['receipt_hosted_v1']['requests']=[]
        if fault=='financial_on':value['receipt_hosted_v1']['financial_write_enabled']=True
        if fault=='wrong_owner':value['manifest']['owner_email']='other@synthetic.invalid'
        if fault in {'records_array','requests_array','financial_on','wrong_owner'}:
            transport.payload=encoded(value);hashed=sha256(transport.payload).hexdigest()
        if fault=='wrong_hash':hashed='a'*64
        if fault=='wrong_stop':port.state['properties']['RECEIPT_REVIEW_STOPPED']='synthetic_other_unknown'
        return original(rid,plan,file_id,hashed)
    port.finish_bootstrap=finish;before=parent.transport.read()
    with pytest.raises(StateError):flow.assemble(env,tmp_path,apply=True,bank_apply=False,ledger=parent)['receipts']()
    assert port.state['properties']['RECEIPT_REVIEW_STOPPED']
    assert parent.transport.read()==before and db.calls==ai.analyze_receipt.call_count==0


@pytest.mark.parametrize('bad_digest',[None,[],['a'*64],{},True])
def test_initial_bootstrap_rejects_coercible_digest_before_any_state_reservation(monkeypatch,bad_digest):
    _,transport,ai,port,db,_,_=fixture(monkeypatch)
    before=transport.read()
    with pytest.raises(StateError):port.begin_bootstrap('11111111-1111-4111-8111-111111111111',bad_digest)
    assert transport.read()==before and not port.state['properties'].get('RECEIPT_REVIEW_STOPPED')
    assert db.calls==ai.analyze_receipt.call_count==0
