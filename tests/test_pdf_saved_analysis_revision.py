from copy import deepcopy
import pytest
from app import pdf_saved_analysis_revision as revision
from app.page_receipt_model import PageUnit
from app.page_receipt_ai import response_wire_schema
from app.pdf_intake_authority import page_key
from app.pdf_intake_registry import RegistryStore
from app.drive_run_state import StateError
from test_pdf_intake_registry import Memory
from test_pdf_saved_analysis_result import fixture,reading


def setup():
    record,report=fixture();store=RegistryStore(Memory(),'anchor');key=store.register(record['page'])
    whole=store.load();whole['pages'][key]=deepcopy(record);whole['generation']+=1;store.save(whole)
    record=store.load()['pages'][key]
    binding=dict(page=PageUnit.model_validate(record['page']).model_dump(),payload_sha256='c'*64,model='synthetic-model',
        prompt_digest='a'*64,schema=response_wire_schema(),parser='wire-quantity-null-v1')
    return store,key,record,report,binding


def test_existing_cas_store_keeps_both_returned_readings_and_final_version_without_changing_old_units():
    store,key,record,report,binding=setup();before=deepcopy(record)
    assert revision.needs_revalidation(record)and revision.due(record,0)
    first=revision.Checkpoint(store,key,record);assert first.bind(binding)==[]
    first.reserve(0);saved=store.load()['pages'][key]
    assert revision.unanswered(saved)and not revision.due(saved,9999999999)
    assert saved['units']==before['units']and saved['analysis']==before['analysis']and saved['status']==before['status']
    first.received(0,reading(None));record=store.load()['pages'][key]
    resumed=revision.Checkpoint(store,key,record);assert resumed.bind(binding)==[reading(None)]
    resumed.reserve(1);resumed.received(1,reading(None));record=store.load()['pages'][key]
    cached=revision.Checkpoint(store,key,record);assert cached.bind(binding)==[reading(None),reading(None)]
    evidence=cached.complete(report);saved=store.load()['pages'][key]
    assert saved['units']==before['units']and saved['analysis']==before['analysis']and saved['page']==before['page']
    assert saved[revision.KEY]['phase']=='complete'and saved[revision.KEY]['calls']==2 and saved[revision.KEY]['checkpoint']is None
    assert saved[revision.KEY]['result']==evidence and evidence['posting_authority']is False
    assert not revision.needs_revalidation(saved)and not revision.due(saved,9999999999)


def test_unanswered_revision_cannot_bind_receive_wrong_index_or_resend():
    store,key,record,_,binding=setup();checkpoint=revision.Checkpoint(store,key,record);checkpoint.bind(binding);checkpoint.reserve(0)
    before=store.io.read_versioned()[0]
    with pytest.raises(StateError):revision.Checkpoint(store,key,store.load()['pages'][key]).bind(binding)
    with pytest.raises(StateError):checkpoint.reserve(0)
    with pytest.raises(StateError):checkpoint.received(1,reading(None))
    assert store.io.read_versioned()[0]==before


@pytest.mark.parametrize('change',['page','model','prompt','schema','parser','original_record'])
def test_cached_reading_binding_never_moves_to_a_different_source_parser_or_candidate(change):
    store,key,record,_,binding=setup();first=revision.Checkpoint(store,key,record);first.bind(binding);first.reserve(0);first.received(0,reading(None))
    changed=deepcopy(binding);current=store.load()['pages'][key]
    if change=='page':changed['page']['authority_revision']+=1
    elif change=='model':changed['model']='different-model'
    elif change=='prompt':changed['prompt_digest']='d'*64
    elif change=='schema':changed['schema']={}
    elif change=='parser':changed['parser']='unreviewed-parser'
    else:current['units'][next(iter(current['units']))]['candidate']['record']['digest']='d'*64
    before=store.io.read_versioned()[0]
    with pytest.raises(StateError):revision.Checkpoint(store,key,current).bind(changed)
    assert store.io.read_versioned()[0]==before


