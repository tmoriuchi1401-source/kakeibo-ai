"""No-effect proof, immutable AI fence and exact existing parent release."""
from copy import deepcopy
from hashlib import sha256
from unittest.mock import Mock
from types import SimpleNamespace
import pytest
from app import receipt_pdf_analysis_recovery as recovery
from app.page_receipt_model import digest
from app.drive_run_state import StateError
from app.production_ledger import ProductionLedger
from test_receipt_parent_recovery import fixture as parent_fixture

def fixture():
    old=parent_fixture();native=old['native'];native.transport.binding=SimpleNamespace(file_id='synthetic-native-root');before=dict(generation=1,pages={'synthetic-page':dict(status='observed',analysis=None,units={},page=dict(source=dict(source_file_id='synthetic-source-01')))})
    page=before['pages']['synthetic-page']['page'];page.update(page_number=1,automatic_classification='normal',observation_complete=True,clearly_sensitive=False);page['source']['page_count']=3
    for number in (2,3):
        other=deepcopy(before['pages']['synthetic-page']);other['page']['page_number']=number;before['pages']['synthetic-page-'+str(number)]=other
    after=deepcopy(before);after['generation']+=1;after['pages']['synthetic-page']['status']='analysis_started'
    record=dict(schema=recovery.SCHEMA,failed_run=123,failed_sha='a'*40,parent_attempt='c'*32,parent_sha256=sha256(old['parent'].read()).hexdigest(),
        native_sha256=sha256(native.payload).hexdigest(),native_logical_sha256=digest(native.value),manifest_digest=digest(native.value['manifest']),
        source_id='synthetic-source-01',page_key='synthetic-page',native_file_id='synthetic-native-root',history_present=recovery.HISTORY in native.value,
        registry_before_sha256=digest(before),registry_after_sha256=digest(after),financial_sha256='d'*64,financial_metadata_sha256='e'*64,ui_sha256='f'*64,source_binding_digest='b'*64,peer_sha256='1'*64,review_binding_digest='2'*64)
    record['evidence_reference']=digest(record)
    def observe():
        recovery.registry_proof(after,record)
        return {k:record[k]for k in (*recovery.OBS,'registry_after_sha256')}
    return dict(record=record,native=native,parent=old['parent'],binding=old['binding'],observe=observe,guard=Mock(),apply=True,operator=dict(run_id=456,sha='b'*40,attempt=1)),after

def test_preview_archive_release_and_delivered_readback_have_no_business_replay():
    k,registry=fixture();transport=k['native'].transport;root=deepcopy(k['native'].value);raw=k['parent'].read();fence=deepcopy(registry);writes=k['parent'].writes
    answer=recovery.reconcile(**{**k,'apply':False});assert answer['parent_write_requests']==answer['native_archive_write_requests']==0
    assert k['parent'].read()==raw and k['native'].value==root
    answer=recovery.reconcile(**k);assert answer['parent_write_requests']==answer['native_archive_write_requests']==1
    assert answer['financial_write_requests']==answer['registry_write_requests']==0 and answer['unknown_AI_fence_preserved']
    assert registry==fence and k['parent'].writes==writes+1
    after=ProductionLedger(k['parent'],k['binding']).value;before=deepcopy(after);before['generation']-=1
    before['sources']['receipts'].update(phase='pending',attempt='c'*32,error='source_execution_failed')
    from app.receipt_reimport_production import encoded
    assert encoded(before)==raw
    saved=deepcopy(k['native'].value);calls=transport.writes
    answer=recovery.reconcile(**k)
    assert answer['native_archive_write_requests']==answer['parent_write_requests']==0
    assert k['native'].value==saved and transport.writes==calls and registry==fence

@pytest.mark.parametrize('change',['result','unit','other_page','generation','privacy'])
def test_registry_reconstruction_never_excludes_extra_differences(change):
    k,registry=fixture();page=registry['pages']['synthetic-page']
    if change=='result':page['analysis']={'unverified_result':True}
    elif change=='unit':page['units']['unexpected']={}
    elif change=='other_page':
        registry['pages']['other']=deepcopy(page);registry['pages']['other']['page']['source']['source_file_id']='synthetic-other-source'
    elif change=='generation':registry['generation']+=1
    else:page['page']['privacy']='changed'
    record=k['record'];record['registry_after_sha256']=digest(registry);record['evidence_reference']=digest({k:v for k,v in record.items()if k!='evidence_reference'})
    raw=k['parent'].read();root=deepcopy(k['native'].value)
    with pytest.raises(StateError):recovery.reconcile(**k)
    assert k['parent'].read()==raw and k['native'].value==root

@pytest.mark.parametrize('delivered',[False,True])
def test_archive_then_unknown_parent_response_is_readback_not_archive_replay(delivered):
    k,registry=fixture();transport=k['native'].transport;write=k['parent'].write
    def lost(value):
        if delivered:write(value)
        raise TimeoutError('synthetic')
    k['parent'].write=lost
    with pytest.raises(TimeoutError):recovery.reconcile(**k)
    saved=deepcopy(k['native'].value);calls=transport.writes
    k['parent'].write=write
    answer=recovery.reconcile(**k)
    assert answer['native_archive_write_requests']==0 and answer['parent_write_requests']==(0 if delivered else 1)
    assert k['native'].value==saved and transport.writes==calls and registry['pages']['synthetic-page']['status']=='analysis_started'

def test_competing_guard_stops_before_any_write():
    k,_=fixture();root=deepcopy(k['native'].value);raw=k['parent'].read();k['guard'].side_effect=StateError('synthetic competitor')
    with pytest.raises(StateError):recovery.reconcile(**k)
    assert k['native'].value==root and k['parent'].read()==raw


@pytest.mark.parametrize('kind',['medical','payroll','unknown','human_medical','sensitive','incomplete'])
def test_analysis_reconciliation_cannot_adopt_a_non_general_original(kind):
    k,registry=fixture();page=registry['pages']['synthetic-page']['page']
    if kind in {'medical','payroll','unknown'}:page['automatic_classification']=kind
    elif kind=='human_medical':page['human_page_kind']='medical'
    elif kind=='sensitive':page['clearly_sensitive']=True
    else:page['observation_complete']=False
    old=deepcopy(registry);old['pages']['synthetic-page']['status']='observed';old['generation']-=1
    record=k['record'];record['registry_before_sha256']=digest(old);record['registry_after_sha256']=digest(registry);record['evidence_reference']=digest({k:v for k,v in record.items()if k!='evidence_reference'})
    root=deepcopy(k['native'].value);raw=k['parent'].read()
    with pytest.raises(StateError):recovery.reconcile(**k)
    assert k['native'].value==root and k['parent'].read()==raw
