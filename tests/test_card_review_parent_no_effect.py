"""Exact retained no-effect attempt; all unrelated failures/fences still deny."""
from copy import deepcopy
import json

import pytest

from app import aupay_card_scheduled_no_write as fixed,aupay_card_incremental_guard as guard
from app import aupay_card_incremental_recovery as recovery
from test_card_scheduled_no_write import pinned,FixedGitHub
from test_aupay_card_incremental_apply import env


class GuardGitHub(FixedGitHub):
    def __init__(self):
        super().__init__();self.prior.insert(0,dict(fixed.GUARD_EXECUTION));self.bad=None;self.completed={}
    def get(self,path):
        if path in self.completed:return deepcopy(self.completed[path])
        if path==f'actions/runs/{fixed.GUARD_RUN}':
            value=dict(fixed.GUARD_EXECUTION)
            if self.bad in value:value[self.bad]='changed'
            return value
        if path==f'actions/runs/{fixed.GUARD_RUN}/jobs?per_page=100':
            value=super().get(f'actions/runs/{fixed.RUN}/jobs?per_page=100');job=value['jobs'][0]
            job.update(id=fixed.GUARD_JOB,run_id=fixed.GUARD_RUN)
            if self.bad=='job':job['id']+=1
            if self.bad=='step':job['steps'][2]['conclusion']='success'
            return value
        return super().get(path)


def state(monkeypatch,tmp_path):
    native,parent,cp,finance,docs,execution=pinned(monkeypatch,tmp_path)
    anchor=next(json.loads(r['summary_json']) for r in recovery._rows(native,'recurring.sqlite3','recurring_runs')
        if r['window_end']==cp and r['status'] in {'complete','noop'})
    for key,value in dict(GUARD_CHECKPOINT=cp,GUARD_NATIVE=recovery._hash(native),
        GUARD_PARENT_CARD=recovery._hash(parent['sources']['aupay_card']),GUARD_ANCHOR=recovery._hash(anchor)).items():monkeypatch.setattr(fixed,key,value)
    return native,parent,cp,finance,docs,execution


@pytest.mark.parametrize('bad',[None,'head_sha','head_branch','run_attempt','status','conclusion','event','path','created_at','job','step'])
def test_exact_run_job_steps_only_and_failed_conclusion_remains_failed(bad):
    github=GuardGitHub();github.bad=bad
    if bad:
        with pytest.raises(RuntimeError):fixed.verify_guard_run(github)
    else:
        fixed.verify_guard_run(github);assert github.get(f'actions/runs/{fixed.GUARD_RUN}')['conclusion']=='failure'


@pytest.mark.parametrize('change',[None,'other_source_success','unrelated_ledger_progress','card','native','pending','anchor'])
def test_zero_effect_proof_does_not_freeze_unrelated_normal_accounting_or_relax_card_state(monkeypatch,tmp_path,change):
    n,p,cp,finance,docs,execution=state(monkeypatch,tmp_path)
    if change=='other_source_success':p['generation']+=1;p['sources']['auto_expense']['duration_seconds']+=1
    if change=='unrelated_ledger_progress':finance[('支出明細','FORMULA')].append(['synthetic-independent-wallet-import'])
    if change=='card':p['sources']['aupay_card']['duration_seconds']+=1
    if change=='native':n['generation']+=1
    if change=='pending':p['sources']['review_apply'].update(phase='pending',attempt='a'*32)
    if change=='anchor':monkeypatch.setattr(fixed,'GUARD_ANCHOR','0'*64)
    before=deepcopy((n,p,finance,docs));writes=execution.db.write_calls
    if change in (None,'other_source_success','unrelated_ledger_progress'):fixed.verify_guard_state(n,p,cp,github=GuardGitHub())
    else:
        with pytest.raises(RuntimeError):fixed.verify_guard_state(n,p,cp,github=GuardGitHub())
    assert (n,p,finance,docs)==before and execution.db.write_calls==writes


