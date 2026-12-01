import json
import sys
from types import SimpleNamespace

import pytest
from unittest.mock import Mock
from google.genai.errors import APIError
from googleapiclient.errors import HttpError
from httplib2 import Response

from app import production_flow as flow, production_source as source
from app.drive_run_state import StateError
from app.production_run import execute_serial


@pytest.mark.parametrize('status,key', [(429,'gemini_quota_deferred'), (503,'gemini_unavailable_deferred')])
def test_deferred_receipt_cause_reaches_parent_as_counts_only(monkeypatch, status, key):
    monkeypatch.delenv('RECEIPT_CONFIRMATION_BINDING', raising=False)
    settings = SimpleNamespace(validate=Mock(), spreadsheet_id='synthetic-sheet',
                               receipt_drive_folder_id='synthetic-inbox', processed_drive_folder_id='synthetic-archive')
    monkeypatch.setattr(source, 'SheetsDB', Mock())
    monkeypatch.setattr(source, 'make_receipt_pipeline', Mock())
    def process(*args, progress, **kwargs):
        for _ in range(3):
            progress('receipt_processing', {'status':'deferred', 'gemini_api_status':status,
                                            'private':'must not escape'})
    monkeypatch.setattr(source, 'process_inbox', process)
    report = execute_serial({'receipts': lambda: source.receipts(settings, apply=True)})
    counts = report['sources']['receipts']['counts']
    assert counts['deferred'] == counts[key] == counts['found'] == 3
    assert counts['written'] == 0
    assert 'must not escape' not in json.dumps(report)


@pytest.mark.parametrize('error,expected',[
    (APIError(429, {'error':{'message':'private receipt'}}),'gemini_quota_rejected'),
    (APIError(403, {'error':{'message':'private receipt'}}),'gemini_auth_rejected'),
    (HttpError(Response({'status':'429'}),b'private receipt'),'google_api_quota_rejected'),
    (HttpError(Response({'status':'500'}),b'private receipt'),'google_api_request_failed'),
    (RuntimeError('receipt_preflight_source_changed'),'receipt_preflight_source_changed'),
    (RuntimeError('receipt_preflight_source_changed private receipt'),'source_execution_failed'),
    (ValueError('private receipt'),'source_invalid_data'),
    (TimeoutError('private receipt'),'source_timeout'),
    (ConnectionError('private receipt'),'source_connection_failed'),
    (KeyError('private receipt'),'source_internal_error'),
    (RuntimeError('receipt_response_invalid'),'receipt_response_invalid'),
])
def test_fixed_error_codes_survive_child_and_parent_without_private_details(monkeypatch,capsys,error,expected):
    def fail(*args,**kwargs):raise error
    monkeypatch.setattr(sys,'argv',['source','receipts','apply'])
    monkeypatch.setattr(source,'Settings',lambda:None)
    monkeypatch.setattr(source,'receipts',fail)
    with pytest.raises(SystemExit):source.main()
    output=capsys.readouterr().out
    value=json.loads(output);diagnostic=value.pop('receipt_diagnostic')
    assert value=={'failure':1,'error':expected}
    from app.receipt_execution_diagnostics import safe
    assert safe(diagnostic)==diagnostic and diagnostic['phase']=='context'
    assert diagnostic['site'].startswith('production_source.py:')
    assert 'private' not in output
    monkeypatch.setattr(flow.subprocess,'run',lambda *a,**k:SimpleNamespace(returncode=1,stdout=output,stderr=''))
    report=execute_serial({'receipts':lambda:flow.invoke('receipts',apply=True,env={})})
    assert report['sources']['receipts']['status']=='failed'
    assert report['sources']['receipts']['error']==expected
    assert report['sources']['aupay_card']['status']=='skipped'
    assert 'private' not in json.dumps(report)


def test_incomplete_scan_summary_prevents_normal_receipt_writes(monkeypatch,tmp_path):
    calls=[]
    def run(*args,**kwargs):
        calls.append(args)
        return SimpleNamespace(returncode=0,stdout='{"written":0}')
    monkeypatch.setattr(flow.subprocess,'run',run)
    with pytest.raises(StateError,match='^receipt_intake_summary_invalid$'):
        flow.invoke('receipts',apply=True,env={'RECEIPT_CONFIRMATION_BINDING':'synthetic','RUNNER_TEMP':str(tmp_path)})
    assert len(calls)==1


