"""Transient reads may resume; attempted writes never gain retry authority."""
from types import SimpleNamespace
from unittest.mock import Mock
import json

import pytest
from requests.exceptions import Timeout

from app.drive_run_state import StateError
from app.pdf_intake_registry import DriveRegistryIO, DriveReadDeferred


def response(status, reason=None):
    body = {'error': {'errors': [{'reason': reason}]}} if reason else {}
    return SimpleNamespace(status_code=status, content=json.dumps(body).encode(), json=lambda:body)


def transport(monkeypatch, results):
    monkeypatch.setattr('time.sleep', lambda _:None)
    io = object.__new__(DriveRegistryIO)
    io.deadline = None
    io.mutation_attempted = False
    io.http = SimpleNamespace(request=Mock(side_effect=results))
    return io


@pytest.mark.parametrize('failure', [response(503), response(429), response(403,'rateLimitExceeded'), Timeout()])
def test_transient_get_retries_with_finite_existing_policy(monkeypatch, failure):
    io = transport(monkeypatch, [failure]*2+[response(200)])
    assert io._request('GET','https://synthetic.invalid').status_code == 200
    assert io.http.request.call_count == 3 and io.mutation_attempted is False


@pytest.mark.parametrize('status', [401,403,404,412])
def test_nontransient_http_never_deferred_or_retried(monkeypatch,status):
    io = transport(monkeypatch,[response(status)])
    with pytest.raises(StateError) as caught:io._request('GET','https://synthetic.invalid')
    assert not isinstance(caught.value,DriveReadDeferred)
    assert io.http.request.call_count == 1


def test_exhaustion_records_safe_status_not_response_body(monkeypatch):
    io = transport(monkeypatch,[response(503)]*3)
    with pytest.raises(DriveReadDeferred) as caught:io._request('GET','https://synthetic.invalid')
    assert caught.value.http_status == 503
    assert str(caught.value) == 'pdf_intake_drive_read_deferred'
    assert io.http.request.call_count == 3 and not io.mutation_attempted


@pytest.mark.parametrize('failure',[response(503),Timeout()])
def test_put_single_send_latches_before_transport_even_when_response_lost(monkeypatch,failure):
    io = transport(monkeypatch,[])
    def send(*args,**kwargs):
        assert io.mutation_attempted
        if isinstance(failure,Exception):raise failure
        return failure
    io.http.request.side_effect = send
    with pytest.raises(StateError) as caught:io._request('PUT','https://synthetic.invalid',data=b'synthetic')
    assert not isinstance(caught.value,DriveReadDeferred)
    assert io.http.request.call_count == 1


def test_put_then_failed_readback_keeps_mutation_latch(monkeypatch):
    io = transport(monkeypatch,[response(200)]+[response(503)]*3)
    io._request('PUT','https://synthetic.invalid',data=b'synthetic')
    with pytest.raises(DriveReadDeferred):io._request('GET','https://synthetic.invalid')
    assert io.mutation_attempted and io.http.request.call_count == 4


def test_read_retries_share_a_bounded_deadline(monkeypatch):
    io=transport(monkeypatch,[Timeout(),response(200)])
    ticks=iter([0,0,30])
    monkeypatch.setattr('app.pdf_intake_registry.monotonic',lambda:next(ticks))
    io._request('GET','https://synthetic.invalid')
    assert [call.kwargs['timeout'] for call in io.http.request.call_args_list]==[20,15]


def test_exhausted_get_deadline_defers_without_another_send(monkeypatch):
    io=transport(monkeypatch,[Timeout()])
    ticks=iter([0,0,46])
    monkeypatch.setattr('app.pdf_intake_registry.monotonic',lambda:next(ticks))
    with pytest.raises(DriveReadDeferred):io._request('GET','https://synthetic.invalid')
    assert io.http.request.call_count==1 and not io.mutation_attempted


@pytest.mark.parametrize('mutation',[False,True,None])
def test_ordinary_projection_read_outage_defers_only_with_positive_no_write_proof(monkeypatch,mutation):
    from app import pdf_intake_production as production,receipt_scan_pdf_reviews as reviews
    io = SimpleNamespace() if mutation is None else SimpleNamespace(mutation_attempted=mutation)
    context = SimpleNamespace(store=SimpleNamespace(io=io),runner=Mock(side_effect=AssertionError('no AI')))
    runtime = SimpleNamespace(owner=SimpleNamespace(read=lambda:dict(financial_write_enabled=False)),native_apply=False)
    def fail(*a,**kw):raise DriveReadDeferred(503)
    monkeypatch.setattr(reviews,'UnifiedPDFProjection',fail)
    if mutation is False:
        assert production.process(context,None,[{}],apply=True,financial_write=False,unified_runtime=runtime) == dict(deferred=1,pdf_drive_read_deferred=1)
        # Another ordinary run can resume the untouched native state; no fence
        # or new management record needs removal.
        assert production.process(context,None,[{}],apply=True,financial_write=False,unified_runtime=runtime)['deferred'] == 1
    else:
        with pytest.raises(DriveReadDeferred):production.process(context,None,[{}],apply=True,financial_write=False,unified_runtime=runtime)
    context.runner.assert_not_called()


