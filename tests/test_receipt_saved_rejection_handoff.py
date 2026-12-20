"""Saved returned rejections reach the native review without another AI call."""
from copy import deepcopy
import json
from unittest.mock import Mock

import pytest

from app import pdf_intake_production as production
from app.pdf_analysis_outcomes import finish,due,SEGMENTATION_POLICY_VERSION
from app.pdf_intake_authority import review_identity
from app.receipt_inbox_confirmation import complete_pdf_privacy
from app.receipt_work_window import WorkWindow,START_ENV,progress
from test_receipt_scan_pdf_reviews import rig


def saved(monkeypatch,cause='segmentation',elapsed=0,financial=False):
    runtime,_,ai,port,accounting,_,parent,service,db,_,unit_key,_,runner,plans,context=rig(monkeypatch,'normal')
    if financial:
        runtime.native_apply=runtime.owner.financial_apply=True
        whole=deepcopy(runtime.owner.store.value)
        whole['receipt_hosted_v1']['financial_write_enabled']=True;runtime.owner.store.save(whole)
    native=service.store.load()
    for record in native['pages'].values():
        page=record['page'];page['automatic_classification']='normal'
        page['automatic_reason']='normal_receipt_evidence';page['review_identity']=review_identity(page)
    key,other=[k for k,p in native['pages'].items()if k!=unit_key]
    reserved=deepcopy(native['pages'][key]);reserved['status']='analysis_started'
    report=dict(status='receipt_segmentation_review',gemini_calls=2,gemini_responses=2,
        reason_codes=['receipt_positions_changed'],segmentation_policy_version=SEGMENTATION_POLICY_VERSION)
    if cause=='schema':
        report=dict(status='analysis_failed',gemini_calls=1,gemini_responses=1,
            analysis_diagnostic=dict(failure_kind='response_schema',failure_stage='response_schema'))
    elif cause=='503':
        report=dict(status='analysis_failed',gemini_calls=1,gemini_responses=0,
            analysis_diagnostic=dict(failure_kind='gemini_api',failure_stage='api',http_status=503))
    elif cause=='old_spatial':report.pop('segmentation_policy_version')
    native['pages'][key]=finish(reserved,report,10000)
    native['pages'][other]['status']='intentionally_skipped'
    native['generation']+=1;service.store.save(native)
    assert complete_pdf_privacy(plans[0],list(native['pages'].values()))
    now=[elapsed]
    monkeypatch.setattr(production,'time',lambda:10001)
    monkeypatch.setattr(production,'monotonic',lambda:now[0])
    runtime.work_window=context.work_window=WorkWindow({START_ENV:'0'},db=db,clock=lambda:now[0])
    runtime.defer_pdf_projection=True;context.process_started=0
    context.source=Mock(side_effect=AssertionError('Saved review does not repeat the context PDF download'))
    runner.analyze=Mock(side_effect=AssertionError('Returned review cannot replay AI'))
    return runtime,port,ai,accounting,parent,service,db,runner,plans,context,key,other


@pytest.mark.parametrize('elapsed,expected',[(0,1),(500,1),(660,1),(721,0)])
@pytest.mark.parametrize('cause',['segmentation','schema'])
@pytest.mark.parametrize('financial',[False,True])
def test_saved_rejection_resumes_only_its_existing_review_purpose(monkeypatch,elapsed,expected,cause,financial):
    runtime,port,ai,accounting,parent,service,db,runner,plans,context,key,_=saved(monkeypatch,cause,elapsed,financial)
    before=deepcopy((runtime.owner.store.value,service.store.load(),db.data,parent.value))
    assert not due(service.store.load()['pages'][key],10001)
    result=production.process(context,None,plans,apply=True,financial_write=financial,
                              unified_runtime=runtime,work_kind='remaining')
    assert result['written']==0 and (runtime.owner.store.value,service.store.load(),db.data,parent.value)==before
    context.source.assert_not_called();runner.analyze.assert_not_called()
    assert runtime.flush_pdf_projections()['unified_cases']==expected
    assert (service.store.load(),db.data,parent.value)==before[1:] and not db.writes
    assert ai.analyze_receipt.call_count==accounting.calls==0
    assert progress(runtime.owner.store.value)==progress(before[0])
    if expected:
        entry=json.loads(port.state['cases'][-1][4])
        assert entry['kind']=='pdf_structure'and entry['native_ref']['key']==plans[0]['source_id']
        requests=deepcopy(runtime.owner.store.value['receipt_hosted_v1']['requests'])
        assert len(requests)==1 and all(v['state']=='draft'for v in requests.values())
        again=production.process(context,None,plans,apply=True,financial_write=financial,
                                 unified_runtime=runtime,work_kind='remaining')
        assert again['written']==0 and runtime.flush_pdf_projections()['unified_cases']==0
        assert runtime.owner.store.value['receipt_hosted_v1']['requests']==requests
        assert port.calls.count('intake')==1


@pytest.mark.parametrize('cause',['503','old_spatial'])
def test_retry_pause_and_prior_spatial_policy_are_not_projection_replay_permission(monkeypatch,cause):
    runtime,port,_,_,parent,service,db,runner,plans,context,key,_=saved(monkeypatch,cause,500)
    before=deepcopy((runtime.owner.store.value,service.store.load(),db.data,parent.value))
    assert due(service.store.load()['pages'][key],10001)is(cause=='old_spatial')
    production.process(context,None,plans,apply=True,financial_write=False,unified_runtime=runtime,work_kind='remaining')
    assert runtime.flush_pdf_projections()['unified_cases']==0 and 'intake'not in port.calls
    assert (runtime.owner.store.value,service.store.load(),db.data,parent.value)==before
    context.source.assert_not_called();runner.analyze.assert_not_called()


def test_other_unknown_page_retains_source_fence_without_review_or_ai_replay(monkeypatch):
    runtime,port,_,_,parent,service,db,runner,plans,context,_,other=saved(monkeypatch)
    native=service.store.load();native['pages'][other]['status']='analysis_started'
    native['generation']+=1;service.store.save(native)
    before=deepcopy((runtime.owner.store.value,service.store.load(),db.data,parent.value))
    production.process(context,None,plans,apply=True,financial_write=False,unified_runtime=runtime,work_kind='remaining')
    assert runtime.flush_pdf_projections()['unified_cases']==0 and 'intake'not in port.calls
    assert (runtime.owner.store.value,service.store.load(),db.data,parent.value)==before
    context.source.assert_not_called();runner.analyze.assert_not_called()


def test_old_structure_case_and_input_identity_are_not_rearmed(monkeypatch):
    from app.receipt_purpose_owner import make_pdf_case,stage
    runtime,port,_,_,parent,service,db,runner,plans,context,_,_=saved(monkeypatch)
    entry=make_pdf_case(service,'pdf_structure',plans[0]['source_id']);stage(runtime,entry,ordinary_question=True)
    state=runtime.owner.read();state['requests'][entry['request_id']]['native_ref']['snapshot_digest']='f'*64
    runtime.owner.save(state)
    before=deepcopy((runtime.owner.store.value,service.store.load(),db.data,parent.value))
    production.process(context,None,plans,apply=True,financial_write=False,unified_runtime=runtime,work_kind='remaining')
    assert runtime.flush_pdf_projections()['unified_cases']==0 and port.calls.count('intake')==1
    assert (runtime.owner.store.value,service.store.load(),db.data,parent.value)==before
    context.source.assert_not_called();runner.analyze.assert_not_called()
