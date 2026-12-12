"""Whole-original privacy is required before reserving or sending any page."""
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock
import pytest
from app.drive_run_state import StateError
from app.pdf_intake_runner import whole_source_ai,PageIntake
from app.pdf_intake_registry import RegistryStore
from test_pdf_intake_registry import Memory
from test_pdf_intake_authority import RAW,page

def setup():
    store=RegistryStore(Memory(),'anchor');keys=[store.register(page(n,classification='normal'))for n in (1,2,3)]
    return store,keys

@pytest.mark.parametrize('change',['medical','payroll','unknown','incomplete','sensitive','human_kind','changed','missing','other_started'])
def test_one_safe_page_does_not_authorize_mixed_or_unknown_original(change):
    store,keys=setup();before=store.load();value=deepcopy(before);r=value['pages'][keys[2]]
    if change in {'medical','payroll','unknown'}:r['page']['automatic_classification']=change
    if change=='incomplete':r['page']['observation_complete']=False
    if change=='sensitive':r['page']['clearly_sensitive']=True
    if change=='human_kind':r['page']['human_page_kind']='medical'
    if change=='changed':r['status']='privacy_observation_changed'
    if change=='missing':value['pages'].pop(keys[2])
    if change=='other_started':r['status']='analysis_started'
    # Deliberately keep the old privacy identity: no second observation may
    # silently turn this into permission or mint a replacement page.
    reader=SimpleNamespace(load=lambda:deepcopy(value))
    with pytest.raises(StateError,match='whole_source_privacy_held'):whole_source_ai(reader,value['pages'][keys[0]]['page'])
    assert store.load()==before

def test_only_exact_own_ai_reservation_is_allowed_and_other_source_is_independent():
    store,keys=setup();value=store.load();value['pages'][keys[0]]['status']='analysis_started';own=deepcopy(value['pages'][keys[0]])
    reader=SimpleNamespace(load=lambda:deepcopy(value));p=own['page']
    with pytest.raises(StateError):whole_source_ai(reader,p)
    whole_source_ai(reader,p,reservation=(keys[0],own))
    changed=deepcopy(own);changed['analysis']['payload_hash']='a'*64
    with pytest.raises(StateError):whole_source_ai(reader,p,reservation=(keys[0],changed))
    foreign=page(1,classification='medical',source_id='another-synthetic-original');value['pages']['foreign']=dict(page=foreign,status='observed')
    whole_source_ai(reader,p,reservation=(keys[0],own))

def test_unknown_other_page_stops_real_analyze_before_reservation_factory_or_source():
    store,keys=setup();value=store.load()
    # Source safety restriction, not a new privacy observation/identity.
    value['pages'][keys[2]]['status']='privacy_observation_changed';value['generation']+=1;store.save(value)
    factory=Mock(side_effect=AssertionError('no external parser'));source=Mock(side_effect=AssertionError('no source bytes'))
    runner=PageIntake(store,source,object(),object(),factory);before=store.io.raw,store.io.tag,store.io.writes
    with pytest.raises(StateError,match='whole_source_privacy_held'):runner.analyze(keys[0])
    assert (store.io.raw,store.io.tag,store.io.writes)==before and not factory.called and not source.called
