"""Strict zero-effect parent release; no financial, registry, AI or UI writer."""
import base64
from copy import deepcopy
from hashlib import sha256
from types import SimpleNamespace
import pytest
from app import receipt_pdf_analysis_recovery as r
from app.page_receipt_model import digest
from app.drive_run_state import StateError
from app.production_ledger import initial_ledger,ProductionLedger
from app.receipt_reimport_production import encoded
from test_receipt_pdf_analysis_recovery import fixture as analysis_fixture


def fixture():
    k,registry=analysis_fixture();native=k['native']
    value=deepcopy(native.value);value['receipt_hosted_v1']=dict(schema='receipt_hosted_v1',enabled=True,
        financial_write_enabled=True,records={},requests={},stopped=False)
    native.value=value;native.payload=encoded(value);native.transport.payload=native.payload
    record=k['record'];record.update(schema=r.ZERO,native_sha256=sha256(native.payload).hexdigest(),native_logical_sha256=digest(value),
        registry_before_sha256=digest(registry),source_ids=[record['source_id']],case_count=1,confirmed_no_business_effects=True,
        initial_parent_exact_b64=base64.b64encode(initial_ledger(k['binding'])).decode(),failure_evidence_sha256='3'*64)
    record.pop('source_id');record.pop('page_key');record['evidence_reference']=digest({k:v for k,v in record.items()if k!='evidence_reference'})
    def observe():
        r.registry_proof(registry,record)
        return {key:record[key]for key in (*r.OBS,'registry_after_sha256')}
    k['observe']=observe
    return k,registry


def test_zero_effect_archive_release_keeps_every_old_UNKNOWN_and_all_normal_permissions():
    k,registry=fixture();old=deepcopy(k['native'].value);raw=k['parent'].read();fence=deepcopy(registry)
    assert r.reconcile(**{**k,'apply':False})['parent_write_requests']==0
    result=r.reconcile(**k)
    assert result['parent_write_requests']==result['native_archive_write_requests']==1
    assert result['financial_write_requests']==result['registry_write_requests']==0
    assert registry==fence and registry['pages']['synthetic-page']['status']=='analysis_started'
    assert all(k['native'].value[key]==value for key,value in old.items())
    saved=k['native'].value[r.HISTORY][k['record']['evidence_reference']]
    assert saved['schema']==r.ZERO and base64.b64decode(saved['original_parent_exact_b64'])==raw
    assert saved['financial_write_reached']is saved['automatic_resume']is False
    after=ProductionLedger(k['parent'],k['binding']).value
    assert after['sources']['receipts']['phase']=='ready'and not after['sources']['receipts']['attempt']
    assert r.reconcile(**k)['parent_write_requests']==0
    assert registry==fence


def test_zero_effect_operator_keeps_registered_kind_configuration_passive_and_exact():
    from app.receipt_intake_application import KEY
    info={KEY:dict(schema='registered-intake-kind-v1',approval_reference='synthetic-prior-approval'),
          'review_current_inbox_confirmation':{'saved':True},'review_shared_sources':{'saved':True}}
    before=deepcopy(info)
    r.passive_configuration(info,{'schema':r.ZERO})
    assert info==before
    for forbidden in ['review_only_plan','review_manual_posting','review_pdf_posting','review_intake_application']:
        with pytest.raises(StateError):r.passive_configuration(dict(info,**{forbidden:{}}),{'schema':r.ZERO})
    with pytest.raises(StateError):r.passive_configuration(info,{'schema':r.SCHEMA})


@pytest.mark.parametrize('change',['financial','ui','registry','source','peer','parent','native','decision','extra_source','case_count'])
def test_changed_evidence_never_releases_parent_or_archives(change):
    k,registry=fixture();record=k['record'];original_observe=k['observe']
    if change in {'financial','ui','source','peer'}:
        key={'financial':'financial_sha256','ui':'ui_sha256','source':'source_binding_digest','peer':'peer_sha256'}[change]
        def changed():
            value=original_observe();value[key]='0'*64;return value
        k['observe']=changed
    elif change=='registry':registry['pages']['synthetic-page']['status']='observed'
    elif change=='parent':ProductionLedger(k['parent'],k['binding']).begin('bank','d'*32)
    elif change=='native':k['native'].payload+=b' '
    elif change=='decision':record['confirmed_no_business_effects']=False
    elif change=='extra_source':record['source_ids'].append('synthetic-unobserved-source')
    else:record['case_count']=0
    if change in {'decision','extra_source','case_count'}:record['evidence_reference']=digest({k:v for k,v in record.items()if k!='evidence_reference'})
    raw=k['parent'].read();old=deepcopy(k['native'].value);writes=k['parent'].writes
    with pytest.raises(StateError):r.reconcile(**k)
    assert k['parent'].read()==raw and k['parent'].writes==writes and k['native'].value==old


