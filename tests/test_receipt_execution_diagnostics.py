"""Synthetic reproduction of an opaque failed child and its parent fence."""
from copy import deepcopy
import json
from types import SimpleNamespace

import pytest

from app import production_flow as flow
from app.drive_run_state import StateBinding,StateError
from app.production_ledger import ProductionLedger,initial_ledger
from app.production_run import SourceFailure,execute_serial
from app.receipt_execution_diagnostics import safe,child_failure
from test_receipt_reimport_production import MemoryTransport


def test_opaque_receipt_process_failure_retains_the_same_pending_and_safe_cause(monkeypatch,tmp_path):
    binding=StateBinding('production_run','synthetic-sheet','synthetic-folder','synthetic-parent')
    transport=MemoryTransport(initial_ledger(binding));ledger=ProductionLedger(transport,binding)
    before=deepcopy(ledger.value)
    private='SYNTHETIC_TOKEN_AND_PATIENT_TEXT'
    stderr=('KAKEIBO_RECEIPT_PHASE:owner\nTraceback (most recent call last):\n'
        '  File "/private/app/receipt_hosted_review.py", line 72, in open_review\n'
        'RefreshError: '+private)
    monkeypatch.setattr(flow.subprocess,'run',lambda *a,**k:SimpleNamespace(returncode=1,stdout='',stderr=stderr))
    runners=flow.assemble({},tmp_path,apply=True,bank_apply=False,ledger=ledger)
    report=execute_serial(runners,history=before['sources'],selected_sources=frozenset({'receipts'}))
    assert not report['success']
    outcome=report['sources']['receipts']
    assert outcome['error']=='source_command_failed'
    assert outcome['receipt_diagnostic']==dict(phase='owner',exception_class='RefreshError',site='receipt_hosted_review.py:72')
    assert private not in json.dumps(report) and '/private/' not in json.dumps(report)
    current=ProductionLedger(transport,binding).value
    assert current['generation']==before['generation']+2
    assert current['sources']['receipts']['phase']=='pending' and current['sources']['receipts']['attempt']
    assert current['sources']['receipts']['error']=='source_execution_failed'
    assert all(current['sources'][s]==r for s,r in before['sources'].items() if s!='receipts')
    with pytest.raises(StateError,match='source_reconciliation_required'):
        flow.verify_source_readiness({},current['sources'])


def test_failed_json_diagnostic_is_allowlisted_even_with_private_stdout_noise(monkeypatch):
    body=dict(failure=1,error='source_execution_failed',receipt_diagnostic=dict(
        phase='pdf_owner',exception_class='HttpError',site='pdf_intake_registry.py:123',private='SECRET'))
    monkeypatch.setattr(flow.subprocess,'run',lambda *a,**k:SimpleNamespace(
        returncode=1,stdout='PRIVATE SDK LOG\n'+json.dumps(body),stderr='PRIVATE TOKEN'))
    with pytest.raises(SourceFailure) as raised:flow.invoke('receipts',apply=True,env={})
    report=raised.value.report()
    assert report['receipt_diagnostic']==dict(phase='pdf_owner',exception_class='HttpError',site='pdf_intake_registry.py:123')
    assert 'PRIVATE' not in json.dumps(report) and 'SECRET' not in json.dumps(report)


@pytest.mark.parametrize('phase',[False,True])
def test_safe_error_json_without_stage_keeps_receipt_diagnostic_in_parent(monkeypatch,tmp_path,phase):
    body=json.dumps(dict(failure=1,error='state_drive_read_failed'))
    stderr=('KAKEIBO_RECEIPT_PHASE:readback\n'if phase else'')+'StateError: PRIVATE_INPUT_AND_TOKEN'
    monkeypatch.setattr(flow.subprocess,'run',lambda *a,**k:SimpleNamespace(returncode=1,stdout=body,stderr=stderr))
    binding=StateBinding('production_run','synthetic-sheet','synthetic-folder','synthetic-parent')
    ledger=ProductionLedger(MemoryTransport(initial_ledger(binding)),binding)
    runners=flow.assemble({},tmp_path,apply=True,bank_apply=False,ledger=ledger)
    result=execute_serial(runners,selected_sources=frozenset({'receipts'}))
    outcome=result['sources']['receipts']
    assert outcome['status']=='failed'and outcome['error']=='state_drive_read_failed'
    assert outcome['stage']=='receipt_preflight'
    assert outcome['receipt_diagnostic']==dict(phase='readback'if phase else'context',exception_class='StateError')
    assert 'PRIVATE'not in json.dumps(result)and 'TOKEN'not in json.dumps(result)


@pytest.mark.parametrize('value',[None,[],{},dict(phase=[],exception_class={},site='private.py:5'),
    dict(phase='patient',exception_class='SYNTHETIC',site='/private/sheets.py:3')])
def test_untrusted_failure_fields_never_become_diagnostic_text(value):assert safe(value)=={}


def test_undeclared_phases_and_non_app_paths_are_not_published():
    assert child_failure('', 'KAKEIBO_RECEIPT_PHASE:owner:SECRET\n  File "/private/credentials.py", line 9, in refresh\nValueError: SECRET',
        default_phase='context')==dict(phase='context',exception_class='ValueError')


def test_noisy_child_success_remains_rejected(monkeypatch):
    monkeypatch.setattr(flow.subprocess,'run',lambda *a,**k:SimpleNamespace(returncode=0,stdout='PRIVATE\n{"written":0}',stderr=''))
    with pytest.raises(StateError,match='source_result_invalid'):flow.invoke('receipts',apply=True,env={})


@pytest.mark.parametrize('status,code',[('RESOURCE_EXHAUSTED',429),('UNAVAILABLE',503),('PERMISSION_DENIED',403)])
def test_real_script_http_read_rejection_publishes_only_status_without_business_message(status,code):
    from test_receipt_hosted_connection import script,hosted
    from app.receipt_execution_diagnostics import remote_sheet_read
    reply=script([hosted('status')],http_ports=True,read_http_fault=code,read_http_status=status)
    assert reply['writes']==0 and len(reply['errors'])==1
    detail=[dict(errorMessage='Error: '+reply['errors'][0])]
    result=remote_sheet_read(detail)
    assert result==dict(http=code,status=status)
    assert safe(dict(sheets_read=result,private='SECRET'))==dict(sheets_read=result)
    assert remote_sheet_read([dict(errorMessage='review_read_unknown|http=429|status=PATIENT')])=={}
    assert 'private' not in json.dumps(reply['errors'])
