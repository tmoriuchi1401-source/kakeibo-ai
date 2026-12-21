"""Completed nonfinancial intake only; synthetic data and memory transports."""
from copy import deepcopy
from hashlib import sha256
import json
import pytest
from app import receipt_pdf_analysis_recovery as recovery,receipt_pdf_progress_proof as proof
from app.drive_run_state import StateError
from app.page_receipt_model import digest
from app.production_ledger import ProductionLedger
from test_receipt_pdf_progress_recovery import fixture as metadata_fixture
from test_pdf_intake_runner import rig


def fixture():
    k,registry,captured,seal=metadata_fixture()
    record=k['record']
    protected,_,_,_=rig(source_id='protectedOtherPDF01')
    held=protected.store.load()['pages']
    for page in held.values():page.update(status='analysis_started',analysis={},units={})
    registry['pages'].update(held)
    registry['generation']+=1
    record.update(schema=proof.INTAKE,previous_pages={},registry_before_sha256=digest(registry),
        registry_after_sha256=digest(registry))
    entries={json.loads(row[4])['request_id']:json.loads(row[4])
        for row in captured[2]['valueRanges'][0]['values'][1:]if len(row)>4}
    record['source_ids']=sorted({entries[rid]['source']['source_id']for rid in record['new_request_ids']})
    seal()
    return k,registry,captured,seal


def test_completed_intake_archive_preserves_old_UNKNOWN_and_drafts_without_replay():
    k,registry,captured,_=fixture()
    root=deepcopy(k['native'].value);old=deepcopy((registry,captured))
    before=ProductionLedger(k['parent'],k['binding']).value
    assert recovery.reconcile(**{**k,'apply':False})['native_archive_write_requests']==0
    result=recovery.reconcile(**k)
    assert result['mode']=='completed_pdf_intake_progress'
    assert result['native_archive_write_requests']==result['parent_write_requests']==1
    assert result['financial_write_requests']==result['registry_write_requests']==0
    assert all(k['native'].value[key]==value for key,value in root.items())
    assert (registry,captured)==old
    after=ProductionLedger(k['parent'],k['binding']).value
    before['generation']+=1;before['sources']['receipts'].update(phase='ready',attempt='',error='')
    assert after==before
    repeated=recovery.reconcile(**k)
    assert repeated['parent_write_requests']==repeated['native_archive_write_requests']==0


@pytest.mark.parametrize('fault',['registry','analysis_disguised','empty_intakes','extra_intakes','started',
    'old_input','old_UUID','UI_history','finance','source_privacy','other_parent','unknown_schema'])
def test_resealed_record_cannot_adopt_extra_effects_or_change_old_evidence(fault):
    k,registry,captured,seal=fixture();record=k['record']
    if fault=='registry':registry['generation']+=1
    if fault=='analysis_disguised':record['registry_before_sha256']='e'*64
    if fault=='empty_intakes':record['new_request_ids']=[]
    if fault=='extra_intakes':record['new_request_ids']*=4
    if fault=='started':k['native'].value['receipt_hosted_v1']['requests'][record['new_request_ids'][0]]['state']='started'
    if fault=='old_input':record['before_native_logical_sha256']='d'*64
    if fault=='old_UUID':record['new_request_ids'][0]='00000000-0000-4000-8000-000000000001'
    if fault=='UI_history':captured[2]['valueRanges'][1]['values'][0][0]='changed old history'
    if fault=='finance':
        assert record['financial_sha256']!='0'*64
        record['before_financial_sha256']='0'*64
    if fault=='source_privacy':
        sid=record['source_ids'][0]
        for page in registry['pages'].values():
            if page['page']['source']['source_file_id']==sid:page['page']['clearly_sensitive']=True
        record['registry_before_sha256']=record['registry_after_sha256']=digest(registry)
    if fault=='other_parent':ProductionLedger(k['parent'],k['binding']).begin('bank','d'*32)
    if fault=='unknown_schema':record['schema']='synthetic-unapproved-schema'
    seal();raw=k['parent'].read();writes=k['parent'].writes;root=deepcopy(k['native'].value)
    with pytest.raises((StateError,KeyError)):recovery.reconcile(**k)
    assert k['parent'].read()==raw and k['parent'].writes==writes and k['native'].value==root


def test_intake_only_cannot_enter_the_existing_analysis_progress_schema():
    k,_,_,seal=fixture();k['record']['schema']=proof.SCHEMA;seal()
    with pytest.raises(StateError):recovery.checked(k['record'])


def test_existing_guarded_operator_dispatches_completed_intake_without_a_new_route(monkeypatch):
    from app import receipt_parent_recovery as parent
    monkeypatch.setattr(parent,'configuration',lambda env:dict(schema=proof.INTAKE))
    calls=[]
    monkeypatch.setattr(recovery,'run_from_environment',lambda env,**kw:calls.append((env,kw)))
    env={'synthetic':'no credentials or network'}
    parent._run_from_environment(env,apply=False)
    assert calls==[(env,{'apply':False})]


@pytest.mark.parametrize('delivered',[False,True])
def test_lost_parent_response_never_resends_an_unconfirmed_release(delivered):
    k,_,_,_=fixture();write=k['parent'].write
    def unknown(value):
        if delivered:write(value)
        raise StateError('synthetic_lost_ack')
    k['parent'].write=unknown
    with pytest.raises(StateError):recovery.reconcile(**k)
    k['parent'].write=write;writes=k['parent'].writes
    if delivered:
        assert recovery.reconcile(**k)['parent_write_requests']==0
    else:
        with pytest.raises(StateError):recovery.reconcile(**k)
    assert k['parent'].writes==writes