def test_child_timeout_output_never_reaches_parent_summary(monkeypatch):
    def run(*a,**k):raise flow.subprocess.TimeoutExpired('private-command',900,output='private receipt')
    monkeypatch.setattr(flow.subprocess,'run',run)
    report=execute_serial({'receipts':lambda:flow.invoke('receipts',apply=True,env={})})
    assert report['sources']['receipts']['error']=='source_command_timed_out'
    assert 'private' not in json.dumps(report)


@pytest.mark.parametrize('code', ['projection_drive_read_failed', 'projection_drive_write_unknown',
                                'projection_state_changed', 'projection_readback_failed'])
def test_projection_error_codes_are_fixed_and_unknown_text_is_suppressed(code):
    from app.monthly_projection import ProjectionError
    assert source.source_error_code(ProjectionError(code)) == code
    assert source.source_error_code(ProjectionError(code + ' private receipt')) == 'source_execution_failed'


def test_untrusted_child_diagnostics_cannot_leak_values(monkeypatch):
    payload = {'error': 'source_timeout', 'stage': 'private receipt', 'written': 2,
               'found': 'private receipt', 'failure': True, 'amount': 123, 'filename': 'private receipt'}
    monkeypatch.setattr(flow.subprocess, 'run', lambda *a, **k:
                        SimpleNamespace(returncode=1, stdout=json.dumps(payload),stderr=''))
    report = execute_serial({'receipts': lambda: flow.invoke('receipts', apply=True, env={})})
    assert report['sources']['receipts']['error'] == 'source_timeout'
    assert report['sources']['receipts']['counts'] == {}
    assert 'private' not in json.dumps(report)


def test_valid_stage_keeps_only_completed_integer_counts(monkeypatch):
    payload = {'error': 'source_timeout', 'stage': 'receipt_processing', 'written': 6,
               'found': 'private receipt', 'unchanged': -1, 'failure': True, 'amount': 123}
    monkeypatch.setattr(flow.subprocess, 'run', lambda *a, **k:
                        SimpleNamespace(returncode=1, stdout=json.dumps(payload),stderr=''))
    report = execute_serial({'receipts': lambda: flow.invoke('receipts', apply=True, env={})})
    outcome = report['sources']['receipts']
    assert outcome['stage'] == 'receipt_processing'
    assert outcome['counts'] == {'written': 6, 'failure': 1}
    assert 'private' not in json.dumps(report)


@pytest.mark.parametrize('error,expected',[(TimeoutError('PRIVATE'),'source_timeout'),
    (ConnectionError('PRIVATE'),'source_connection_failed'),(StateError('source_reconciliation_required'),'source_reconciliation_required'),
    (RuntimeError('PRIVATE'),'source_execution_failed')])
def test_missing_classic_httpx_never_masks_the_original_receipt_error(monkeypatch,capsys,error,expected):
    # Load the SDK's separate error family before removing only classic httpx.
    # Production SDK releases may use httpx2, while the old test extras supplied
    # httpx implicitly. Exercise the real CLI exception/JSON path, no network.
    from app.gemini_errors import is_gemini_api_error
    is_gemini_api_error(error)
    monkeypatch.setitem(sys.modules,'httpx',None)
    def fail(*a,**kw):raise error
    monkeypatch.setattr(source,'receipts',fail);monkeypatch.setattr(source,'Settings',lambda:None)
    monkeypatch.setattr(sys,'argv',['source','receipts','apply'])
    with pytest.raises(SystemExit) as stopped:source.main()
    output=capsys.readouterr().out;result=json.loads(output)
    assert stopped.value.code==1 and result['error']==expected and result['failure']==1
    assert result['receipt_diagnostic']['exception_class']==type(error).__name__
    assert result['receipt_diagnostic']['site'].startswith('production_source.py:')
    assert 'PRIVATE' not in output and 'ModuleNotFoundError' not in output