def test_actual_shared_history_accepts_fixed_proof_but_never_another_failed_attempt(monkeypatch,tmp_path):
    n,p,cp,_,_,_=state(monkeypatch,tmp_path);github=GuardGitHub();github.preview=True
    p['sources']['bank']['counts'].update(written=0,write_requests=0,failure=0)
    monkeypatch.setattr(guard,'CATCHUP_NO_WRITE_CHECKPOINT',recovery.CATCHUP_NO_WRITE_CHECKPOINT)
    # This pre-existing synthetic native timeline precedes the real historical
    # dates. Align only those date constants; retain their real run/state proof.
    monkeypatch.setattr(guard,'NO_WRITE_CHECKPOINT',cp)
    monkeypatch.setattr(guard,'RECOVERED_CHECKPOINT',cp)
    from app.aupay_card_reservation_recovery import summaries
    from app.aupay_card_incremental_coverage import successful_coverage_proofs
    identities=[r['github_execution'] for r in summaries(n).values() if r.get('status')=='complete' and r.get('github_execution')]
    identities+=list(successful_coverage_proofs(n,p,cp).values())
    github.completed={f"actions/runs/{r['id']}":dict(r,status='completed',conclusion='success') for r in identities}
    assert guard.history_controls(github,'a'*40,checkpoint_value=cp,reconciliation_state=(n,p),scheduled=True)
    github.prior.insert(0,dict(fixed.GUARD_EXECUTION,id=123456789))
    with pytest.raises(RuntimeError,match='previous_dispatch_no_retry'):
        guard.history_controls(github,'a'*40,checkpoint_value=cp,reconciliation_state=(n,p),scheduled=True)


def test_no_state_proof_or_replaying_failed_run_is_never_allowed():
    github=GuardGitHub();github.preview=True
    with pytest.raises(RuntimeError,match='no_write_state_required'):
        guard.history_controls(github,'a'*40,checkpoint_value=None,scheduled=True)
    with pytest.raises(RuntimeError,match='previous_dispatch_no_retry'):
        guard.controls(env()|dict(GITHUB_RUN_ID=str(fixed.GUARD_RUN)),'a'*40,GuardGitHub())


def test_parent_pending_and_history_failure_are_now_diagnosable_without_private_messages():
    from app.aupay_card_reconciliation_diagnostics import ReconciliationDiagnostics
    from app.aupay_card_window_preview import Stop
    for code in ('parent_pending','previous_dispatch_no_retry'):
        report=ReconciliationDiagnostics().report(Stop(code))
        assert report['error_code']==code and report['effects']['financial']=='not_reached'
    assert ReconciliationDiagnostics().report(Stop('synthetic_private_value'))['error_code']=='repair_failed_closed'


@pytest.mark.parametrize('bad',[None,'old_execution','actual_changed','no_coverage'])
def test_future_checkpoint_requires_actual_completed_coverage_from_the_pinned_anchor(monkeypatch,tmp_path,bad):
    from datetime import datetime,timedelta
    from app import aupay_card_first_window_apply as apply
    from app.drive_run_state import validate
    from app.aupay_card_incremental_coverage import successful_coverage_proofs
    _,parent,cp,_,_,p=state(monkeypatch,tmp_path)
    wall=p.execution['clock']()+timedelta(hours=1)
    monkeypatch.setattr(fixed,'GUARD_EXECUTION',dict(fixed.GUARD_EXECUTION,created_at=(wall+timedelta(seconds=1 if bad=='old_execution' else -1)).isoformat()))
    later=datetime.fromisoformat(cp)+timedelta(hours=1)
    p.args.update(expected_checkpoint=cp,now=wall,cutoff=later)
    p.args['gmail'].stamp=str(int((datetime.fromisoformat(cp)-timedelta(days=1)).timestamp())*1000)
    prepared=apply.prepare(**p.args)
    prepared['github_execution']=dict(id=101,head_sha='a'*40,head_branch='main',run_attempt=1,event='workflow_dispatch',
        path='.github/workflows/'+guard.WORKFLOW,created_at=wall.isoformat())
    p.execution.update(prepared=prepared,final_read=lambda **kw:None,clock=lambda:wall)
    apply.execute_fixed(**p.execution)
    after=validate(p.durable.transport.read(),p.durable.binding);proofs=successful_coverage_proofs(after,p.ledger.value,later.isoformat())
    class Github:
        def get(self,path):
            assert path=='actions/runs/101'
            return proofs[101]|(dict(run_attempt=2) if bad=='actual_changed' else {})
    action=lambda:fixed.verify_guard_state(after,p.ledger.value,later.isoformat(),github=Github(),coverage={} if bad=='no_coverage' else proofs)
    if bad:
        with pytest.raises(RuntimeError,match='no_write_followup_unproven'):action()
    else:action()
