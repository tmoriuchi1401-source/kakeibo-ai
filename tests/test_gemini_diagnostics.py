from copy import deepcopy
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import Mock
import pytest
from google.genai.errors import APIError
from app import gemini_diagnostics as diag
from app.gemini_read_retry import read,retry_index


def test_returned_503_reports_stage_without_error_body_and_preserves_identity():
    error=APIError(503,{'error':{'message':'PRIVATE_BODY owner@example.invalid API_SECRET'}})
    error.response=SimpleNamespace(headers={'x-request-id':'safe-request-id-12345678'})
    operation=Mock(side_effect=error);output=[];clock=iter([1,1.125])
    with pytest.raises(APIError)as raised:
        diag.observe(operation,model='gemini-3.5-flash-lite',mime_type='image/png',input_bytes=1234,emit=output.append,clock=lambda:next(clock))
    assert raised.value is error and operation.call_count==1
    record=diag.records(output[0])[0]
    assert record['stage']=='api'and record['http_status']==503 and record['error_type']=='gemini_api'
    assert record['status_source']=='sdk_error'
    assert record['elapsed_ms']==125 and record['input_bytes']==1234 and record['retry_count']==0
    assert record['request_id_sha256']==sha256(b'safe-request-id-12345678').hexdigest()
    assert all(x not in ''.join(output)for x in ('PRIVATE_BODY','owner@example.invalid','API_SECRET','safe-request-id-12345678'))


def test_available_http_response_status_is_distinct_from_sdk_error_mapping():
    error=APIError(503,{})
    error.response=SimpleNamespace(status_code=502,headers={})
    output=[]
    with pytest.raises(APIError)as raised:
        diag.observe(lambda:(_ for _ in ()).throw(error),model='gemini-3.5-flash-lite',mime_type='image/png',input_bytes=5,emit=output.append)
    assert raised.value is error and error.code==503
    record=diag.records(output[0])[0]
    assert record['http_status']==502 and record['status_source']=='http_response'


def test_error_http_response_is_not_discarded_because_it_is_falsey():
    import requests
    error=APIError(503,{})
    response=requests.Response();response.status_code=502
    response.headers['x-request-id']='safe-request-id-12345678'
    assert not response
    error.response=response
    assert diag.status(error,error=True)==(502,'http_response')
    assert diag.request_digest(error)==sha256(b'safe-request-id-12345678').hexdigest()


def test_existing_finite_retry_positions_are_recorded_and_context_is_restored():
    expected=SimpleNamespace()
    operation=Mock(side_effect=[APIError(503,{}),APIError(503,{}),expected]);output=[]
    answer=read(lambda:diag.observe(operation,model='gemini-3.5-flash-lite',mime_type='image/png',input_bytes=4,emit=output.append),sleep=Mock(),jitter=lambda *_:0)
    assert answer is expected
    assert operation.call_count==3 and retry_index()==0
    rows=[diag.records(x)[0]for x in output]
    assert [x['retry_count']for x in rows]==[0,1,2]
    assert [x['http_status']for x in rows]==[503,503,200]


@pytest.mark.parametrize('failed',[False,True])
def test_logging_failure_does_not_repeat_or_change_the_sdk_result(failed):
    result=SimpleNamespace();error=APIError(503,{})
    operation=Mock(side_effect=error)if failed else Mock(return_value=result)
    def broken(_):raise RuntimeError('PRIVATE_LOG_SINK')
    if failed:
        with pytest.raises(APIError)as raised:diag.observe(operation,model='gemini-3.5-flash-lite',mime_type='image/png',input_bytes=5,emit=broken)
        assert raised.value is error
    else:assert diag.observe(operation,model='gemini-3.5-flash-lite',mime_type='image/png',input_bytes=5,emit=broken)is result
    assert operation.call_count==1


def test_untrusted_child_fields_and_response_identifiers_cannot_escape():
    output=[]
    result=SimpleNamespace(request_id='owner@example.invalid',sdk_http_response=SimpleNamespace(headers={'x-request-id':'AIza'+'x'*35}))
    diag.observe(lambda:result,model='PRIVATE_MODEL owner@example.invalid',mime_type='PRIVATE_MIME',input_bytes=12,emit=output.append)
    row=diag.records(output[0])[0]
    assert row['model']=='unlisted_model'and row['mime_type']=='unknown'and row['request_id_sha256']=='none'
    for key,value in [('model','owner@example.invalid'),('input_bytes',-1),('stage','PRIVATE_STAGE'),('http_status',True),('request_id_sha256','API_SECRET')]:
        bad=deepcopy(row);bad[key]=value
        assert diag.safe(bad)is None
    assert diag.records(output[0]+' raw API response')==[]
    assert diag.records('PRIVATE_BODY\n'+output[0])==[row]
    assert diag.records(None)==[]


def test_parent_forwards_only_checked_receipt_telemetry(monkeypatch,capsys):
    from app import production_flow as flow
    output=[]
    diag.observe(lambda:SimpleNamespace(),model='gemini-3.5-flash-lite',mime_type='image/png',input_bytes=15,emit=output.append)
    stderr='PRIVATE_BODY owner@example.invalid\n'+output[0]+'\n'+output[0]+' EXTRA_SECRET\n'
    monkeypatch.setattr(flow.subprocess,'run',lambda *_a,**_kw:SimpleNamespace(returncode=0,stdout='{"written":0}',stderr=stderr))
    assert flow.invoke('receipts',apply=True,env={})=={'written':0}
    observed=capsys.readouterr()
    assert diag.records(observed.err)==[diag.records(output[0])[0]]
    assert 'PRIVATE'not in observed.err
    flow.invoke('paypay',apply=False,env={})
    assert capsys.readouterr().err==''
