"""Actual native stores + unchanged source verifier, completely synthetic IO."""
from copy import deepcopy

import pytest

from app.drive_run_state import StateError
from app.page_receipt_model import digest
from app.receipt_native_source_observer import CurrentNativeSource,verify_current_native
from app.receipt_purpose_owner import make_pdf_case
from test_receipt_pdf_review import setup_pdf
from test_receipt_shared_sources import fixture,ACTOR
from test_shared_original_script_boundary import owned_rig


def rig(monkeypatch):
    runtime,transport,ai,port,accounting,args,parent,pdf,entry,db,metadata=setup_pdf(monkeypatch,'pdf_metadata')
    raw=pdf.store.load()['pages'][entry['native_ref']['key']]['page']['source']
    bound,plan,_,_,owner,reader,identities=fixture(native_source=raw,native_ref=entry['native_ref'])
    actor=metadata['owners'][0]['emailAddress']
    plan['actor_email']=actor
    for binding in plan['bindings']:
        for permission in binding['metadata']['permissions']:
            if permission['emailAddress']==ACTOR:permission['emailAddress']=actor
    plan['digest']=digest({k:v for k,v in plan.items() if k!='digest'})
    bound.actor_email=actor;bound.expected_digest=plan['digest']
    identities.return_value=dict(actor_email=actor,service_account_email=bound.service_account_email)
    bound._plan()
    return runtime,pdf,entry,db,ai,accounting,bound,plan,owner,reader,identities


def revise_page(pdf,entry):
    from app.pdf_intake_authority import review_identity
    value=pdf.store.load();page=value['pages'][entry['native_ref']['key']]['page']
    page['human_page_kind']='general_receipt';page['authority_revision']+=1
    page['review_identity']=review_identity(page);value['generation']+=1;pdf.store.save(value)


@pytest.mark.parametrize('capacity',[40,100])
def test_accounting_witness_keeps_exact_frozen_capacity_after_receiver_expands(monkeypatch,capacity):
    runtime,_,ai,_,accounting,_,_,pdf,old,db,_=setup_pdf(monkeypatch,'pdf_accounting',item_count=42,classification='normal')
    pdf.item_capacity=capacity;pdf.read_categories=db.categories
    entry=make_pdf_case(pdf,'pdf_accounting',old['native_ref']['key'])
    before=deepcopy((pdf.store.load(),runtime.owner.store.value,db.data,entry))
    pdf.item_capacity=100
    explicit=CurrentNativeSource(entry,runtime.purpose_services)
    factory=CurrentNativeSource.from_native_ref('pdf_accounting',entry['native_ref'],runtime.purpose_services)
    assert explicit.read()['native_ref']==factory.read()['native_ref']==entry['native_ref']
    assert explicit._item_capacity==factory._item_capacity==capacity
    assert (pdf.store.load(),runtime.owner.store.value,db.data,entry)==before
    assert not db.writes and accounting.calls==ai.analyze_receipt.call_count==0


def test_fixed_original_and_current_native_are_observed_without_any_authority_or_side_effect(monkeypatch):
    runtime,pdf,entry,db,ai,accounting,bound,plan,owner,reader,_=rig(monkeypatch)
    before=deepcopy((pdf.store.load(),runtime.owner.store.value,db.data,plan))
    witness=CurrentNativeSource(entry,runtime.purpose_services)
    result=verify_current_native(bound,witness)
    assert result['source']==entry['source'] and result['native_ref']==entry['native_ref']
    assert not any(result[k] for k in ('ai_authority','financial_authority','source_action_authority'))
    assert owner.call_count==reader.call_count==2
    assert (pdf.store.load(),runtime.owner.store.value,db.data,plan)==before
    assert len(db.writes)==accounting.calls==ai.analyze_receipt.call_count==0


def test_legitimate_native_revision_does_not_rewrite_or_reapply_the_migration_snapshot(monkeypatch):
    runtime,pdf,old,db,ai,accounting,bound,plan,owner,reader,_=rig(monkeypatch)
    admitted=deepcopy(plan);revise_page(pdf,old)
    current=make_pdf_case(pdf,'pdf_metadata',old['native_ref']['key'])
    assert current['native_ref']['key']==old['native_ref']['key']
    assert current['native_ref']['snapshot_digest']!=old['native_ref']['snapshot_digest']
    with pytest.raises(StateError):bound.verify(current['native_ref'],pdf.store.load()['pages'][current['native_ref']['key']]['page']['source'])
    assert owner.call_count==reader.call_count==0  # Existing migration guard remains.
    before=deepcopy(pdf.store.load())
    result=verify_current_native(bound,CurrentNativeSource.from_native_ref('pdf_metadata',current['native_ref'],runtime.purpose_services))
    assert result['native_ref']==current['native_ref']
    assert result['source_binding_native_ref']==old['native_ref']
    assert result['source']==old['source'] and result['financial_authority'] is False
    assert plan==admitted and pdf.store.load()==before and not db.writes


