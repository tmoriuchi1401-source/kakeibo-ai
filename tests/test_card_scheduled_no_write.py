"""Synthetic fixed-attempt evidence. No credentials, Google writes or network."""
from copy import deepcopy
from datetime import datetime, timedelta
from types import SimpleNamespace
import json

import pytest

from app import aupay_card_scheduled_no_write as fixed
from app import aupay_card_incremental_recovery as recovery
from app import aupay_card_incremental_guard as guard
from app.aupay_card_incremental_coverage import successful_coverage_proofs
from app.drive_run_state import validate
from test_card_catchup_no_write import audited, AuditedGitHub
from test_aupay_card_incremental_apply import env


def pinned(monkeypatch, tmp_path):
    n, p, cp, finance, docs, execution = audited(monkeypatch, tmp_path)
    anchor = next(json.loads(r['summary_json']) for r in recovery._rows(n, 'recurring.sqlite3', 'recurring_runs')
                  if r['window_end'] == cp and r['status'] in ('complete', 'noop'))
    for key, value in dict(CHECKPOINT=cp, NATIVE_SHA256=recovery._hash(n),
        PARENT_SOURCES_SHA256=recovery._hash({k:v for k,v in p['sources'].items() if k not in {'amazon','bank'}}),
        FINANCIAL_SHA256=recovery._hash({t+'|'+v:r for (t,v),r in finance.items()}),
        DOCUMENTS_SHA256=recovery._hash(docs), ANCHOR_SHA256=recovery._hash(anchor)).items():
        monkeypatch.setattr(fixed, key, value)
    return n, p, cp, finance, docs, execution


class FixedGitHub(AuditedGitHub):
    def __init__(self):
        super().__init__(); self.prior.insert(0, dict(fixed.EXECUTION)); self.fixed_bad = None

    def get(self, path):
        if path == f'actions/runs/{fixed.RUN}':
            value = dict(fixed.EXECUTION)
            if self.fixed_bad in value: value[self.fixed_bad] = 'changed'
            return value
        if path == f'actions/runs/{fixed.RUN}/jobs?per_page=100':
            value = super().get(f'actions/runs/{recovery.NO_WRITE_RUN}/jobs?per_page=100')
            job = value['jobs'][0]; job.update(id=fixed.JOB, run_id=fixed.RUN)
            if self.fixed_bad == 'job': job['id'] += 1
            if self.fixed_bad == 'step': job['steps'][2]['conclusion'] = 'success'
            return value
        return super().get(path)


@pytest.mark.parametrize('bad', [None,'head_sha','head_branch','run_attempt','status','conclusion','event','path','created_at','job','step'])
def test_only_exact_failed_attempt_and_executed_steps_are_recognized(bad):
    github = FixedGitHub(); github.fixed_bad = bad
    if bad:
        with pytest.raises(RuntimeError): fixed.verify_run(github)
    else:
        fixed.verify_run(github)
        assert github.get(f'actions/runs/{fixed.RUN}')['conclusion'] == 'failure'


@pytest.mark.parametrize('change', [None,'amazon_progress','bank_noop','card','native','peer','pending','finance','formula','document','anchor'])
def test_first_resume_preserves_exact_card_financial_and_old_proofs(monkeypatch,tmp_path,change):
    n,p,cp,finance,docs,execution = pinned(monkeypatch,tmp_path)
    if change in ('amazon_progress','bank_noop'):
        source = 'amazon' if change == 'amazon_progress' else 'bank'
        p['generation'] += 20; p['sources'][source].update(last_success='2026-12-01T00:00:00+00:00', duration_seconds=2)
        p['sources'][source]['counts'].update(catch_up_pending=0,found=7)
    if change == 'card': p['sources']['aupay_card']['duration_seconds'] += 1
    if change == 'native': n['generation'] += 1
    if change == 'peer': p['sources']['aupay_balance']['duration_seconds'] += 1
    if change == 'pending': p['sources']['bank'].update(phase='pending',attempt='f'*32)
    if change in ('finance','formula'): finance[('支出明細','FORMULA')].append(['synthetic-extra','=1' if change=='formula' else 1])
    if change == 'document': docs['journal']={'unexpected':True}
    if change == 'anchor': monkeypatch.setattr(fixed,'ANCHOR_SHA256','0'*64)
    before=deepcopy((n,p,finance,docs));writes=execution.db.write_calls
    def verify():
        fixed.verify_state(n,p,cp,github=FixedGitHub())
        fixed.verify_first_financial(cp,financial=lambda:finance,money=SimpleNamespace(read=docs.get))
    if change in (None,'amazon_progress','bank_noop'): verify()
    else:
        with pytest.raises(RuntimeError): verify()
    assert (n,p,finance,docs)==before and execution.db.write_calls==writes


