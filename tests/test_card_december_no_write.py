"""Fixed public run metadata and invented accounting only; no live services."""
from copy import deepcopy
from datetime import datetime, timedelta
import json
from pathlib import Path
import subprocess
import sys

import pytest

from app import aupay_card_december_no_write as fixed
from app import aupay_card_incremental_guard as guard
from app import aupay_card_incremental_recovery as recovery
from app.aupay_card_incremental_coverage import successful_coverage_proofs
from app.drive_run_state import validate
from test_card_catchup_no_write import audited
from test_aupay_card_incremental_apply import env
from test_aupay_card_resume_recovery import NoWriteGitHub


class FixedGitHub(NoWriteGitHub):
    def __init__(self):
        super().__init__()
        self.prior = [fixed.execution(rid) for rid in fixed.RECORDS] + self.prior
        self.bad = None
        self.requests = []
        self.preview = False

    def get(self, path):
        self.requests.append(path)
        for rid, record in fixed.RECORDS.items():
            if path == f'actions/runs/{rid}':
                actual = dict(fixed.execution(rid), actor=dict(login='tmoriuchi1401-source'),
                    triggering_actor=dict(login='tmoriuchi1401-source'))
                if self.bad in actual: actual[self.bad] = 'changed'
                if self.bad == 'actor': actual['actor'] = dict(login='someone-else')
                return actual
            if path == 'contents/.github/workflows/aupay-card-incremental-apply.yml?ref=' + record['head_sha']:
                return dict(sha='changed' if self.bad == 'blob' else record['workflow_blob'])
            if path == f'actions/runs/{rid}/jobs?per_page=100':
                pre = record['stage'] == 'precredential'
                names = ('Reject debug logging before credential injection',
                    'Run actions/checkout@11bd71901bbe5b1630ceea73d27597364c9af683',
                    'Run actions/setup-python@a26af69be951a213d495a4c3e4e4022e16d87065',
                    'Live main and run guard with job-start validated and flags',
                    'Install reviewed hash-pinned wheels before Google credentials',
                    'One checkpoint Apply with protected reviews and exact readback')
                conclusions = ('skipped', 'success', 'success') + (('failure', 'skipped', 'skipped') if pre
                    else ('success', 'success', 'failure'))
                steps = [dict(number=i, name=n, status='completed', conclusion=c)
                    for i, (n, c) in enumerate(zip(names, conclusions), 2)]
                job = dict(id=record['job_id'], run_id=rid, name='apply', status='completed', conclusion='failure',
                    labels=['ubuntu-24.04'], runner_group_name='GitHub Actions', steps=steps)
                if self.bad == 'job': job['id'] += 1
                if self.bad == 'runner': job['labels'] = ['self-hosted']
                if self.bad == 'step': steps[-1]['conclusion'] = 'success'
                if self.bad == 'duplicate_step': steps.append(dict(steps[-1]))
                if self.bad == 'extra_job': return dict(total_count=2, jobs=[job, deepcopy(job)])
                return dict(total_count=1, jobs=[job])
        result = super().get(path)
        if self.preview and path.startswith('actions/workflows/'):
            runs = [r for r in result['workflow_runs'] if r['id'] != 17]
            return dict(total_count=len(runs), workflow_runs=runs)
        return result


@pytest.mark.parametrize('rid', list(fixed.RECORDS))
def test_fixed_attempts_stay_failed_and_old_execution_cannot_be_current(rid):
    github = FixedGitHub()
    fixed.verify_run(github, rid)
    assert github.get(f'actions/runs/{rid}')['conclusion'] == 'failure'
    with pytest.raises(RuntimeError, match='previous_dispatch_no_retry'):
        guard.controls(env() | dict(GITHUB_RUN_ID=str(rid)), 'a'*40, github)
    with pytest.raises(RuntimeError, match='previous_dispatch_no_retry'):
        guard.history_controls(github, 'a'*40, current=rid, checkpoint_value=None, defer_reconciliation=True)


