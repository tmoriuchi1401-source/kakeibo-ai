from copy import deepcopy
from hashlib import sha256
import json
from types import SimpleNamespace
import pytest
from app.drive_run_state import StateError
from app.gemini_probe import synthetic_image
from app.page_receipt_ai import GeminiPageReceipts,fresh_render_proof
from app.page_receipt_model import SourceRef,PageUnit,stable_page
from app.pdf_intake_registry import RegistryStore
from app.pdf_analysis_checkpoint import Checkpoint,KEY,close_known_failure
from test_pdf_intake_registry import Memory

def rig():
    payload=synthetic_image();fingerprint=sha256(payload).hexdigest()
    source=SourceRef(source_file_id='syntheticPageSource01',source_content_hash=fingerprint,page_count=1,source_kind='pdf')
    page=PageUnit(source=source,page_number=1,stable_page_identity=stable_page(source,1),
        automatic_classification='normal',automatic_reason='normal_receipt_evidence',observation_complete=True,
        extraction_status='extracted',observation_render_hash=fingerprint,review_identity='0'*64,authority_revision=1)
    from app.pdf_intake_authority import review_identity
    page=page.model_copy(update=dict(review_identity=review_identity(page.model_dump())))
    value=dict(receipts=[dict(bbox=[0,0,1000,1000],item_boxes=[],receipt=dict(date='2000-01-02',total=300,
        items=[dict(name='TEST',amount=300,major_category='食費',minor_category='食料品')]))],
        separation_complete=True,mixed_page_kind_suspected=False,cross_page_continuation_suspected=False)
    store=RegistryStore(Memory(),'anchor');key=store.register(page.model_dump());events=[]
    def client(**kwargs):events.append('send');return SimpleNamespace(output_text=json.dumps(value))
    def permit(p,image):
        events.append('gate');assert p==page and image==payload
        return dict(payload_sha256=fingerprint)
    def analyzer(send=client,model='synthetic'):
        record=store.load()['pages'][key]
        ai=GeminiPageReceipts(SimpleNamespace(interactions=SimpleNamespace(create=send)),model,permit,retry_reads=True)
        ai.checkpoint=Checkpoint(store,key,record)
        return ai
    def run(ai,categories=None):
        return ai.analyze(page,payload,categories or [('食費','食料品')],expected_payload_sha256=fingerprint,
            render_proof=fresh_render_proof(page,payload,1,1,payload))
    return store,key,events,analyzer,run

def test_first_return_survives_process_death_and_only_second_is_sent():
    store,key,events,analyzer,run=rig();ai=analyzer();receive=ai.checkpoint.received
    def crash(index,reading):receive(index,reading);raise KeyboardInterrupt()
    ai.checkpoint.received=crash
    with pytest.raises(KeyboardInterrupt):run(ai)
    record=store.load()['pages'][key]
    assert record['status']=='analysis_checkpointed' and len(record[KEY]['readings'])==1
    assert record[KEY]['readings'][0]['receipts'][0]['receipt']['items'][0]['quantity']is None
    later=analyzer();readings,proof=run(later)
    assert len(readings)==2 and later.calls==later.responses==1 and later.cached_responses==1
    assert events==['gate','send','gate','gate','send']
    assert store.load()['pages'][key]['status']=='analysis_checkpointed'

def test_both_returned_readings_rebuild_without_another_api_call():
    store,key,events,analyzer,run=rig();expected=run(analyzer())[0];before=store.payload
    later=analyzer(lambda **_:pytest.fail('cached results must not send'))
    assert run(later)[0]==expected and later.calls==later.responses==0 and later.cached_responses==2
    assert store.payload==before and events.count('send')==2

def test_unanswered_second_call_retains_first_but_never_resends():
    store,key,events,analyzer,run=rig();calls=0
    def send(**kwargs):
        nonlocal calls
        calls+=1
        if calls==2:raise TimeoutError()
        return SimpleNamespace(output_text=json.dumps(dict(receipts=[dict(bbox=[0,0,1000,1000],item_boxes=[],receipt=dict(date='2000-01-02',total=300,items=[dict(name='TEST',amount=300,major_category='食費',minor_category='食料品')]))],separation_complete=True,mixed_page_kind_suspected=False,cross_page_continuation_suspected=False)))
    with pytest.raises(TimeoutError):run(analyzer(send))
    record=store.load()['pages'][key]
    assert record['status']=='analysis_started' and record[KEY]['pending']==1 and len(record[KEY]['readings'])==1
    before=store.payload
    with pytest.raises(StateError):run(analyzer(lambda **_:pytest.fail('UNKNOWN must not resend')))
    assert store.payload==before and calls==2

@pytest.mark.parametrize('change',['model','categories'])
def test_changed_model_or_categories_cannot_reuse_or_resend(change):
    store,key,events,analyzer,run=rig();run(analyzer());before=store.payload
    ai=analyzer(model='changed' if change=='model' else 'synthetic')
    with pytest.raises(StateError):run(ai,[('新規','カテゴリ')] if change=='categories' else None)
    assert store.payload==before and events.count('send')==2

