"""Existing review handoff at a shared-window boundary; invented data only."""
from copy import deepcopy
from unittest.mock import Mock

import pytest

from app import pdf_intake_production as production
from app.receipt_work_window import WorkWindow,START_ENV
from app.drive_run_state import StateError
from test_receipt_scan_pdf_reviews import rig


def pending(monkeypatch,*,financial=False):
    runtime,_,ai,port,accounting,_,parent,service,db,_,key,uid,runner,plans,context=rig(monkeypatch)
    if financial:
        runtime.native_apply=runtime.owner.financial_apply=True
        whole=deepcopy(runtime.owner.store.value)
        whole['receipt_hosted_v1']['financial_write_enabled']=True
        runtime.owner.store.save(whole)
    native=service.store.load()
    for page_key,page in native['pages'].items():
        if page_key!=key:page['status']='intentionally_skipped'
    native['generation']+=1;service.store.save(native)
    now=[0]
    monkeypatch.setattr(production,'monotonic',lambda:now[0])
    runtime.work_window=context.work_window=WorkWindow({START_ENV:'0'},db=db,clock=lambda:now[0])
    runtime.defer_pdf_projection=True;context.process_started=0
    runner.analyze=Mock(side_effect=AssertionError('Saved analysis cannot be sent again'))
    before=deepcopy((service.store.load(),db.data,parent.value))
    result=production.process(context,None,plans,apply=True,financial_write=financial,
                              unified_runtime=runtime)
    assert result['written']==0 and len(runtime.pending_pdf_projections)==1
    assert runtime.pending_pdf_projections[0].targets=={('pdf_accounting',uid)}
    return runtime,port,ai,accounting,service,db,parent,runner,now,before


@pytest.mark.parametrize('elapsed,expected',[(500,1),(660,1),(719.999,1),(720,0),(720.001,0)])
@pytest.mark.parametrize('financial',[False,True])
def test_saved_exception_uses_remaining_finish_reserve_and_stages_once(monkeypatch,elapsed,expected,financial):
    runtime,port,ai,accounting,service,db,parent,runner,now,before=pending(monkeypatch,financial=financial)
    projection=runtime.pending_pdf_projections[0]
    old_requests=deepcopy(runtime.owner.store.value['receipt_hosted_v1']['requests'])
    now[0]=elapsed
    answer=runtime.flush_pdf_projections()
    assert answer['unified_cases']==expected and port.calls.count('intake')==expected
    assert (service.store.load(),db.data,parent.value)==before and not db.writes
    assert accounting.calls==ai.analyze_receipt.call_count==0
    runner.analyze.assert_not_called()
    requests=deepcopy(runtime.owner.store.value['receipt_hosted_v1']['requests'])
    assert all(requests[rid]==value for rid,value in old_requests.items())
    runtime.pending_pdf_projections=[projection]
    assert runtime.flush_pdf_projections()['unified_cases']==0
    assert runtime.owner.store.value['receipt_hosted_v1']['requests']==requests
    assert port.calls.count('intake')==expected


def second_target(projection,service):
    native=service.store.load()
    key=next(k for k,p in native['pages'].items()if not p['units'])
    native['pages'][key]['status']='observed';native['generation']+=1
    service.store.save(native);projection.pending(key)
    assert len(projection.targets)==2


def test_exhausted_read_budget_defers_even_when_time_remains(monkeypatch):
    runtime,port,_,_,service,db,parent,_,now,before=pending(monkeypatch)
    db.sheet_read_metrics=lambda:dict(attempts=220)
    now[0]=500
    old=deepcopy(runtime.owner.store.value)
    # Exercise the inner guard as well as the worker's outer admission.
    projection=runtime.pending_pdf_projections[0]
    assert projection.flush()==0 and projection.deferred==1
    assert runtime.flush_pdf_projections()['unified_cases']==0
    assert runtime.owner.store.value==old and 'intake'not in port.calls
    assert (service.store.load(),db.data,parent.value)==before and not db.writes


