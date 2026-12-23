"""Run the complete general selection on both hosted cores, without new jobs."""
from pathlib import Path
import os,subprocess,sys,tempfile,time

GENERAL='not payroll and not medical'
SENSITIVE='payroll or medical'
BATCHES=16
WORKERS=2


def partition(files):
    ordered=sorted(set(files))
    if len(ordered)!=len(files)or not ordered:raise ValueError('synthetic_test_inventory_invalid')
    # Small deterministic batches let an available core take the next batch
    # instead of waiting behind one long, fixed half of the test inventory.
    return [ordered[i::BATCHES]for i in range(min(BATCHES,len(ordered)))]


def run(selection,files):
    if selection not in {GENERAL,SENSITIVE}:raise ValueError('synthetic_test_selection_invalid')
    base=[sys.executable,'-m','pytest','-q','-x','--durations=25','--tb=short','-k',selection]
    if selection==SENSITIVE:return subprocess.run(base).returncode
    groups=iter(enumerate(partition(files)));children=[];running=[];codes=[]
    with tempfile.TemporaryDirectory(prefix='kakeibo-synthetic-shards-')as directory:
        try:
            exhausted=False
            while running or not exhausted:
                while len(running)<WORKERS and not exhausted:
                    following=next(groups,None)
                    if following is None:exhausted=True;break
                    number,group=following
                    print(f'Synthetic general batch {number+1}: {len(group)} files',flush=True)
                    child=subprocess.Popen([*base,'--basetemp',str(Path(directory)/str(number)),*group])
                    children.append(child);running.append(child)
                finished=[child for child in running if child.poll()is not None]
                for child in finished:codes.append(child.wait());running.remove(child)
                if running and not finished:time.sleep(.1)
            # A batch can contain only tests excluded by the unchanged -k
            # privacy selection. Pytest's 5 is then empty, never a test pass.
            # Require actual selected tests somewhere and reject every error.
            return 0 if 0 in codes and all(code in {0,5}for code in codes)else 1
        finally:
            for child in children:
                if child.poll()is None:child.terminate();child.wait()


def main():
    # pytest.ini already defines this sole test root and the default patterns.
    root=Path('tests')
    files=sorted({str(path)for pattern in ('test_*.py','*_test.py')for path in root.rglob(pattern)})
    return run(os.environ['TEST_SELECTION'],files)


if __name__=='__main__':raise SystemExit(main())