@pytest.mark.parametrize('bad', ['head_sha','head_branch','run_attempt','status','conclusion','event','path',
    'created_at','actor','triggering_actor','blob','job','runner','step','duplicate_step','extra_job'])
@pytest.mark.parametrize('rid', [50233730007, 49310157350])
def test_tampered_execution_job_or_precredential_boundary_is_rejected(rid, bad):
    github = FixedGitHub(); github.bad = bad
    with pytest.raises((RuntimeError, AttributeError)):
        fixed.verify_run(github, rid)
    with pytest.raises(RuntimeError, match='no_write_run_unproven'):
        fixed.verify_run(github, 999)


def pinned(monkeypatch, tmp_path):
    n, p, cp, finance, docs, runtime = audited(monkeypatch, tmp_path)
    summary = next(json.loads(r['summary_json']) for r in recovery._rows(n,'recurring.sqlite3','recurring_runs')
        if json.loads(r['summary_json']).get('coverage_protocol'))
    for key, value in dict(CHECKPOINT=cp, NATIVE_SHA256=recovery._hash(n),
        PARENT_CARD_SHA256=recovery._hash(p['sources']['aupay_card']), ANCHOR_SHA256=recovery._hash(summary)).items():
        monkeypatch.setattr(fixed, key, value)
    return n, p, cp, finance, docs, runtime


@pytest.mark.parametrize('bad', [None,'native','parent_card','peer_pending','anchor','lease','capability','journal','checkpoint'])
def test_initial_state_retains_fences_and_allows_unrelated_completed_progress(monkeypatch, tmp_path, bad):
    from test_aupay_card_incremental_recovery import change
    n, p, cp, finance, docs, runtime = pinned(monkeypatch, tmp_path)
    p['generation'] += 2
    p['sources']['bank']['last_success'] = '2026-12-01T00:00:00Z'
    if bad == 'native': n['generation'] += 1
    if bad == 'parent_card': p['sources']['aupay_card']['duration_seconds'] += 1
    if bad == 'peer_pending': p['sources']['bank'].update(phase='pending', attempt='f'*32)
    if bad == 'anchor': monkeypatch.setattr(fixed, 'ANCHOR_SHA256', '0'*64)
    if bad == 'lease': change(n,'leases.sqlite3',"INSERT INTO writer_leases VALUES ('t','o','r','k','2099-01-01T00:00:00Z')")
    if bad == 'capability': change(n,'capabilities.sqlite3',"UPDATE batch_capabilities SET state='issued'")
    if bad == 'journal':
        # The real append-only trigger itself denies mutation. A later unknown
        # event must also be rejected by the checkpoint guard.
        change(n,'journal.sqlite3',"INSERT INTO batch_events(run_id,attempt_id,batch_ref,stage,state,reason,identity_count,candidate_digest,timestamp) SELECT run_id,attempt_id||'-unknown',batch_ref,'write_result','unknown','synthetic',identity_count,candidate_digest,timestamp FROM batch_events WHERE stage='final' LIMIT 1")
    if bad == 'checkpoint': cp = (datetime.fromisoformat(cp)-timedelta(seconds=1)).isoformat()
    before = deepcopy((n,p,finance,docs)); writes = runtime.db.write_calls
    if bad:
        with pytest.raises(RuntimeError): fixed.verify_state(n,p,cp,github=FixedGitHub())
    else: fixed.verify_state(n,p,cp,github=FixedGitHub())
    assert (n,p,finance,docs) == before and runtime.db.write_calls == writes