@pytest.mark.parametrize('exhaust',['time','read_budget'])
def test_admission_is_rechecked_after_existing_inter_case_pacing(monkeypatch,exhaust):
    runtime,port,ai,accounting,service,db,parent,_,now,_=pending(monkeypatch)
    projection=runtime.pending_pdf_projections[0];second_target(projection,service)
    before=deepcopy((service.store.load(),db.data,parent.value))
    metrics={'attempts':0};db.sheet_read_metrics=lambda:metrics
    def paced():
        if exhaust=='time':now[0]=721
        else:metrics['attempts']=220
    projection.case_pacer=paced;now[0]=500
    assert runtime.flush_pdf_projections()['unified_cases']==1
    assert port.calls.count('intake')==1
    requests=deepcopy(runtime.owner.store.value['receipt_hosted_v1']['requests'])
    assert len(requests)==1 and all(v['state']=='draft'for v in requests.values())
    assert (service.store.load(),db.data,parent.value)==before and not db.writes
    assert accounting.calls==ai.analyze_receipt.call_count==0
    # A later ordinary window handles only the remaining case, without replay.
    now[0]=500;metrics['attempts']=0;projection.case_pacer=None
    runtime.pending_pdf_projections=[projection]
    assert runtime.flush_pdf_projections()['unified_cases']==1
    current=runtime.owner.store.value['receipt_hosted_v1']['requests']
    assert all(current[rid]==value for rid,value in requests.items())
    assert len(current)==2 and port.calls.count('intake')==2
    assert (service.store.load(),db.data,parent.value)==before and not db.writes


def test_started_intake_finishes_readback_after_clock_and_read_budget_expire(monkeypatch):
    runtime,port,ai,accounting,service,db,parent,_,now,_=pending(monkeypatch)
    projection=runtime.pending_pdf_projections[0];second_target(projection,service)
    before=deepcopy((service.store.load(),db.data,parent.value))
    metrics={'attempts':0};db.sheet_read_metrics=lambda:metrics
    intake=port.intake
    def slow(*args,**kwargs):
        result=intake(*args,**kwargs)
        now[0]=841;metrics['attempts']=220
        return result
    port.intake=slow;now[0]=700
    assert runtime.flush_pdf_projections()['unified_cases']==1
    requests=runtime.owner.store.value['receipt_hosted_v1']['requests']
    assert len(requests)==1 and all(v['state']=='draft'for v in requests.values())
    assert port.calls.count('intake')==1 and projection.deferred==1
    assert (service.store.load(),db.data,parent.value)==before and not db.writes
    assert accounting.calls==ai.analyze_receipt.call_count==0


def test_late_admission_never_substitutes_for_fresh_whole_original_ownership(monkeypatch):
    runtime,port,_,_,service,db,parent,_,now,before=pending(monkeypatch)
    runtime.source_owner_check.return_value=True;now[0]=500
    old=deepcopy(runtime.owner.store.value)
    with pytest.raises(StateError):runtime.flush_pdf_projections()
    assert runtime.owner.store.value==old and 'intake'not in port.calls
    assert (service.store.load(),db.data,parent.value)==before and not db.writes


@pytest.mark.parametrize('exhaust',['time','read_budget'])
def test_slow_preflight_defers_before_started_native_request(monkeypatch,exhaust):
    runtime,port,ai,accounting,service,db,parent,_,now,before=pending(monkeypatch)
    projection=runtime.pending_pdf_projections[0]
    original=deepcopy(runtime.owner.store.value)
    metrics={'attempts':0};db.sheet_read_metrics=lambda:metrics
    status=port.status
    def slow():
        result=status()
        if exhaust=='time':now[0]=721
        else:metrics['attempts']=220
        return result
    port.status=slow;now[0]=500
    assert projection.flush()==0 and projection.budget_deferred==1 and projection.deferred==1
    assert runtime.owner.store.value==original and 'intake'not in port.calls
    assert (service.store.load(),db.data,parent.value)==before and not db.writes
    assert accounting.calls==ai.analyze_receipt.call_count==0


def test_admitted_intake_commits_past_old_child_timeout_without_starting_next(monkeypatch):
    runtime,port,ai,accounting,service,db,parent,_,now,before=pending(monkeypatch)
    projection=runtime.pending_pdf_projections[0];second_target(projection,service)
    before=deepcopy((service.store.load(),db.data,parent.value))
    intake=port.intake
    def slow(*args,**kwargs):
        result=intake(*args,**kwargs);now[0]=1100;return result
    port.intake=slow;now[0]=700
    assert projection.flush()==1 and projection.deferred==1
    assert port.calls.count('intake')==1
    assert all(r['state']=='draft'for r in runtime.owner.store.value['receipt_hosted_v1']['requests'].values())
    assert (service.store.load(),db.data,parent.value)==before and not db.writes
    assert accounting.calls==ai.analyze_receipt.call_count==0