@pytest.mark.parametrize('saved',[False,True])
def test_analysis_read_failure_preserves_no_resend_fence_and_cached_work(monkeypatch,saved):
    from app import pdf_intake_production as production,receipt_scan_pdf_reviews as reviews
    from test_pdf_intake_runtime_bounds import registered
    from test_pdf_intake_authority import RAW
    store,keys = registered()
    value = store.load()
    if saved:
        for record in value['pages'].values():record['analysis']={'payload_hash':'a'*64}
        value['generation']+=1;store.save(value)
    before = store.io.raw,store.io.tag,store.io.writes
    store.io.mutation_attempted=False
    projection=SimpleNamespace(pending=Mock(),flush=lambda:0,deferred=0,legacy_held=0,budget_deferred=0)
    monkeypatch.setattr(reviews,'UnifiedPDFProjection',lambda *a,**kw:projection)
    monkeypatch.setattr(production,'page_count',lambda _:3)
    runner=SimpleNamespace(written=0,unit_limit=1,analyze=Mock(side_effect=DriveReadDeferred(503)))
    context=SimpleNamespace(store=store,source=lambda _:RAW,runner=lambda _:runner)
    runtime=SimpleNamespace(owner=SimpleNamespace(read=lambda:dict(financial_write_enabled=False),store=SimpleNamespace(value={})),native_apply=False)
    monkeypatch.setattr('app.receipt_source_identity.pdf_original',lambda *a:{'source_id':'new-pdf'})
    plans=[dict(source_id='new-pdf',sha256=production.sha256(RAW).hexdigest(),page_count=3)]
    if saved:
        assert production.process(context,None,plans,apply=True,financial_write=False,unified_runtime=runtime)['deferred']==1
    else:
        with pytest.raises(DriveReadDeferred):production.process(context,None,plans,apply=True,financial_write=False,unified_runtime=runtime)
    assert runner.analyze.call_count==1
    projection.pending.assert_not_called()
    assert (store.io.raw,store.io.tag,store.io.writes)==before


def test_hosted_context_read_exhaustion_is_deferred_not_privacy_hold(monkeypatch):
    from app import pdf_intake_production as production
    from app.receipt_hosted import HostedReceiptPipeline
    runtime=object.__new__(HostedReceiptPipeline)
    runtime.restricted_intake=False
    runtime.owner=SimpleNamespace(read=lambda:dict(records={}),store=SimpleNamespace(value={}))
    runtime.pipeline=SimpleNamespace(db=object())
    runtime.inbox_confirmation=None
    def fail(*a,**kw):raise DriveReadDeferred(503)
    monkeypatch.setattr(production,'Context',fail)
    assert runtime.process_multipage(None,[dict(source_id='synthetic',sha256='a'*64)],{}) == dict(needs_review=0,deferred=1,pdf_drive_read_deferred=1)


def test_read_deferral_counter_survives_parent_boundary():
    from app.receipt_execution_diagnostics import PDF_HOLD_COUNTS
    from app.production_run import COUNT_KEYS
    assert 'pdf_drive_read_deferred' in PDF_HOLD_COUNTS & COUNT_KEYS


def test_projection_marks_effect_before_actual_stage_and_propagates_read_failure(monkeypatch):
    from test_receipt_scan_pdf_reviews import rig
    from app.receipt_scan_pdf_reviews import UnifiedPDFProjection
    from app import receipt_purpose_owner
    runtime,_,_,port,_,_,_,service,db,_,key,uid,_,plans,context=rig(monkeypatch)
    reached=[]
    projection=UnifiedPDFProjection(runtime,context,plans,before_stage=lambda:reached.append('effect'))
    projection.unit(key,uid)
    before=service.store.load(),db.data.copy()
    def fail(*a,**kw):
        assert reached==['effect']
        raise DriveReadDeferred(503)
    monkeypatch.setattr(receipt_purpose_owner,'stage',fail)
    with pytest.raises(DriveReadDeferred):projection.flush()
    assert reached==['effect'] and (service.store.load(),db.data)==before
    assert port.calls.count('intake')==0