def test_reading_and_final_result_capacity_is_reserved_before_any_new_pending_intent():
    store,key,record,_,binding=setup();whole=store.load()
    whole['pages'][key]['units'][next(iter(record['units']))]['candidate']['view']['synthetic_retained_note']='x'*(3*1024*1024)
    whole['generation']+=1;store.save(whole);record=store.load()['pages'][key];before=store.io.read_versioned()[0]
    checkpoint=revision.Checkpoint(store,key,record);checkpoint.bind(binding)
    with pytest.raises(StateError):checkpoint.reserve(0)
    assert store.io.read_versioned()[0]==before and revision.KEY not in store.load()['pages'][key]


@pytest.mark.parametrize('change',['current_policy','initial_unknown','medical','privacy_changed','financial_pending'])
def test_current_or_non_normal_owned_results_are_not_automatically_revalidated(change):
    _,_,record,_,_=setup()
    if change=='current_policy':record['analysis']['parser_policy']=revision.INITIAL_POLICY
    elif change=='initial_unknown':record.update(status='analysis_started',analysis={},units={})
    elif change=='medical':record['page']['human_page_kind']='medical'
    elif change=='privacy_changed':record['status']='privacy_observation_changed'
    else:record['units'][next(iter(record['units']))]['intent']=dict(status='claimed')
    assert not revision.needs_revalidation(record)


def test_reservation_bounds_atomic_readings_and_final_postimages_without_double_counting_them():
    from app.pdf_intake_authority import canonical,MAX_BYTES
    from app.pdf_analysis_checkpoint import MAX_READING_BYTES
    store,key,record,report,binding=setup();whole=store.load();uid=next(iter(record['units']))
    target=MAX_BYTES-2*MAX_READING_BYTES-8192-16384
    whole['pages'][key]['units'][uid]['candidate']['view']['synthetic_retained_note']='x'*(target-len(canonical(whole))-5000)
    whole['generation']+=1;store.save(whole);record=store.load()['pages'][key];old=deepcopy(record)
    # The previous sum would reject this even though both possible durable
    # states fit, and the final save removes the checkpoint in the same CAS.
    assert len(store.payload)+2*MAX_READING_BYTES+revision.result.MAX_RESULT_BYTES+8192>MAX_BYTES
    checkpoint=revision.Checkpoint(store,key,record);checkpoint.bind(binding)
    for index in range(2):
        checkpoint.reserve(index);checkpoint.received(index,reading(None));assert len(store.payload)<=MAX_BYTES
    checkpoint.complete(report);saved=store.load()['pages'][key]
    assert saved[revision.KEY]['phase']=='complete'and saved['units']==old['units']and saved['analysis']==old['analysis']
    assert len(store.payload)<=MAX_BYTES


def test_final_result_reservation_is_still_enforced_before_the_wire(monkeypatch):
    from app.pdf_intake_authority import MAX_BYTES
    store,key,record,_,binding=setup();checkpoint=revision.Checkpoint(store,key,record);checkpoint.bind(binding)
    monkeypatch.setattr(revision.result,'MAX_RESULT_BYTES',MAX_BYTES)
    before=store.payload
    with pytest.raises(StateError):checkpoint.reserve(0)
    assert store.payload==before and revision.KEY not in store.load()['pages'][key]


@pytest.mark.parametrize('kind',['timeout','age','job_complete','response_without_schema'])
def test_unproved_failure_cannot_close_a_reserved_wire_call(kind):
    store,key,record,_,binding=setup();checkpoint=revision.Checkpoint(store,key,record);checkpoint.bind(binding);checkpoint.reserve(0)
    before=store.payload
    reports=dict(timeout=dict(status='analysis_failed'),age=dict(status='analysis_failed',age=999999),
        job_complete=dict(status='analysis_failed',job_conclusion='success'),
        response_without_schema=dict(status='analysis_failed',gemini_responses=1))
    assert checkpoint.close_known(reports[kind],10000)is False
    assert store.payload==before and revision.unanswered(store.load()['pages'][key])


