from copy import deepcopy
import pytest
from app.drive_run_state import StateError
from app.receipt_saved_unit_source import eligible,authorize
from app.pdf_intake_runner import whole_source_ai
from app.pdf_intake_authority import page_key
from test_pdf_intake_runner import rig
from test_pdf_intake_authority import page

def registry():
    runner,key,uid,db=rig(item_count=2)
    source=runner.store.load()['pages'][key]['page']['source']
    for number in (1,3):runner.store.register(page(number,'normal',source['source_file_id']))
    value=runner.store.load();own=value['pages'][key]
    own['status']='units_observed';own['analysis']=dict(manifest=deepcopy(own['units'][uid]['candidate']['manifest']),payload_hash='b'*64)
    other=next(k for k,r in value['pages'].items()if r['page']['page_number']==1)
    value['pages'][other]['status']='analysis_started';value['generation']+=1;runner.store.save(value)
    return runner,key,uid,db,other

def test_saved_unit_source_boundary_leaves_ai_reservation_and_ai_denial_unchanged():
    runner,key,uid,db,other=registry();before=deepcopy(runner.store.load());own=before['pages'][key]
    assert eligible(before,uid)
    authorize(runner.store,own['page'],uid)
    assert runner.store.load()==before and not db.writes
    with pytest.raises(StateError,match='whole_source_privacy_held'):whole_source_ai(runner.store,own['page'])
    with pytest.raises(StateError,match='analysis_unknown_no_retry'):runner.analyze(other)
    assert runner.store.load()==before

@pytest.mark.parametrize('fault',['own_unknown','missing_analysis','payload_hash','manifest','missing_page','privacy','medical',
    'sensitive','source_changed','unknown_with_results','financial_pending','legacy','posting','confirmation','grant'])
def test_incomplete_privacy_ownership_or_financial_evidence_never_authorizes_saved_posting(fault):
    runner,key,uid,db,other=registry();value=runner.store.load();own=value['pages'][key];unit=own['units'][uid]
    if fault=='own_unknown':own['status']='analysis_started'
    elif fault=='missing_analysis':own['analysis']={}
    elif fault=='payload_hash':own['analysis']['payload_hash']=''
    elif fault=='manifest':own['analysis']['manifest']['page_key']='0'*64
    elif fault=='missing_page':value['pages'].pop(other)
    elif fault=='privacy':value['pages'][other]['page']['observation_complete']=False
    elif fault=='medical':value['pages'][other]['page']['automatic_classification']='medical'
    elif fault=='sensitive':value['pages'][other]['page']['clearly_sensitive']=True
    elif fault=='source_changed':value['pages'][other]['page']['source']['source_content_hash']='0'*64
    elif fault=='unknown_with_results':value['pages'][other]['analysis']=deepcopy(own['analysis'])
    elif fault=='financial_pending':unit['intent']=dict(status='claimed',request_id='different')
    elif fault=='legacy':unit['candidate']['ui_projected']=True
    elif fault=='posting':unit['candidate']['posting']=dict(previous=True)
    elif fault=='confirmation':unit['candidate']['confirmation_journal']=dict(previous=True)
    else:unit['posting_authority']=dict(previous=True)
    assert not eligible(value,uid) and not db.writes

def test_only_an_exact_typed_executors_own_claim_can_be_observed_during_write():
    runner,key,uid,db,other=registry();value=runner.store.load();intent=dict(status='claimed',request_id='own-bound-request')
    value['pages'][key]['units'][uid]['intent']=intent
    assert not eligible(value,uid)
    assert eligible(value,uid,allowed_intent=deepcopy(intent))
    assert not eligible(value,uid,allowed_intent=dict(intent,request_id='other'))

def test_actual_owner_writer_completes_known_page_without_resending_other_page_or_archiving(monkeypatch):
    from test_receipt_normal_candidate import execution_rig
    from app.receipt_normal_candidate import complete
    runtime,bridge,entry,service,db,accounting,ai,parent,runner=execution_rig(monkeypatch)
    value=service.store.load();key=next(k for k,r in value['pages'].items()if r['units']);own=value['pages'][key];uid=next(iter(own['units']))
    own['status']='units_observed';own['analysis']=dict(manifest=deepcopy(own['units'][uid]['candidate']['manifest']),payload_hash='b'*64)
    other=next(k for k,r in value['pages'].items()if not r['units']);value['pages'][other]['status']='analysis_started'
    unknown=deepcopy(value['pages'][other]);value['generation']+=1;service.store.save(value)
    assert eligible(service.store.load(),uid)
    before=deepcopy((service.store.load(),db.data,runtime.owner.store.value,bridge.state,parent.value))
    preview=complete(runtime,runner,entry['request_id'],apply=False)
    assert preview['status']=='ready_to_write'
    assert (service.store.load(),db.data,runtime.owner.store.value,bridge.state,parent.value)==before
    answer=complete(runtime,runner,entry['request_id'],apply=True)
    assert answer['state']=='記帳済み' and len(db.writes)==3 and len(db.data['支出明細'])==4
    assert service.store.load()['pages'][other]==unknown and service.store.load()['pages'][other]['status']=='analysis_started'
    assert ai.analyze_receipt.call_count==accounting.calls==0 and parent.value==before[-1]
    with pytest.raises(StateError):runner.analyze(other)
    assert len(db.writes)==3  # No AI retry, new UUID, source operation or second posting.
