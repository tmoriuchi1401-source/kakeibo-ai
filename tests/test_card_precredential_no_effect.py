"""Only the inspected credential-free attempt is recognized; runtime fences stay."""
from copy import deepcopy
import json
from pathlib import Path
import pytest
import yaml
from app import aupay_card_scheduled_no_write as fixed,aupay_card_incremental_guard as guard
from app import aupay_card_incremental_recovery as recovery
from app.aupay_card_window_preview import Stop
from test_card_review_parent_no_effect import GuardGitHub,state
from test_aupay_card_incremental_apply import env


class PrecredentialGitHub(GuardGitHub):
    def __init__(self):
        super().__init__();self.prior.insert(0,dict(fixed.PRE_CREDENTIAL_EXECUTION));self.pre_bad=None
    def get(self,path):
        if path==f'actions/runs/{fixed.PRE_CREDENTIAL_RUN}':
            row=dict(fixed.PRE_CREDENTIAL_EXECUTION,actor={'login':'tmoriuchi1401-source'},triggering_actor={'login':'tmoriuchi1401-source'})
            if self.pre_bad in row:row[self.pre_bad]='changed'
            return row
        if path.startswith('contents/.github/workflows/aupay-card-incremental-apply.yml?ref='):
            return dict(sha='f'*40 if self.pre_bad=='workflow_blob' else fixed.PRE_CREDENTIAL_WORKFLOW_BLOB)
        if path==f'actions/runs/{fixed.PRE_CREDENTIAL_RUN}/jobs?per_page=100':
            steps=[dict(number=i,name=n,status='completed',conclusion=c) for i,n,c in (
                (2,'Reject debug logging before credential injection','skipped'),
                (3,'Run actions/checkout@11bd71901bbe5b1630ceea73d27597364c9af683','success'),
                (4,'Run actions/setup-python@a26af69be951a213d495a4c3e4e4022e16d87065','success'),
                (5,'Live main and run guard with job-start validated and flags','failure'),
                (6,'Install reviewed hash-pinned wheels before Google credentials','skipped'),
                (7,'One checkpoint Apply with protected reviews and exact readback','skipped'))]
            job=dict(id=fixed.PRE_CREDENTIAL_JOB,run_id=fixed.PRE_CREDENTIAL_RUN,name='apply',status='completed',conclusion='failure',
                runner_group_name='GitHub Actions',labels=['ubuntu-24.04'],steps=steps)
            if self.pre_bad=='job':job['id']+=1
            if self.pre_bad=='runner':job['runner_group_name']='other'
            if self.pre_bad=='business_ran':steps[-1]['conclusion']='failure'
            if self.pre_bad=='install_ran':steps[-2]['conclusion']='success'
            if self.pre_bad=='missing_step':steps.pop(1)
            if self.pre_bad=='duplicate_step':steps.append(deepcopy(steps[0]))
            return dict(total_count=1,jobs=[job])
        return super().get(path)


@pytest.mark.parametrize('bad',[None,'id','head_sha','head_branch','run_attempt','status','conclusion','event','path','created_at',
    'actor','triggering_actor','workflow_blob','job','runner','business_ran','install_ran','missing_step','duplicate_step'])
def test_only_exact_credential_free_execution_can_be_recognized(bad):
    github=PrecredentialGitHub();github.pre_bad=bad
    if bad:
        with pytest.raises((RuntimeError,TypeError)):fixed.verify_precredential_run(github)
    else:fixed.verify_precredential_run(github)


def test_actual_workflow_injects_google_only_into_skipped_business_step():
    root=Path(__file__).parents[1];value=yaml.safe_load((root/fixed.PRE_CREDENTIAL_EXECUTION['path']).read_text(encoding='utf-8'))
    job=value['jobs']['apply'];steps=job['steps']
    body=next(i for i,s in enumerate(steps) if s.get('name')=='One checkpoint Apply with protected reviews and exact readback')
    before={k for s in steps[:body] for k in s.get('env',{})}|set(job['env'])
    assert not any(k.startswith('GOOGLE_') or k in {'SPREADSHEET_ID','AUPAY_CARD_AUDIT_KEY_JSON','AUPAY_CARD_RECURRING_AUTHORITY_JSON'} for k in before)
    assert steps[body]['env']['GOOGLE_SERVICE_ACCOUNT_JSON']=='${{ secrets.GOOGLE_SERVICE_ACCOUNT_JSON }}'
    assert value['permissions']==dict(contents='read',actions='read')
    assert steps[1]['with']['persist-credentials'] is False


