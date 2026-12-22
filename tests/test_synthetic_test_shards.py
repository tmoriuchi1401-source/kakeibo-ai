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
    assert set(groups[0]).isdisjoint(groups[1])
    assert sorted([*groups[0],*groups[1]])==files
    assert groups==runner.partition(list(reversed(files)))
    assert abs(len(groups[0])-len(groups[1]))<=1


@pytest.mark.parametrize('codes',[(0,0),(1,0),(0,1)])
def test_two_children_keep_selection_failures_and_private_temp_isolation(monkeypatch,codes):
    calls=[]
    class Child:
        def __init__(self,args):self.args=args;self.code=codes[len(calls)];calls.append(args)
        def wait(self):return self.code
        def poll(self):return self.code
    monkeypatch.setattr(runner.subprocess,'Popen',Child)
    assert runner.run(runner.GENERAL,['tests/test_c.py','tests/test_a.py','tests/test_b.py'])==int(any(codes))
    assert len(calls)==2
    assert all(args[1:9]==['-m','pytest','-q','-x','--durations=25','--tb=short','-k',runner.GENERAL]for args in calls)
    starts=[args.index('--basetemp')for args in calls]
    assert calls[0][starts[0]+1]!=calls[1][starts[1]+1]
    assert sorted(file for args,index in zip(calls,starts)for file in args[index+2:])==['tests/test_a.py','tests/test_b.py','tests/test_c.py']


def test_sensitive_selection_stays_sequential_and_uses_existing_pytest_root(monkeypatch):
    calls=[]
    monkeypatch.setattr(runner.subprocess,'run',lambda args:(calls.append(args)or SimpleNamespace(returncode=7)))
    assert runner.run(runner.SENSITIVE,['tests/test_synthetic.py'])==7
    assert len(calls)==1 and calls[0][-2:]==['-k',runner.SENSITIVE]


@pytest.mark.parametrize('files',[[],['tests/test_a.py','tests/test_a.py']])
def test_missing_or_duplicate_inventory_fails_closed(files):
    with pytest.raises(ValueError):runner.partition(files)
