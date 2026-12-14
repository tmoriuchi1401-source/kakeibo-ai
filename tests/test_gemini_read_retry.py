from unittest.mock import Mock
import httpx
import pytest
from google.genai._gaos.lib.compat_errors import APIStatusError, APITimeoutError
from app.gemini_errors import transient_read_metadata
from app.gemini_read_retry import read


def error(status=503, retry_after=None):
    headers={} if retry_after is None else {'retry-after':retry_after}
    response=httpx.Response(status,headers=headers,request=httpx.Request('POST','https://example.invalid'))
    return APIStatusError('PRIVATE',response=response,body={'error':{'message':'PRIVATE'}})


def test_bounded_exponential_jitter_retry_of_returned_errors_only():
    operation=Mock(side_effect=[error(),error(),{'synthetic':'valid'}]);waits=[]
    assert read(operation,sleep=waits.append,jitter=lambda *a:.5)=={'synthetic':'valid'}
    assert operation.call_count==3 and waits==[2.5,4.5]


def test_persistent_failure_stops_at_three_actual_sends():
    operation=Mock(side_effect=error());waits=[]
    with pytest.raises(APIStatusError):read(operation,sleep=waits.append,jitter=lambda *a:0)
    assert operation.call_count==3 and waits==[2,4]


@pytest.mark.parametrize('status',[400,401,403,404,500,504])
def test_unapproved_errors_never_retry(status):
    operation=Mock(side_effect=error(status));sleep=Mock()
    with pytest.raises(APIStatusError):read(operation,sleep=sleep)
    assert operation.call_count==1;sleep.assert_not_called()


def test_lost_response_and_financial_errors_cannot_use_ai_retry():
    for failure in (APITimeoutError(request=httpx.Request('POST','https://example.invalid')),RuntimeError('financial_unknown')):
        operation=Mock(side_effect=failure);sleep=Mock()
        with pytest.raises(type(failure)):read(operation,sleep=sleep)
        assert operation.call_count==1;sleep.assert_not_called()


@pytest.mark.parametrize('value,expected',[
    ('9',9),('Thu, 01 Jan 1970 00:02:00 GMT',20),('nonsense',0),('-1',0)])
def test_retry_after_seconds_and_http_date(value,expected):
    metadata=transient_read_metadata(error(retry_after=value),now=100)
    assert metadata==dict(http_status=503,retry_after_seconds=expected,service_reason='service_unavailable')
    assert 'PRIVATE' not in str(metadata)


def test_long_server_delay_is_deferred_without_ignoring_retry_after():
    operation=Mock(side_effect=error(retry_after='120'));sleep=Mock()
    with pytest.raises(APIStatusError):read(operation,sleep=sleep)
    assert operation.call_count==1;sleep.assert_not_called()


def test_retry_after_is_a_lower_bound_on_inline_wait():
    operation=Mock(side_effect=[error(429,'12'),'valid']);waits=[]
    assert read(operation,sleep=waits.append)=='valid'
    assert waits==[12]


def test_actual_page_rechecks_permission_before_each_retry_and_keeps_two_readings(monkeypatch):
    import json
    from types import SimpleNamespace
    from app.gemini_probe import synthetic_image
    from app.page_receipt_ai import GeminiPageReceipts,fresh_render_proof
    from app.page_receipt_model import SourceRef,PageUnit,stable_page
    from hashlib import sha256
    from app import gemini_read_retry
    monkeypatch.setattr(gemini_read_retry,'read',lambda op:read(op,sleep=lambda _:None,jitter=lambda *a:0))
    payload=synthetic_image();fingerprint=sha256(payload).hexdigest()
    source=SourceRef(source_file_id='synthetic',source_content_hash=fingerprint,page_count=1,source_kind='image')
    page=PageUnit(source=source,page_number=1,stable_page_identity=stable_page(source,1),
        automatic_classification='normal',automatic_reason='normal_receipt_evidence',observation_complete=True,
        extraction_status='extracted',observation_render_hash=fingerprint,review_identity='0'*64,authority_revision=1)
    value=dict(receipts=[dict(bbox=[0,0,1000,1000],item_boxes=[],receipt=dict(date='2000-01-02',total=300,
        items=[dict(name='TEST',amount=300,major_category='食費',minor_category='食料品')]))],
        separation_complete=True,mixed_page_kind_suspected=False,cross_page_continuation_suspected=False)
    events=[]
    def send(**kwargs):
        events.append('send')
        if events.count('send')==1:raise error()
        return SimpleNamespace(output_text=json.dumps(value))
    def permit(p,image):
        events.append('gate');assert p==page and image==payload
        return dict(payload_sha256=fingerprint)
    ai=GeminiPageReceipts(SimpleNamespace(interactions=SimpleNamespace(create=send)),'synthetic',permit,retry_reads=True)
    readings,_=ai.analyze(page,payload,[('食費','食料品')],expected_payload_sha256=fingerprint,
        render_proof=fresh_render_proof(page,payload,1,1,payload))
    assert len(readings)==2 and ai.calls==3 and ai.responses==2
    assert events==['gate','send']*3