@pytest.mark.parametrize('mode',['apply','preview','defer','missing','unknown','changed_state'])
def test_shared_history_requires_every_fixed_failure_and_protected_state(monkeypatch, mode):
    from app import aupay_card_incremental_coverage as coverage
    from app import aupay_card_reservation_recovery as reservation
    monkeypatch.setattr(fixed,'CHECKPOINT',recovery.NO_WRITE_CHECKPOINT)
    monkeypatch.setattr(recovery,'preserved_unknown_proofs',lambda *a:{})
    monkeypatch.setattr(recovery,'reservation_receipts',lambda *a,**kw:[])
    monkeypatch.setattr(coverage,'successful_coverage_proofs',lambda *a:{})
    monkeypatch.setattr(reservation,'summaries',lambda *a:{})
    calls=[]
    def verify(*a,**kw):
        calls.append(a)
        if mode=='changed_state': raise RuntimeError('no_write_state_changed')
    monkeypatch.setattr(fixed,'verify_state',verify)
    github=FixedGitHub()
    if mode=='missing': github.prior=[r for r in github.prior if r['id']!=50233730007]
    if mode=='unknown': github.prior.insert(0,dict(fixed.execution(50233730007),id=999))
    state=({'native':'synthetic'},{'parent':'synthetic'})
    if mode=='preview':
        github.preview=True
        action=lambda:guard.history_controls(github,'a'*40,checkpoint_value=fixed.CHECKPOINT,reconciliation_state=state)
    else:
        action=lambda:guard.controls(env()|dict(EXPECTED_CHECKPOINT=fixed.CHECKPOINT),'a'*40,github,
            **({'defer_reconciliation':True} if mode=='defer' else {'reconciliation_state':state}))
    if mode in {'missing','unknown','changed_state'}:
        with pytest.raises(RuntimeError): action()
    else:
        assert action() is True
        assert len(calls)==(0 if mode=='defer' else 1)
    if mode=='defer':
        with pytest.raises(RuntimeError,match='no_write_state_required'):
            guard.controls(env()|dict(EXPECTED_CHECKPOINT=fixed.CHECKPOINT),'a'*40,github)


@pytest.mark.parametrize('bad',[None,'old_execution','actual_changed','no_coverage'])
def test_later_coverage_requires_actual_successor_after_all_fixed_failures(monkeypatch,tmp_path,bad):
    from app import aupay_card_first_window_apply as apply
    n,parent,cp,finance,docs,p=pinned(monkeypatch,tmp_path)
    wall=p.execution['clock']()+timedelta(hours=1)
    monkeypatch.setattr(fixed,'RECORDS',{1:dict(created_at=(wall+timedelta(seconds=1 if bad=='old_execution' else -1)).isoformat())})
    later=datetime.fromisoformat(cp)+timedelta(hours=1)
    p.args.update(expected_checkpoint=cp,now=wall,cutoff=later)
    p.args['gmail'].stamp=str(int((datetime.fromisoformat(cp)-timedelta(days=1)).timestamp())*1000)
    prepared=apply.prepare(**p.args)
    prepared['github_execution']=dict(id=101,head_sha='a'*40,head_branch='main',run_attempt=1,
        event='workflow_dispatch',path='.github/workflows/'+guard.WORKFLOW,created_at=wall.isoformat())
    p.execution.update(prepared=prepared,final_read=lambda **kw:None,clock=lambda:wall)
    apply.execute_fixed(**p.execution)
    after=validate(p.durable.transport.read(),p.durable.binding)
    proofs=successful_coverage_proofs(after,p.ledger.value,later.isoformat())
    class GitHub:
        def get(self,path):
            assert path=='actions/runs/101'
            return proofs[101]|(dict(run_attempt=2) if bad=='actual_changed' else {})
    action=lambda:fixed.verify_state(after,p.ledger.value,later.isoformat(),github=GitHub(),coverage={} if bad=='no_coverage' else proofs)
    if bad:
        with pytest.raises(RuntimeError,match='no_write_followup_unproven'):action()
    else:action()


def test_authentication_import_is_still_standard_library_only():
    subprocess.run([sys.executable,'-S','-c',
        'from app.aupay_card_incremental_guard import history_controls; from app.aupay_card_december_no_write import RECORDS; assert len(RECORDS)==10'],
        cwd=Path(__file__).resolve().parents[1],check=True,capture_output=True)
