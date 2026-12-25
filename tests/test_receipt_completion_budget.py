"""Completion room is not new-work authority; timeout diagnostics stay private."""
from types import SimpleNamespace
import subprocess
import pytest
from app import production_flow as flow,receipt_timing as timing
from app.receipt_work_window import WorkWindow,START_ENV,STAGE_RESERVE_SECONDS
from app.drive_run_state import StateError


@pytest.mark.parametrize('elapsed',[840,930,1100,1799,1800])
def test_late_window_cannot_start_any_stage(elapsed):
    window=WorkWindow({START_ENV:'0'},clock=lambda:elapsed)
    assert not any(window.can_start(stage)for stage in STAGE_RESERVE_SECONDS)


@pytest.mark.parametrize('source',['amazon','bank','aupay_card','paypay','expenses_refresh','receipt_reimport','receipts','receipt_confirmation'])
def test_other_sources_keep_existing_hard_timeout(monkeypatch,source):
    child=lambda *args,**kwargs:SimpleNamespace(returncode=0,stdout='{"written":0}',stderr='')
    from unittest.mock import Mock
    run=Mock(side_effect=child);monkeypatch.setattr(flow.subprocess,'run',run)
    flow.invoke(source,apply=False,env={})
    assert run.call_args.kwargs['timeout']==900


@pytest.mark.parametrize('source',['receipts','receipt_confirmation'])
@pytest.mark.parametrize('binary',[False,True])
def test_hard_timeout_forwards_only_strict_numeric_timing(monkeypatch,capsys,source,binary):
    monkeypatch.setattr(flow,'monotonic',lambda:0)
    monkeypatch.setattr('app.receipt_work_window.monotonic',lambda:0)
    lines=[];observer=timing.Observer('execution',emit=lines.append)
    observer.record('capacity_plan',elapsed_ms=123,exclusive_ms=123)
    observer.record('capacity_recheck',event_type='start',outcome='started')
    payload='PRIVATE-OWNER@example.invalid SECRET INPUT\n'+'\n'.join(lines)+'\n'+lines[1]+' private_field=SECRET\n'
    def fail(*args,**kwargs):
        assert kwargs['timeout']==1800
        raise subprocess.TimeoutExpired(args[0],kwargs['timeout'],output='PRIVATE-STDOUT',stderr=payload.encode()if binary else payload)
    monkeypatch.setattr(flow.subprocess,'run',fail)
    with pytest.raises(StateError,match='source_command_timed_out'):flow.invoke(source,apply=False,env={START_ENV:'0'})
    captured=capsys.readouterr()
    assert captured.out=='' and captured.err.splitlines()==lines
    assert 'PRIVATE'not in captured.err and 'SECRET'not in captured.err