def test_known_503_uses_durable_backoff_then_reuses_first_reading():
    from test_gemini_read_retry import error
    from app.pdf_analysis_outcomes import finish,validate,due
    store,key,events,analyzer,run=rig();initial=analyzer();client=initial.client.interactions.create;calls=0
    def send(**kwargs):
        nonlocal calls
        calls+=1
        if calls==2:raise error()
        return client(**kwargs)
    initial.client.interactions.create=send
    with pytest.raises(Exception):run(initial)
    assert initial.calls==2 and initial.responses==1  # No immediate SDK resend.
    report=dict(status='analysis_failed',gemini_calls=initial.calls,gemini_responses=initial.responses,analysis_diagnostic=initial.last_diagnostic)
    completed=close_known_failure(finish(initial.checkpoint.record,report,10000))
    validate(completed);initial.checkpoint.save(completed)
    record=store.load()['pages'][key]
    assert record['status']=='analysis_failed' and record[KEY]['pending']is None and len(record[KEY]['readings'])==1
    assert not due(record,10000) and due(record,record['analysis_retry']['retry_after'])
    later=analyzer();assert len(run(later)[0])==2 and later.calls==1 and later.cached_responses==1

def test_cache_write_failure_preserves_unknown_reservation():
    store,key,events,analyzer,run=rig();ai=analyzer()
    def fail(*_):raise ConnectionError()
    ai.checkpoint.received=fail
    with pytest.raises(ConnectionError):run(ai)
    record=store.load()['pages'][key]
    assert record['status']=='analysis_started' and record[KEY]['pending']==0 and record[KEY]['readings']==[]

def test_cached_segmentation_failure_is_a_closed_review_without_a_wire_call():
    from app.pdf_analysis_outcomes import finish,validate
    store,key,events,analyzer,run=rig();ai=analyzer();run(ai)
    report=dict(status='receipt_segmentation_review',gemini_calls=0,gemini_responses=0,gemini_cached_responses=2,
        segmentation_policy_version=3,reason_codes=['item_outside_receipt'])
    completed=close_known_failure(finish(ai.checkpoint.record,report,10000))
    validate(completed);ai.checkpoint.save(completed)
    assert store.load()['pages'][key]['status']=='analysis_review'

def test_changed_registry_preimage_and_insufficient_room_stop_before_send(monkeypatch):
    import app.pdf_analysis_checkpoint as checkpoint
    store,key,events,analyzer,run=rig();ai=analyzer()
    monkeypatch.setattr(checkpoint,'MAX_BYTES',len(store.payload)+100)
    with pytest.raises(StateError):run(ai)
    assert events==['gate'] and store.load()['pages'][key]['status']=='observed'
    monkeypatch.undo();ai=analyzer();current=store.load();current['generation']+=1
    current['pages'][key]['status']='changed';store.save(current)
    with pytest.raises(StateError):run(ai)
    assert events==['gate','gate'] and store.load()['pages'][key]['status']=='changed'

def test_real_page_intake_reuses_checkpoint_after_local_failure_and_compacts_final_units(monkeypatch):
    from app.pdf_intake_runner import PageIntake
    from app.page_receipt_model import PageUnit,build_receipt_units
    from app.general_receipt_completion import drafts_for_page
    from app.receipt_item_review import prepare
    from test_pdf_intake_runner import DB,CATEGORIES
    store,key,events,analyzer,run=rig();ai=analyzer();calls=[]
    # The production PageIntake supplies its own permission callback and binds
    # its own durable checkpoint; only rendering/local OCR are isolated here.
    def factory(permission):
        result=analyzer();result.permission=permission;return result
    runner=PageIntake(store,lambda _:b'local synthetic source',DB(),None,factory)
    runner.gate=lambda:SimpleNamespace(authorize=lambda *_:None)
    monkeypatch.setattr('app.page_receipt_ai.authorize_payload',lambda p,png,**_:dict(payload_sha256=sha256(png).hexdigest()))
    from app.gemini_probe import synthetic_image
    payload=synthetic_image()
    def readonly(readonly,source_id,number):
        p=PageUnit.model_validate(runner.store.load()['pages'][key]['page'])
        pair,proof=readonly.analyzer.analyze(p,payload,CATEGORIES,expected_payload_sha256=sha256(payload).hexdigest(),
            render_proof=fresh_render_proof(p,payload,1,1,payload))
        calls.append(readonly.analyzer.calls)
        if len(calls)==1:return dict(status='privacy_blocked',gemini_calls=2,gemini_responses=2)
        built=build_receipt_units(p,*pair,CATEGORIES)
        manifest={k:built[k]for k in ('page_key','segmentation_digest')}
        manifest.update(source=p.source.model_dump(),page_number=p.page_number,stable_page_identity=p.stable_page_identity,
            units=[{k:u[k]for k in ('receipt_unit_id','receipt_index','parent_page_identity','bbox','accounting_status')}for u in built['units']])
        drafts=drafts_for_page(p,manifest,*pair,categories=CATEGORIES)
        return dict(status='would_need_review',manifest=manifest,payload_sha256=sha256(payload).hexdigest(),
            completion_drafts=drafts,item_records=[prepare(d,CATEGORIES)for d in drafts])
    monkeypatch.setattr('app.page_receipt_readonly.ReadonlyPageReceipts.run',readonly)
    assert runner.analyze(key)['status']=='privacy_blocked'
    assert store.load()['pages'][key]['status']=='analysis_checkpointed'
    answer=runner.analyze(key);saved=store.load()['pages'][key]
    assert answer==dict(status='units_observed',units=1) and saved['analysis'] and saved['units']
    assert KEY not in saved and calls==[2,0] and not runner.db.writes
    before=store.payload
    assert runner.analyze(key)==dict(status='units_observed',units=1)
    assert store.payload==before and calls==[2,0]