@pytest.mark.parametrize('change',[None,'native_pending','parent_pending','checkpoint'])
def test_native_checkpoint_and_parent_barriers_are_still_required(monkeypatch,tmp_path,change):
    n,p,cp,_,_,_=state(monkeypatch,tmp_path);before=deepcopy((n,p))
    if change=='native_pending':n.update(phase='pending',attempt='f'*32)
    if change=='parent_pending':p['sources']['amazon'].update(phase='pending',attempt='f'*32)
    if change=='checkpoint':cp='2099-01-01T00:00:00+09:00'
    if change:
        with pytest.raises(RuntimeError):fixed.verify_precredential_state(n,p,cp)
    else:
        fixed.verify_precredential_state(n,p,cp);assert (n,p)==before


def test_real_history_keeps_unknown_failures_blocked_and_does_not_replay_old_run(monkeypatch,tmp_path):
    n,p,cp,_,_,_=state(monkeypatch,tmp_path);github=PrecredentialGitHub();github.preview=True
    p['sources']['bank']['counts'].update(written=0,write_requests=0,failure=0)
    monkeypatch.setattr(guard,'CATCHUP_NO_WRITE_CHECKPOINT',recovery.CATCHUP_NO_WRITE_CHECKPOINT)
    monkeypatch.setattr(guard,'NO_WRITE_CHECKPOINT',cp);monkeypatch.setattr(guard,'RECOVERED_CHECKPOINT',cp)
    from app.aupay_card_reservation_recovery import summaries
    from app.aupay_card_incremental_coverage import successful_coverage_proofs
    identities=[r['github_execution'] for r in summaries(n).values() if r.get('status')=='complete' and r.get('github_execution')]
    identities+=list(successful_coverage_proofs(n,p,cp).values())
    github.completed={f"actions/runs/{r['id']}":dict(r,status='completed',conclusion='success') for r in identities}
    assert guard.history_controls(github,'a'*40,checkpoint_value=cp,reconciliation_state=(n,p),scheduled=True)
    github.prior.insert(0,dict(fixed.PRE_CREDENTIAL_EXECUTION,id=123456789))
    with pytest.raises(RuntimeError,match='previous_dispatch_no_retry'):
        guard.history_controls(github,'a'*40,checkpoint_value=cp,reconciliation_state=(n,p),scheduled=True)
    with pytest.raises(RuntimeError,match='previous_dispatch_no_retry'):
        guard.controls(env()|dict(GITHUB_RUN_ID=str(fixed.PRE_CREDENTIAL_RUN)),'a'*40,PrecredentialGitHub())


def test_precredential_diagnostic_suppresses_private_exception_text(monkeypatch,capsys):
    monkeypatch.setattr(guard.sys,'argv',['guard'])
    monkeypatch.setattr(guard.subprocess,'check_output',lambda *a,**k:'a'*40)
    monkeypatch.setattr(guard,'GitHub',lambda *a:object())
    def stop(*a,**k):raise Stop('main_changed')
    monkeypatch.setattr(guard,'controls',stop)
    assert guard.main()==1
    value=json.loads(capsys.readouterr().out)
    assert value['diagnostic']['error_code']=='main_changed' and value['diagnostic']['exception_class']=='guard_rejected'
    def private(*a,**k):raise RuntimeError('synthetic-private-token-value')
    monkeypatch.setattr(guard,'controls',private)
    assert guard.main()==1
    text=capsys.readouterr().out
    assert 'synthetic-private-token-value' not in text and json.loads(text)['diagnostic']['error_code']=='repair_failed_closed'