def test_known_transient_failure_remains_due_after_four_attempts_and_respects_retry_after():
    store,key,record,report,binding=setup();now=10000
    failure=dict(status='analysis_failed',analysis_diagnostic=dict(failure_kind='gemini_api',failure_stage='api',http_status=429,retry_after_seconds=20000))
    for attempt in range(1,5):
        record=store.load()['pages'][key];checkpoint=revision.Checkpoint(store,key,record);assert checkpoint.bind(binding)==[]
        checkpoint.reserve(0);assert checkpoint.close_known(failure,now)
        saved=store.load()['pages'][key];value=saved[revision.KEY]
        assert value['calls']==attempt and saved['units']==record['units']
        assert value['phase']=='backoff'and value['failure']['retry_after']>=now+20000
        assert not revision.due(saved,now);now=value['failure']['retry_after'];assert revision.due(saved,now)
    resumed=revision.Checkpoint(store,key,saved);assert resumed.bind(binding)==[]
    resumed.reserve(0);resumed.received(0,reading(None));resumed.reserve(1);resumed.received(1,reading(None))
    assert resumed.record[revision.KEY]['calls']==6 and len(resumed.record[revision.KEY]['checkpoint']['readings'])==2
    resumed.complete(report)
    assert resumed.record[revision.KEY]['phase']=='complete'and resumed.record[revision.KEY]['calls']==6


def test_four_wire_limit_per_execution_preserves_total_calls_and_never_retries_an_unanswered_reservation():
    store,key,record,_,binding=setup();checkpoint=revision.Checkpoint(store,key,record);checkpoint.bind(binding)
    failure=dict(status='analysis_failed',analysis_diagnostic=dict(failure_kind='gemini_api',failure_stage='api',http_status=503))
    for attempt in range(revision.MAX_SENDS):
        checkpoint.reserve(0);assert checkpoint.close_known(failure,10000+attempt)
    before=store.payload
    with pytest.raises(StateError):checkpoint.reserve(0)
    assert store.payload==before and checkpoint.record[revision.KEY]['calls']==4
    resumed=revision.Checkpoint(store,key,store.load()['pages'][key]);resumed.bind(binding);resumed.reserve(0)
    assert resumed.record[revision.KEY]['calls']==5 and revision.unanswered(resumed.record)
    assert not revision.due(resumed.record,999999999)
    with pytest.raises(StateError):revision.Checkpoint(store,key,store.load()['pages'][key]).bind(binding)


def test_legacy_budget_review_reopens_only_returned_transient_after_six_hour_backoff():
    store,key,record,_,binding=setup();checkpoint=revision.Checkpoint(store,key,record);checkpoint.bind(binding);checkpoint.reserve(0)
    failure=dict(status='analysis_failed',analysis_diagnostic=dict(failure_kind='gemini_api',failure_stage='api',http_status=429))
    assert checkpoint.close_known(failure,10000)
    whole=store.load();old=whole['pages'][key][revision.KEY];old.update(phase='review',calls=4)
    old['failure']['retry_after']=10000;whole['generation']+=1;store.save(whole)
    current=store.load()['pages'][key]
    assert not revision.due(current,31599)and revision.due(current,31600)
    changed=deepcopy(binding);changed['prompt_digest']='b'*64;before=store.payload
    with pytest.raises(StateError):revision.Checkpoint(store,key,current).bind(changed)
    assert store.payload==before
    resumed=revision.Checkpoint(store,key,current);resumed.bind(binding)
    assert resumed.record[revision.KEY]['failure']['retry_after']==31600
    resumed.reserve(0);assert resumed.record[revision.KEY]['calls']==5


def test_local_mapping_failure_after_two_returns_is_terminal_review_without_erasing_old_result():
    store,key,record,_,binding=setup();old=deepcopy(record);checkpoint=revision.Checkpoint(store,key,record);checkpoint.bind(binding)
    for index in range(2):checkpoint.reserve(index);checkpoint.received(index,reading(None))
    assert checkpoint.close_known(dict(status='would_need_review'),10000,local_kind='mapping_changed')
    saved=store.load()['pages'][key]
    assert saved[revision.KEY]['phase']=='review'and saved['units']==old['units']and saved['analysis']==old['analysis']
    assert not revision.due(saved,999999999)and not revision.unanswered(saved)


def test_source_archive_never_calls_remote_proof_when_analysis_revision_is_unresolved():
    from types import SimpleNamespace
    from unittest.mock import Mock
    from app.pdf_intake_production import archive_terminal
    store,key,record,_,binding=setup();checkpoint=revision.Checkpoint(store,key,record);checkpoint.bind(binding);checkpoint.reserve(0)
    context=SimpleNamespace(store=store,proof=SimpleNamespace(archive=Mock()))
    assert archive_terminal(context,record['page']['source']['source_file_id'],record['page']['source']['source_content_hash'])is False
    context.proof.archive.assert_not_called()