@pytest.mark.parametrize('mode',['preview','apply','defer','missing','unknown','changed_state'])
def test_shared_history_requires_fixed_proof_and_never_permits_other_failures(monkeypatch,mode):
    from app import aupay_card_incremental_coverage as coverage
    from app import aupay_card_reservation_recovery as reservation
    monkeypatch.setattr(fixed,'CHECKPOINT',recovery.CATCHUP_NO_WRITE_CHECKPOINT)
    monkeypatch.setattr(recovery,'preserved_unknown_proofs',lambda *a:{})
    monkeypatch.setattr(recovery,'reservation_receipts',lambda *a,**kw:[])
    monkeypatch.setattr(coverage,'successful_coverage_proofs',lambda *a:{})
    monkeypatch.setattr(reservation,'summaries',lambda *a:{})
    monkeypatch.setattr(guard,'verify_catchup_no_write_state',lambda *a,**kw:None)
    checked=[]
    def verify(*args,**kwargs):
        checked.append(args)
        if mode=='changed_state': raise RuntimeError('no_write_state_changed')
    monkeypatch.setattr(fixed,'verify_state',verify)
    github=FixedGitHub();github.preview=(mode=='preview')
    values=env()|dict(EXPECTED_CHECKPOINT=fixed.CHECKPOINT)
    if mode=='missing': github.prior=[r for r in github.prior if r['id']!=fixed.RUN]
    if mode=='unknown': github.prior.insert(0,dict(fixed.EXECUTION,id=999))
    state=({'protected':'native'},{'protected':'parent'})
    call=(lambda:guard.history_controls(github,'a'*40,checkpoint_value=fixed.CHECKPOINT,reconciliation_state=state)) if mode=='preview' else (
        lambda:guard.controls(values,'a'*40,github,**({'defer_reconciliation':True} if mode=='defer' else {'reconciliation_state':state})))
    if mode in ('missing','unknown','changed_state'):
        with pytest.raises(RuntimeError): call()
    else:
        assert call() is True
        assert bool(checked)==(mode!='defer')
    if mode=='defer':
        with pytest.raises(RuntimeError,match='no_write_state_required'):guard.controls(values,'a'*40,github)


def test_old_failed_run_cannot_be_resent():
    values=env()|dict(GITHUB_RUN_ID=str(fixed.RUN))
    with pytest.raises(RuntimeError,match='previous_dispatch_no_retry'):guard.controls(values,'a'*40,FixedGitHub())


@pytest.mark.parametrize('bad',[None,'old_execution','actual_changed','no_coverage'])
def test_later_checkpoint_requires_real_completed_successor_not_wall_clock(monkeypatch,tmp_path,bad):
    from app import aupay_card_first_window_apply as apply
    n,parent,cp,finance,docs,p=pinned(monkeypatch,tmp_path)
    # The failed execution can be later than the business checkpoint.
    wall=p.execution['clock']()+timedelta(hours=1)
    monkeypatch.setattr(fixed,'EXECUTION',dict(fixed.EXECUTION,created_at=(wall+timedelta(seconds=1 if bad=='old_execution' else -1)).isoformat()))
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
    class Github:
        def get(self,path):
            assert path=='actions/runs/101'
            return proofs[101]|(dict(run_attempt=2) if bad=='actual_changed' else {})
    action=lambda:fixed.verify_state(after,p.ledger.value,later.isoformat(),github=Github(),coverage={} if bad=='no_coverage' else proofs)
    if bad:
        with pytest.raises(RuntimeError,match='no_write_followup_unproven'): action()
    else:action()