@pytest.mark.parametrize('fault',['stop','AI_started','registered_request','financial_unknown','privacy','medical','payroll','human_medical','incomplete','privacy_changed'])
def test_even_an_approved_digest_cannot_clear_native_busy_or_financial_UNKNOWN(fault):
    k,registry=fixture();native=k['native'];record=k['record'];state=native.value['receipt_hosted_v1']
    if fault=='stop':state['stopped']=True
    elif fault=='AI_started':
        state['records']['synthetic-busy-source']=dict(state='ai_started',source=dict(source_id='synthetic-busy-source',
            version='1',sha256='a'*64,mime_type='image/png',classification='normal',transaction_kind='purchase'))
    elif fault=='registered_request':state['requests']['00000000-0000-4000-8000-000000000001']=dict(state='started',source_id='absent',snapshot_digest='a'*64)
    elif fault=='financial_unknown':registry['pages']['synthetic-page']['units']['synthetic-unit']=dict(intent=dict(status='started'))
    elif fault=='privacy':registry['pages']['synthetic-page']['page']['clearly_sensitive']=True
    elif fault in {'medical','payroll'}:registry['pages']['synthetic-page']['page']['automatic_classification']=fault
    elif fault=='human_medical':registry['pages']['synthetic-page']['page']['human_page_kind']='medical'
    elif fault=='incomplete':registry['pages']['synthetic-page']['page']['observation_complete']=False
    else:registry['pages']['synthetic-page']['status']='privacy_observation_changed'
    native.payload=encoded(native.value);native.transport.payload=native.payload
    record.update(native_sha256=sha256(native.payload).hexdigest(),native_logical_sha256=digest(native.value),
        registry_before_sha256=digest(registry),registry_after_sha256=digest(registry))
    record['evidence_reference']=digest({k:v for k,v in record.items()if k!='evidence_reference'})
    raw=k['parent'].read();old=deepcopy(native.value)
    with pytest.raises(StateError):r.reconcile(**k)
    assert k['parent'].read()==raw and native.value==old


def test_all_failed_sources_are_bound_and_preserve_each_existing_reservation():
    k,registry=fixture();record=k['record'];sid='synthetic-second-original'
    for key,page in list(registry['pages'].items()):
        other=deepcopy(page);other['page']['source']['source_file_id']=sid;registry['pages'][key+'-other']=other
    record['source_ids'].append(sid);record['registry_before_sha256']=record['registry_after_sha256']=digest(registry)
    record['evidence_reference']=digest({k:v for k,v in record.items()if k!='evidence_reference'})
    before=deepcopy(registry);assert r.reconcile(**k)['parent_write_requests']==1
    assert registry==before and sum(p['status']=='analysis_started'for p in registry['pages'].values())==2


def test_changed_parent_counts_cannot_be_called_a_zero_effect_failure():
    k,_=fixture();value=ProductionLedger(k['parent'],k['binding']).value
    value['sources']['receipts']['counts']['written']=1;k['parent'].payload=encoded(value)
    record=k['record'];record['parent_sha256']=sha256(k['parent'].read()).hexdigest()
    record['evidence_reference']=digest({k:v for k,v in record.items()if k!='evidence_reference'})
    root=deepcopy(k['native'].value);raw=k['parent'].read()
    with pytest.raises(StateError):r.reconcile(**k)
    assert k['native'].value==root and k['parent'].read()==raw


@pytest.mark.parametrize('delivered',[False,True])
def test_unknown_parent_reply_is_exact_readback_and_never_repeats_archive(delivered):
    k,registry=fixture();transport=k['native'].transport;write=k['parent'].write
    def lost(value):
        if delivered:write(value)
        raise TimeoutError('synthetic reply loss')
    k['parent'].write=lost
    with pytest.raises(TimeoutError):r.reconcile(**k)
    root=deepcopy(k['native'].value);calls=transport.writes;k['parent'].write=write
    result=r.reconcile(**k)
    assert result['native_archive_write_requests']==0 and result['parent_write_requests']==(0 if delivered else 1)
    assert k['native'].value==root and transport.writes==calls and registry['pages']['synthetic-page']['status']=='analysis_started'