@pytest.mark.parametrize('change',['snapshot','key','namespace','dictionary','actor','stage'])
def test_untrusted_native_claim_or_wrong_runtime_is_denied_before_provider_metadata(monkeypatch,change):
    runtime,pdf,entry,_,_,_,bound,plan,owner,reader,_=rig(monkeypatch)
    ref=deepcopy(entry['native_ref'])
    if change=='snapshot':ref['snapshot_digest']='0'*64
    if change=='key':ref['key']='arbitrary-other-native-key'
    if change=='namespace':ref['namespace']='receipt_confirmation'
    if change=='actor':pdf.config['owner_digest']=digest('other-actor@synthetic.invalid')
    if change=='stage':bound.stage_enabled=True
    with pytest.raises(StateError):
        witness=entry if change=='dictionary' else CurrentNativeSource.from_native_ref('pdf_metadata',ref,runtime.purpose_services)
        verify_current_native(bound,witness)
    assert owner.call_count==reader.call_count==0


@pytest.mark.parametrize('change',['owner','version','hash','sa_role','public','identity'])
def test_current_native_never_waives_exact_original_permissions_or_identity(monkeypatch,change):
    runtime,_,entry,_,_,_,bound,_,owner,reader,identities=rig(monkeypatch)
    witness=CurrentNativeSource(entry,runtime.purpose_services)
    if change=='identity':identities.return_value['actor_email']='other@synthetic.invalid'
    else:
        value=deepcopy(owner.side_effect(entry['source']['source_id']))
        if change=='owner':value['owners'][0]['emailAddress']='other-owner@synthetic.invalid'
        if change=='version':value['version']='18'
        if change=='hash':value['sha256Checksum']='0'*64
        if change=='sa_role':next(p for p in value['permissions'] if p['emailAddress']==bound.service_account_email)['role']='reader'
        if change=='public':value['permissions'].append(dict(type='anyone',role='reader'))
        owner.side_effect=lambda _:deepcopy(value)
    with pytest.raises(StateError):verify_current_native(bound,witness)


def test_native_revision_during_independent_source_read_fails_closed(monkeypatch):
    runtime,pdf,entry,_,_,_,bound,_,owner,_,_=rig(monkeypatch)
    witness=CurrentNativeSource(entry,runtime.purpose_services);original=owner.side_effect
    def race(sid):
        result=original(sid);revise_page(pdf,entry);return result
    owner.side_effect=race
    with pytest.raises(StateError):verify_current_native(bound,witness)


@pytest.mark.parametrize('kind',['medical','intake'])
def test_owned_native_manual_source_preserves_old_version_inputs_and_medical_privacy(monkeypatch,kind):
    runtime,_,ai,_,accounting,_,parent,service,entry,key,bound=owned_rig(monkeypatch,kind)
    before=deepcopy((runtime.owner.store.value,service.db.rows,parent.value))
    old_version=service.items[key]['source']['version']
    result=verify_current_native(bound,CurrentNativeSource(entry,runtime.purpose_services))
    assert old_version=='1' and result['source']['version']=='17'
    assert result['source']['classification']==('medical' if kind=='medical' else 'unknown')
    assert not any(result[k] for k in ('financial_authority','ai_authority','source_action_authority'))
    assert (runtime.owner.store.value,service.db.rows,parent.value)==before
    assert accounting.calls==ai.analyze_receipt.call_count==service.db.writes==0


def test_foreign_fixed_source_is_not_promoted_into_the_owned_medical_path(monkeypatch):
    from app.receipt_confirmation import review_id
    runtime,_,_,_,_,_,_,service,_,_,_=owned_rig(monkeypatch,'medical')
    source=dict(source_id='synthetic-source-0',version='2',sha256='a'*64,mime_type='application/pdf',classification='unknown')
    service.observe_medical(source,'synthetic-original-folder')
    key=review_id('medical',source)
    ref=dict(namespace='receipt_confirmation',key=key,snapshot_digest=digest(service.items[key]))
    foreign,_,_,_,owner,reader,_=fixture(native_source=source,native_ref=ref)
    witness=CurrentNativeSource.from_native_ref('medical',ref,runtime.purpose_services)
    with pytest.raises(StateError):verify_current_native(foreign,witness)
    assert owner.call_count==reader.call_count==0
