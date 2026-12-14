"""Existing page runner -> existing parent count summary; no private output/replay."""
from copy import deepcopy
from hashlib import sha256
import json
from types import SimpleNamespace
from unittest.mock import Mock
import pytest

from app import pdf_intake_production as production
from app.drive_run_state import StateError
from app.pdf_intake_runner import PageIntake
from app.pdf_intake_registry import RegistryStore
from app.pdf_intake_authority import review_identity
from app.page_receipt_model import SourceRef,PageUnit,stable_page
from app.production_run import execute_serial
from app.receipt_execution_diagnostics import pdf_hold_counts,PDF_HOLD_COUNTS
from test_pdf_intake_registry import Memory
from test_pdf_intake_authority import RAW
from test_pdf_intake_runner import DB


@pytest.mark.parametrize('status,calls,expected',[
    ('analysis_failed',1,'pdf_hold_analysis_failed'),
    ('privacy_blocked',0,'pdf_hold_privacy_blocked'),
    ('receipt_segmentation_review',2,'pdf_hold_receipt_segmentation_review'),
    ('PRIVATE',2,'pdf_analysis_other_status'),
])
def test_actual_runner_to_parent_preserves_only_safe_counts_and_unknown_fence(monkeypatch,status,calls,expected):
    source=SourceRef(source_file_id='synthetic-pdf',source_content_hash=sha256(RAW).hexdigest(),page_count=1)
    page=PageUnit(source=source,page_number=1,stable_page_identity=stable_page(source,1),
        automatic_classification='normal',automatic_reason='normal_receipt_evidence',
        observation_complete=True,extraction_status='extracted',observation_render_hash='a'*64,
        review_identity='0'*64,authority_revision=1).model_dump()
    page['review_identity']=review_identity(page)
    store=RegistryStore(Memory(),'anchor');key=store.register(page);before=deepcopy(store.load());db=DB()
    report=dict(status=status,units=[],gemini_calls=calls,original='PRIVATE',ocr='PRIVATE',
        analysis_diagnostic=dict(failure_stage='api',failure_kind='gemini_api',http_status=400,
            api_reason_labels=['invalid_request','PRIVATE','response_format','response_format'],message='PRIVATE'))
    run=Mock(return_value=report)
    def readonly(load_page,load_source,load_grant,analyzer,*a,**k):
        def request(*a,**k):
            if calls:analyzer.permission(PageUnit.model_validate(page),b'synthetic')
            return run(*a,**k)
        return SimpleNamespace(run=request)
    monkeypatch.setattr('app.page_receipt_readonly.ReadonlyPageReceipts',readonly)
    monkeypatch.setattr('app.page_receipt_ai.authorize_payload',lambda *a,**k:{'payload_sha256':'synthetic'})
    factory=Mock(side_effect=lambda permission:SimpleNamespace(permission=permission))
    runner=PageIntake(store,lambda _:RAW,db,SimpleNamespace(verify=Mock(side_effect=AssertionError('no proof issuer'))),factory)
    runner.gate=lambda:SimpleNamespace(authorize=lambda *_:None)
    projection=SimpleNamespace(pending=Mock())
    monkeypatch.setattr(production,'Projection',lambda _:projection)
    monkeypatch.setattr(production,'page_count',lambda _:1)
    context=SimpleNamespace(store=store,source=lambda _:RAW,runner=lambda _:runner)
    plan=dict(source_id=source.source_file_id,sha256=source.source_content_hash,page_count=1)
    result=production.process(context,None,[plan],apply=True,financial_write=False)
    summary=execute_serial({'receipts':lambda:result},receipts_only=True)
    counts=summary['sources']['receipts']['counts']
    assert summary['success'] and counts[expected]==counts['pdf_analysis_held']==1
    assert counts['pdf_analysis_requests']==calls and counts['pdf_api_400']==1
    assert counts['pdf_stage_api']==counts['pdf_failure_gemini_api']==1
    assert counts['pdf_reason_invalid_request']==counts['pdf_reason_response_format']==1
    assert 'PRIVATE'not in json.dumps(summary) and db.writes==[]
    after=store.load();expected_state=deepcopy(before)
    if calls:expected_state['generation']+=1;expected_state['pages'][key]['status']='analysis_started'
    assert after==expected_state and after['pages'][key]['analysis']==before['pages'][key]['analysis']=={} and after['pages'][key]['units']=={}
    if calls:
        with pytest.raises(StateError,match='analysis_unknown_no_retry'):runner.analyze(key)
    assert run.call_count==factory.call_count==1 and db.writes==[]
    projection.pending.assert_called_once_with(key)


@pytest.mark.parametrize('report',[
    {'status':[], 'gemini_calls':True, 'analysis_diagnostic':{'http_status':True,'failure_stage':['PRIVATE'],'api_reason_labels':['PRIVATE',{},1]}},
    {'status':'PRIVATE','gemini_calls':999999,'analysis_diagnostic':'PRIVATE'},
    {'status':'analysis_failed','gemini_calls':-1,'analysis_diagnostic':{'http_status':999,'failure_kind':'PRIVATE'}},
])
def test_malformed_diagnostic_never_publishes_values_or_unbounded_counts(report):
    result=pdf_hold_counts(report)
    assert set(result)<=PDF_HOLD_COUNTS and 'PRIVATE'not in json.dumps(result)
    assert all(type(v)is int and 0<=v<=2 for v in result.values())
    assert 'pdf_analysis_requests'not in result
