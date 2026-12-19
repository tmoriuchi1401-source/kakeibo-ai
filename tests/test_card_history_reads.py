"""Read budget and changed-epoch rejection on invented immutable documents."""
from copy import deepcopy
from collections import Counter
from pathlib import Path
import subprocess
import sys

import pytest

from app.aupay_card_history_reads import HistoryProofReads
from app import aupay_card_incremental_guard as guard
from app import aupay_card_december_no_write as fixed
from app import aupay_card_incremental_recovery as recovery
from test_card_december_no_write import FixedGitHub
from test_aupay_card_incremental_apply import env


class API:
    def __init__(self):
        self.calls = Counter()
        self.run = dict(id=7,head_sha='a'*40,run_attempt=1,status='completed',conclusion='failure',
            head_branch='main',event='schedule',path='.github/workflows/aupay-card-incremental-apply.yml',
            created_at='2026-10-01T00:00:00Z',actor=dict(login='synthetic'),triggering_actor=dict(login='synthetic'))
        self.jobs = dict(total_count=1,jobs=[dict(id=70,run_id=7,status='completed',conclusion='failure')])
    def get(self,path):
        self.calls[path] += 1
        if path == 'actions/runs/7': return deepcopy(self.run)
        if path == 'actions/runs/7/jobs?per_page=100':return deepcopy(self.jobs)
        if path.startswith('actions/workflows/'):return dict(total_count=1,workflow_runs=[deepcopy(self.run)])
        if path.startswith('contents/'):return dict(sha='b'*40,content='synthetic')
        return dict(fresh=self.calls[path])


def test_live_routes_never_cached_and_only_exact_commit_file_is_immutable():
    raw=API();cached=HistoryProofReads(raw)
    paths=['git/ref/heads/main','actions/runs?status=in_progress&per_page=100','actions/runs/17',
        'contents/file?ref=main','actions/workflows/aupay-card-incremental-apply.yml/runs?per_page=100&page=1']
    for _ in range(3):
        cached.begin_history_epoch()
        for p in paths:cached.get(p)
        cached.get('contents/file?ref='+'a'*40)
    assert all(raw.calls[p]==3 for p in paths)
    assert raw.calls['contents/file?ref='+'a'*40]==1


@pytest.mark.parametrize('change',['run_attempt','head_sha','conclusion','updated_at'])
def test_job_reuse_is_bound_to_whole_fresh_execution_and_not_just_run_id(change):
    raw=API();cached=HistoryProofReads(raw);job_path='actions/runs/7/jobs?per_page=100'
    cached.get('actions/runs/7');cached.get(job_path)
    cached.begin_history_epoch();cached.get('actions/runs/7');cached.get(job_path)
    assert raw.calls[job_path]==1 and raw.calls['actions/runs/7']==2
    raw.run[change]=2 if change=='run_attempt' else 'changed'
    cached.begin_history_epoch();cached.get('actions/runs/7');cached.get(job_path)
    assert raw.calls[job_path]==2


def test_absent_fresh_execution_cannot_reuse_previous_epoch_jobs():
    raw=API();cached=HistoryProofReads(raw);p='actions/runs/7/jobs?per_page=100'
    cached.get('actions/runs/7');cached.get(p)
    cached.begin_history_epoch();cached.get(p)
    assert raw.calls[p]==2


def test_fresh_listing_supplies_only_completed_attempt_one_run_and_copy_isolation():
    raw=API();cached=HistoryProofReads(raw);listing='actions/workflows/aupay-card-incremental-apply.yml/runs?per_page=100&page=1'
    cached.get(listing);value=cached.get('actions/runs/7');value['run_attempt']=99
    assert cached.get('actions/runs/7')['run_attempt']==1 and not raw.calls['actions/runs/7']
    cached.get('actions/runs/7/jobs?per_page=100')['jobs'].clear()
    assert len(cached.get('actions/runs/7/jobs?per_page=100')['jobs'])==1
    raw.run['run_attempt']=2;cached.begin_history_epoch();cached.get(listing);cached.get('actions/runs/7')
    assert raw.calls['actions/runs/7']==1


@pytest.mark.parametrize('change',['missing','new_failure','rerun','job'])
def test_repeated_real_guard_rejects_changed_history_without_reusing_authority(monkeypatch,change):
    from app import aupay_card_incremental_coverage as coverage
    from app import aupay_card_reservation_recovery as reservation
    monkeypatch.setattr(fixed,'CHECKPOINT',recovery.NO_WRITE_CHECKPOINT)
    monkeypatch.setattr(recovery,'preserved_unknown_proofs',lambda *a:{})
    monkeypatch.setattr(recovery,'reservation_receipts',lambda *a,**kw:[])
    monkeypatch.setattr(coverage,'successful_coverage_proofs',lambda *a:{})
    monkeypatch.setattr(reservation,'summaries',lambda *a:{})
    monkeypatch.setattr(fixed,'verify_state',lambda *a,**kw:None)
    raw=FixedGitHub();client=HistoryProofReads(raw);state=({'synthetic':'native'},{'synthetic':'parent'})
    values=env()|dict(EXPECTED_CHECKPOINT=fixed.CHECKPOINT)
    assert guard.controls(values,'a'*40,client,reconciliation_state=state) is True
    if change=='missing':raw.prior=[r for r in raw.prior if r['id']!=50233730007]
    if change=='new_failure':raw.prior.insert(0,dict(fixed.execution(50233730007),id=999))
    if change=='rerun':raw.bad='run_attempt'
    if change=='job':
        # A changed execution observation invalidates the immutable job proof.
        raw.bad='job';raw.prior[0]['run_attempt']=2
    with pytest.raises(RuntimeError):guard.controls(values,'a'*40,client,reconciliation_state=state)


def test_job_queries_without_a_fresh_completed_execution_are_always_live():
    raw=API();raw.run['status']='in_progress';cached=HistoryProofReads(raw)
    for _ in range(2):
        cached.begin_history_epoch();cached.get('actions/runs/7');cached.get('actions/runs/7/jobs?per_page=100')
    assert raw.calls['actions/runs/7/jobs?per_page=100']==2


def test_a_new_inventory_observation_drops_an_old_attempt_in_the_same_epoch():
    raw=API();cached=HistoryProofReads(raw)
    listing='actions/workflows/aupay-card-incremental-apply.yml/runs?per_page=100&page=1'
    jobs='actions/runs/7/jobs?per_page=100'
    cached.get(listing);cached.get(jobs)
    raw.run['run_attempt']=2
    cached.get(listing);cached.get(jobs)
    assert raw.calls[jobs]==2


def test_proof_client_does_not_expose_mutations_and_imports_without_site_packages():
    assert not any(hasattr(HistoryProofReads(API()),name)for name in ('post','patch','put','delete','write'))
    subprocess.run([sys.executable,'-S','-c','from app.aupay_card_history_reads import HistoryProofReads; from app.aupay_card_incremental_guard import controls'],
        cwd=Path(__file__).resolve().parents[1],check=True,capture_output=True)
