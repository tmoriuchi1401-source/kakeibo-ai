"""Run the complete general selection on both hosted cores, without new jobs."""
from pathlib import Path
import os,subprocess,sys,tempfile

GENERAL='not payroll and not medical'
SENSITIVE='payroll or medical'


def partition(files):
    ordered=sorted(set(files))
    if len(ordered)!=len(files)or not ordered:raise ValueError('synthetic_test_inventory_invalid')
    return [ordered[::2],ordered[1::2]]


def run(selection,files):
    if selection not in {GENERAL,SENSITIVE}:raise ValueError('synthetic_test_selection_invalid')
    base=[sys.executable,'-m','pytest','-q','-x','--durations=25','--tb=short','-k',selection]
    if selection==SENSITIVE:return subprocess.run(base).returncode
    groups=partition(files);children=[]
    with tempfile.TemporaryDirectory(prefix='kakeibo-synthetic-shards-')as directory:
        try:
            for number,group in enumerate(groups):
                if not group:continue
                print(f'Synthetic general shard {number+1}: {len(group)} files',flush=True)
                children.append(subprocess.Popen([*base,'--basetemp',str(Path(directory)/str(number)),*group]))
            codes=[child.wait()for child in children]
            return 1 if any(code!=0 for code in codes)else 0
        finally:
            for child in children:
                if child.poll()is None:child.terminate();child.wait()


def main():
    # pytest.ini already defines this sole test root and the default patterns.
    root=Path('tests')
    files=sorted({str(path)for pattern in ('test_*.py','*_test.py')for path in root.rglob(pattern)})
    return run(os.environ['TEST_SELECTION'],files)


if __name__=='__main__':raise SystemExit(main())
