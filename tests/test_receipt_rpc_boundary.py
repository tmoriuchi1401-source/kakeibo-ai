"""Delayed/lost claim response through real Script; all data synthetic."""
from copy import deepcopy
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from requests.exceptions import ReadTimeout,ConnectTimeout,SSLError

from app.drive_run_state import StateError
from app.receipt_hosted_review import OwnerReviewPort,RPC_TIMEOUT
from app.receipt_execution_diagnostics import child_failure, failure, safe
from app.production_ledger import initial_ledger,ProductionLedger
from test_receipt_reimport_production import MemoryTransport
from test_receipt_hosted_connection import script,hosted
from test_receipt_purpose_owner import manual_rig,manual_register,review_only_plan


def test_execution_api_allows_official_runtime_without_a_second_post():
    calls=[]
    def post(url,**kwargs):
        calls.append((url,kwargs))
        # Model a 35s remote completion without sleeping in synthetic CI.
        if kwargs['timeout'][1]<35:raise ReadTimeout('PRIVATE request')
        return SimpleNamespace(status_code=200,json=lambda:dict(done=True,response={
            '@type':'type.googleapis.com/google.apps.script.v1.ExecutionResponse','result':[]}))
    port=OwnerReviewPort(SimpleNamespace(post=post),'synthetic-script-id','synthetic-deployment-id')
    assert port.pending()==[] and len(calls)==1 and calls[0][1]['timeout']==(10,380)
    assert calls[0][1]['allow_redirects'] is False


@pytest.mark.parametrize('error',[ReadTimeout,ConnectTimeout,SSLError])
def test_real_transport_exception_class_and_registration_phase_are_safe(error):
    from app.production_source import source_error_code
    session=Mock();session.post.side_effect=error('PRIVATE original, credential, snapshot')
    port=OwnerReviewPort(session,'synthetic-script-id','synthetic-deployment-id')
    try:port.claim('synthetic-request',[])
    except error as exception:
        report=failure(exception);code=source_error_code(exception)
    else:raise AssertionError('expected failure')
    assert session.post.call_count==1
    assert report['exception_class']==error.__name__ and report['phase']=='registration'
    assert report['site'].startswith('receipt_hosted_review.py:') and 'PRIVATE' not in json.dumps(report)
    assert code==('source_tls_failed' if error is SSLError else 'source_timeout')


@pytest.mark.parametrize('body,code',[
    ({'done':True,'error':{'code':10,'details':[{'errorMessage':'PRIVATE remote detail'}]}},'remote_timeout'),
    ({'done':True,'error':{'code':1}},'remote_cancelled'),
    ({'done':True,'error':{'code':3,'details':[{'errorMessage':'Error: receipt_sheets_busy'}]}},'remote_busy'),
    ({'done':True,'error':{'code':3,'details':[{'errorMessage':'PRIVATE exception'}]}},'remote_exception'),
    ({'done':True,'response':None},'invalid_response'),
    ([], 'invalid_response')])
def test_execution_api_failure_reason_is_bounded_and_never_replayed(body,code):
    session=Mock();session.post.return_value=SimpleNamespace(status_code=200,json=lambda:body)
    port=OwnerReviewPort(session,'synthetic-script-id','synthetic-deployment-id')
    with pytest.raises(StateError,match='rpc_unknown') as raised:port.claim('synthetic-request',[])
    report=failure(raised.value)
    assert report['rpc_error']==code and report['phase']=='registration' and 'PRIVATE' not in json.dumps(report)
    assert session.post.call_count==1


def test_capacity_plan_http_rejection_reaches_parent_without_reading_body(monkeypatch):
    from app import receipt_hosted_review

    clock = iter([10.0, 128.104])
    monkeypatch.setattr(receipt_hosted_review, 'monotonic', lambda: next(clock))
    session = Mock()
    response = session.post.return_value
    response.status_code = 503
    response.json.side_effect = AssertionError('body must stay unread')
    port = OwnerReviewPort(session, 'synthetic-script-id', 'synthetic-deployment-id')
    with pytest.raises(StateError) as raised:
        port.cutover_columns('capacity_plan_derived_step', 'PRIVATE', 'PRIVATE', 'PRIVATE')
    stdout = json.dumps(dict(failure=1, receipt_diagnostic=failure(raised.value)))
    report = child_failure(stdout, '', default_phase='owner')
    assert report['rpc_operation'] == 'capacity_plan_derived_step'
    assert report['rpc_http_status'] == 503
    assert report['rpc_elapsed_ms'] == 118104
    assert report['rpc_error'] == 'http_rejected'
    assert 'PRIVATE' not in stdout
    response.json.assert_not_called()
    session.post.assert_called_once()


@pytest.mark.parametrize('header,extra,expected', [
    ('37', [{'@type':'type.googleapis.com/google.rpc.ErrorInfo', 'reason':'RATE_LIMIT_EXCEEDED',
             'metadata':{'quota_limit':'PRIVATE limit', 'consumer':'PRIVATE project'}}],
     {'rpc_quota_reason':'RATE_LIMIT_EXCEEDED', 'rpc_retry_after_seconds':37}),
    ('PRIVATE header', [{'@type':'type.googleapis.com/google.rpc.QuotaFailure', 'violations':[{'subject':'PRIVATE'}]},
                       {'@type':'type.googleapis.com/google.rpc.RetryInfo', 'retryDelay':'2.1s'}],
     {'rpc_quota_reason':'QUOTA_FAILURE', 'rpc_retry_after_seconds':3}),
    ('99999999', [{'@type':'type.googleapis.com/google.rpc.ErrorInfo', 'reason':'PRIVATE'}], {})
])
def test_capacity_429_exports_only_fixed_quota_category_and_wait_hint(header, extra, expected):
    session = Mock()
    session.post.return_value = SimpleNamespace(status_code=429, headers={'Retry-After':header}, content=json.dumps(
        {'error':{'code':429, 'details':extra, 'message':'PRIVATE body'}}).encode())
    port = OwnerReviewPort(session, 'synthetic-script-id', 'synthetic-deployment-id')
    with pytest.raises(StateError) as raised:
        port.cutover_columns('capacity_plan_derived_step', 'PRIVATE', 'PRIVATE', 'PRIVATE')
    stdout = json.dumps(dict(failure=1, receipt_diagnostic=failure(raised.value)))
    report = child_failure(stdout, '', default_phase='owner')
    assert {key:value for key,value in report.items() if key in ('rpc_quota_reason','rpc_retry_after_seconds')} == expected
    assert report['rpc_http_status'] == 429 and report['rpc_error'] == 'http_rejected' and 'PRIVATE' not in stdout
    session.post.assert_called_once()


