"""Every test file and the unchanged privacy selection reach exactly one child."""
from pathlib import Path
from types import SimpleNamespace
import importlib.util
import pytest

PATH=Path(__file__).resolve().parents[1]/'.github/scripts/run_synthetic_tests.py'
SPEC=importlib.util.spec_from_file_location('synthetic_test_runner',PATH)
runner=importlib.util.module_from_spec(SPEC);SPEC.loader.exec_module(runner)


def test_real_pytest_inventory_is_complete_disjoint_and_deterministic():
    root=PATH.parents[2]/'tests'
    files=sorted({str(p)for pattern in ('test_*.py','*_test.py')for p in root.rglob(pattern)})
    groups=runner.partition(files)
    assert len(groups)==runner.BATCHES
    assert sorted(file for group in groups for file in group)==files
    assert sum(map(len,groups))==len(set(file for group in groups for file in group))
    assert groups==runner.partition(list(reversed(files)))
    assert max(map(len,groups))-min(map(len,groups))<=1


def test_large_inventory_does_not_queue_twenty_seven_files_behind_one_slow_batch():
    files=[f'tests/test_{i:04}.py'for i in range(429)]
    groups=runner.partition(files)
    # The cancelled general CI had a final 26-file batch after the other
    # fifteen children had finished. Bound queued work without removing tests,
    # changing the privacy selection or adding hosted workers.
    assert max(map(len,groups))<=7
    assert sorted(file for group in groups for file in group)==files
    assert runner.WORKERS==2


@pytest.mark.parametrize('codes',[(0,0,0),(1,0,0),(0,1,0),(0,0,2),(0,5,0),(5,5,5)])
def test_all_batches_keep_selection_failures_and_private_temp_isolation(monkeypatch,codes):
    calls=[]
    class Child:
        def __init__(self,args):self.args=args;self.code=codes[len(calls)];calls.append(args)
        def wait(self):return self.code
        def poll(self):return self.code
    monkeypatch.setattr(runner.subprocess,'Popen',Child)
    assert runner.run(runner.GENERAL,['tests/test_c.py','tests/test_a.py','tests/test_b.py'])==(0 if 0 in codes and set(codes)<={0,5}else 1)
    assert len(calls)==3
    assert all(args[1:9]==['-m','pytest','-q','-x','--durations=25','--tb=short','-k',runner.GENERAL]for args in calls)
    starts=[args.index('--basetemp')for args in calls]
    assert len({args[index+1]for args,index in zip(calls,starts)})==3
    assert sorted(file for args,index in zip(calls,starts)for file in args[index+2:])==['tests/test_a.py','tests/test_b.py','tests/test_c.py']


def test_available_core_takes_next_batch_before_slow_batch_finishes(monkeypatch):
    calls=[];active=set();peak=0;queued_before_slow_finish=False
    class Child:
        def __init__(self,args):
            nonlocal peak,queued_before_slow_finish
            self.index=len(calls);self.polls=0;calls.append(args);active.add(self.index)
            peak=max(peak,len(active))
            if self.index>=2 and 0 in active:queued_before_slow_finish=True
        def poll(self):
            self.polls+=1
            if self.index==0 and self.polls<8:return None
            active.discard(self.index);return 0
        def wait(self):return 0
    monkeypatch.setattr(runner.subprocess,'Popen',Child)
    monkeypatch.setattr(runner.time,'sleep',lambda _:None)
    assert runner.run(runner.GENERAL,[f'tests/test_{i:02}.py'for i in range(80)])==0
    assert len(calls)==runner.BATCHES and peak==runner.WORKERS==2
    assert queued_before_slow_finish and not active


def test_launch_failure_terminates_and_reaps_existing_child(monkeypatch):
    children=[]
    class Child:
        def __init__(self,args):
            if children:raise OSError('synthetic launch failure')
            self.stopped=False;self.waited=False;children.append(self)
        def poll(self):return 0 if self.stopped else None
        def terminate(self):self.stopped=True
        def wait(self):self.waited=True;return 1
    monkeypatch.setattr(runner.subprocess,'Popen',Child)
    with pytest.raises(OSError):runner.run(runner.GENERAL,['tests/test_a.py','tests/test_b.py'])
    assert children[0].stopped and children[0].waited


def test_real_pytest_children_preserve_privacy_filter_and_empty_batch(tmp_path):
    general=tmp_path/'test_general_probe.py';medical=tmp_path/'test_medical_probe.py'
    general.write_text('def test_general_probe():\n    assert True\n',encoding='utf8')
    medical.write_text('def test_medical_probe():\n    raise AssertionError("sensitive selection reached general")\n',encoding='utf8')
    # The real second pytest exits 5 because the unchanged -k excludes it.
    # Dropping the privacy filter would run the assertion and fail this test.
    assert runner.run(runner.GENERAL,[str(general),str(medical)])==0


def test_sensitive_selection_stays_sequential_and_uses_existing_pytest_root(monkeypatch):
    calls=[]
    monkeypatch.setattr(runner.subprocess,'run',lambda args:(calls.append(args)or SimpleNamespace(returncode=7)))
    assert runner.run(runner.SENSITIVE,['tests/test_synthetic.py'])==7
    assert len(calls)==1 and calls[0][-2:]==['-k',runner.SENSITIVE]


@pytest.mark.parametrize('files',[[],['tests/test_a.py','tests/test_a.py']])
def test_missing_or_duplicate_inventory_fails_closed(files):
    with pytest.raises(ValueError):runner.partition(files)
