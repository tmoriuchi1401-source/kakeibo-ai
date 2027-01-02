"""Run the complete general selection on both hosted cores, without new jobs."""
from hashlib import sha256
from pathlib import Path
import os,subprocess,sys,tempfile,time

GENERAL='not payroll and not medical'
SENSITIVE='payroll or medical'
BATCHES=16
WORKERS=2
TIMED_INVENTORY='7f476a0eaf646fd78c61bf4cf900c3a0a8487b7e58167cdbcd3bafa5a91a9b40'
TIMED_ORDER=(11,16,13,2,9,12,14,1,8,15,3,10,5,7,6,4)
TIMED_ORDERS={
    TIMED_INVENTORY:TIMED_ORDER,
    'e6571a68e72047cfea89d52cce5db56707740416cda7235b5d94fa5c3318eea9':
        (16,11,14,2,12,9,1,15,13,8,3,10,5,7,6,4),  # #365: batch 16 measurement is a lower bound.
}


def partition(files):
    ordered=sorted(set(files))
    if len(ordered)!=len(files)or not ordered:raise ValueError('synthetic_test_inventory_invalid')
    # Small deterministic batches let an available core take the next batch
    # instead of waiting behind one long, fixed half of the test inventory.
    return [ordered[i::BATCHES]for i in range(min(BATCHES,len(ordered)))]


def launch_order(files):
    groups=list(enumerate(partition(files)))
    # Measurements apply only to the same inventory and batch membership.
    # Preserve each batch's ID and basetemp when changing its launch order.
    normalized_groups=[[Path(path).as_posix() for path in group] for _,group in groups]
    normalized=sorted(path for group in normalized_groups for path in group)
    inventory=sha256('\n'.join(normalized).encode('utf-8')).hexdigest()
    order=TIMED_ORDERS.get(inventory)
    if order is not None and normalized_groups==partition(normalized):
        return [groups[number-1] for number in order]
    return groups


def run(selection,files):
    if selection not in {GENERAL,SENSITIVE}:raise ValueError('synthetic_test_selection_invalid')
    base=[sys.executable,'-m','pytest','-q','-x','--durations=25','--tb=short','-k',selection]
    if selection==SENSITIVE:return subprocess.run(base).returncode
    groups=iter(launch_order(files));children=[];running=[];codes=[]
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
                    children.append(child);running.append((number,child,time.monotonic()))
                finished=[batch for batch in running if batch[1].poll()is not None]
                for batch in finished:
                    number,child,started=batch
                    code=child.wait()
                    print(f'Synthetic general batch {number+1} finished: code={code}, '
                          f'seconds={time.monotonic()-started:.2f}',flush=True)
                    codes.append(code);running.remove(batch)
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