def test_execution_api_and_inner_sheet_rejections_keep_separate_http_statuses():
    session = Mock()
    session.post.return_value = SimpleNamespace(status_code=200, json=lambda: {'error':{'code':3, 'details':[
        {'errorMessage':'Error: review_read_unknown|http=429|status=RESOURCE_EXHAUSTED'}]}})
    port = OwnerReviewPort(session, 'synthetic-script-id', 'synthetic-deployment-id')
    with pytest.raises(StateError) as raised:
        port.cutover_columns('capacity_plan_derived_step', 'PRIVATE', 'PRIVATE', 'PRIVATE')
    report = failure(raised.value)
    assert report['rpc_http_status'] == 200 and report['rpc_error'] == 'remote_exception'
    assert report['sheets_read'] == {'http':429,'status':'RESOURCE_EXHAUSTED'}
    session.post.assert_called_once()


def test_429_retry_after_date_does_not_require_or_expose_an_error_body():
    session = Mock()
    session.post.return_value = SimpleNamespace(status_code=429,headers={
        'Date':'Sat, 26 Dec 2026 12:23:20 GMT','Retry-After':'Sat, 26 Dec 2026 12:23:50 GMT'},
        content=b'PRIVATE non-JSON response')
    port = OwnerReviewPort(session,'synthetic-script-id','synthetic-deployment-id')
    with pytest.raises(StateError) as raised:
        port.cutover_columns('capacity_plan_derived_step','PRIVATE','PRIVATE','PRIVATE')
    report = failure(raised.value)
    assert report['rpc_retry_after_seconds'] == 30 and 'rpc_quota_reason' not in report
    assert 'PRIVATE' not in json.dumps(report)
    session.post.assert_called_once()


def test_invalid_json_keeps_status_and_omits_unknown_action_and_body():
    session = Mock()
    session.post.return_value.status_code = 200
    session.post.return_value.json.side_effect = ValueError('PRIVATE response')
    port = OwnerReviewPort(session, 'synthetic-script-id', 'synthetic-deployment-id')
    with pytest.raises(StateError) as raised:
        port.cutover_columns('PRIVATE action', 'PRIVATE', 'PRIVATE', 'PRIVATE')
    report = failure(raised.value)
    assert report['rpc_operation'] == 'receiptHostedColumnCutover'
    assert report['rpc_http_status'] == 200
    assert report['rpc_error'] == 'invalid_response'
    assert 'PRIVATE' not in json.dumps(report)
    assert safe({'rpc_http_status': True, 'rpc_operation': 'PRIVATE', 'rpc_elapsed_ms': -1}) == {}
    session.post.assert_called_once()


def test_lost_real_claim_response_keeps_native_fence_and_ready_parent(monkeypatch):
    runtime,transport,ai,port,db,args,old_parent,entry,_,_=manual_rig(monkeypatch)
    review_only_plan(runtime,entry);runtime.stage_native(entry);rid=manual_register(port,entry)
    parent=ProductionLedger(MemoryTransport(initial_ledger(old_parent.binding)),old_parent.binding)
    before=deepcopy(db.rows);parent_raw=parent.payload;frozen=port.read(rid)['row'][:7]
    real_claim=port.claim;session=Mock()
    def post(*_,**kwargs):
        command=kwargs['json']['parameters'][0]
        real_claim(command['request_id'],command['before'])
        raise ReadTimeout('PRIVATE response lost after accepted claim')
    session.post.side_effect=post
    remote=OwnerReviewPort(session,'synthetic-script-id','synthetic-deployment-id')
    port.claim=remote.claim
    with pytest.raises(ReadTimeout):runtime.register(rid)
    state=runtime.owner.store.value['receipt_hosted_v1']
    assert state['requests'][rid]['state']=='started' and state['requests'][rid]['phase']=='registration'
    actual=port.read(rid)['row'];assert actual[:7]==frozen and actual[7:9]==['検証中','']
    with pytest.raises(StateError,match='unknown_no_retry'):runtime.owner.read()
    assert session.post.call_count==1 and db.rows==before and db.calls==ai.analyze_receipt.call_count==0
    assert parent.transport.read()==parent_raw and all(x['phase']=='ready' for x in parent.value['sources'].values())


def test_actual_script_traces_static_phases_and_no_private_payload():
    value=script([hosted('status')],http_ports=True)
    assert not value['errors']
    assert [x['phase'] for x in value['traces']]==['before_lock','locked','read_cases','read_cases_done','read_requests','read_requests_done','after_lock']
    assert all(set(x)=={'event','action','phase'} and x['event']=='hosted_command_phase' and x['action']=='status' for x in value['traces'])
    invalid=script([hosted('PRIVATE patient or credential')],http_ports=True)
    assert invalid['errors']==['hosted_command_forbidden'] and invalid['traces']==[]
