"""Fixed reviewed no-write failure; GET-only proof, never replay authority.

The owner's independent before/after audit is recorded in the accompanying
document. Only this exact failed attempt is recognized, just like the older
fixed no-write proofs. Nothing is persisted or forgiven by caller input.
"""
from datetime import datetime
import json

from .aupay_card_window_preview import require

RUN = 46239248842
JOB = 141272094326
EXECUTION = dict(id=RUN, head_sha="e833638a6f2de266fb78f4755d88877ee14b7eac",
    head_branch="main", run_attempt=1, status="completed", conclusion="failure",
    event="schedule", path=".github/workflows/aupay-card-incremental-apply.yml",
    created_at="2026-11-29T07:42:50Z")
CHECKPOINT = "2026-11-26T21:43:48+09:00"
NATIVE_SHA256 = "065e00a9fdc31731776482f6e0037b6e9d78456e4f5e5473123251a1516b3aeb"
PARENT_SOURCES_SHA256 = "ff679e6ac050a55043e01ef836167aaaed3248acc1282da5d38efd5d92d47862"
FINANCIAL_SHA256 = "b2d38c1d198771a624cfa8e7169cca9bf8008c60e6bbfc7a9095f876676edd8b"
DOCUMENTS_SHA256 = "a051adbb8306e951d3776d3961ac0cb6dac282e72f6c13a7dcfb8649a81a8077"
ANCHOR_SHA256 = "7a1e1f0e0b16d6a2f93a2e556308c9dbc1475946fcb5b6216df64dcd0779fd31"

# Separately reviewed before-reservation failure during the review-parent
# incident. This is not a general allowance for failed runs or pending parents.
GUARD_RUN=46977531740
GUARD_JOB=143809126848
GUARD_EXECUTION=dict(id=GUARD_RUN,head_sha='2d5003e3b748aa337a88aa9b3e8a3813dbb763a9',head_branch='main',run_attempt=1,
    status='completed',conclusion='failure',event='schedule',path='.github/workflows/aupay-card-incremental-apply.yml',created_at='2026-12-02T21:44:11Z')
GUARD_CHECKPOINT='2026-12-02T01:18:09+09:00'
GUARD_NATIVE='f4f4d9f76ff3cbe0ec50167a4c68ed5d1aad58de7945f4f0f66c5811b5054379'
GUARD_PARENT_CARD='6f2c52e4ba730ea946e5d1b89bb521e669d113fba063ca6bfd983f097890388a'
GUARD_ANCHOR='b96aefbc3c88c79966ddfc9c46fd2ec011309a089e4a579e20a32943b81e0bda'

# One independently inspected failure before ANY Google credential injection.
# The immutable workflow blob, exact job and skipped business steps prove its
# lack of a Google write capability; a failure conclusion alone never does.
PRE_CREDENTIAL_RUN=47241529833
PRE_CREDENTIAL_JOB=144733743122
PRE_CREDENTIAL_EXECUTION=dict(id=PRE_CREDENTIAL_RUN,head_sha='591517a1b98c4562a73ff6dfe6b6d9f9ee064380',head_branch='main',run_attempt=1,
    status='completed',conclusion='failure',event='schedule',path='.github/workflows/aupay-card-incremental-apply.yml',created_at='2026-12-04T01:14:15Z')
PRE_CREDENTIAL_WORKFLOW_BLOB='c72e0553e8d226330230c05c7661f1cdfa630095'

# Independently audited before/after accounting/native proof: this exact run
# stopped on the old whole-native equality, before reservation or writer.
# The earlier CORE CARD-EXPENSE record is a REAL completed accounting change,
# not a zero-write exemption; verify_guard_state requires its actual readback.
CORE_EXPENSE_GUARD_RUN=47497148115
CORE_EXPENSE_GUARD_JOB=145602693223
CORE_EXPENSE_GUARD_EXECUTION=dict(id=CORE_EXPENSE_GUARD_RUN,head_sha='b85b37f91b7864de00c34d47cca15768ca9e0b66',
    head_branch='main',run_attempt=1,status='completed',conclusion='failure',event='schedule',
    path='.github/workflows/aupay-card-incremental-apply.yml',created_at='2026-12-05T08:03:41Z')


def verify_precredential_run(github):
    actual=github.get(f'actions/runs/{PRE_CREDENTIAL_RUN}')
    require(all(actual.get(k)==v for k,v in PRE_CREDENTIAL_EXECUTION.items()),'no_write_run_unproven')
    require(actual['actor']['login']==actual['triggering_actor']['login']=='tmoriuchi1401-source','no_write_run_unproven')
    workflow=github.get('contents/'+PRE_CREDENTIAL_EXECUTION['path']+'?ref='+PRE_CREDENTIAL_EXECUTION['head_sha'])
    require(workflow['sha']==PRE_CREDENTIAL_WORKFLOW_BLOB,'no_write_run_unproven')
    jobs=github.get(f'actions/runs/{PRE_CREDENTIAL_RUN}/jobs?per_page=100')
    require(jobs['total_count']==len(jobs['jobs'])==1,'no_write_jobs_unproven');job=jobs['jobs'][0]
    require(job['id']==PRE_CREDENTIAL_JOB and job['run_id']==PRE_CREDENTIAL_RUN and job['name']=='apply'
        and job['status']=='completed' and job['conclusion']=='failure' and job['runner_group_name']=='GitHub Actions'
        and job['labels']==['ubuntu-24.04'],'no_write_job_unproven')
    for number,name,conclusion in (
        (2,'Reject debug logging before credential injection','skipped'),
        (3,'Run actions/checkout@11bd71901bbe5b1630ceea73d27597364c9af683','success'),
        (4,'Run actions/setup-python@a26af69be951a213d495a4c3e4e4022e16d87065','success'),
        (5,'Live main and run guard with job-start validated and flags','failure'),
        (6,'Install reviewed hash-pinned wheels before Google credentials','skipped'),
        (7,'One checkpoint Apply with protected reviews and exact readback','skipped')):
        steps=[s for s in job['steps'] if s['number']==number]
        require(len(steps)==1 and steps[0]['name']==name and steps[0]['status']=='completed'
            and steps[0]['conclusion']==conclusion,'no_write_step_unproven')


def verify_precredential_state(native,parent,checkpoint_value):
    from .aupay_card_window_preview import checkpoint
    require(checkpoint_value is not None,'no_write_state_required')
    checkpoint(native,checkpoint_value)  # Includes leases, capabilities and UNKNOWN journals.
    require(all(v['phase']=='ready' and not v['attempt'] and not v['error'] for v in parent['sources'].values()),'parent_pending')


def verify_guard_run(github):
    return _verify_failed_apply_job(github,GUARD_EXECUTION,GUARD_JOB)


def verify_core_expense_guard_run(github):
    return _verify_failed_apply_job(github,CORE_EXPENSE_GUARD_EXECUTION,CORE_EXPENSE_GUARD_JOB)


def _verify_failed_apply_job(github,execution,job_id):
    actual=github.get(f"actions/runs/{execution['id']}")
    require(all(actual.get(k)==v for k,v in execution.items()),'no_write_run_unproven')
    jobs=github.get(f"actions/runs/{execution['id']}/jobs?per_page=100")
    require(jobs['total_count']==len(jobs['jobs'])==1,'no_write_jobs_unproven');job=jobs['jobs'][0]
    require(job['id']==job_id and job['run_id']==execution['id'] and job['name']=='apply'
        and job['status']=='completed' and job['conclusion']=='failure','no_write_job_unproven')
    for number,name,conclusion in ((5,'Live main and run guard with job-start validated and flags','success'),
        (6,'Install reviewed hash-pinned wheels before Google credentials','success'),
        (7,'One checkpoint Apply with protected reviews and exact readback','failure')):
        steps=[s for s in job['steps'] if s['number']==number]
        require(len(steps)==1 and steps[0]['name']==name and steps[0]['status']=='completed'
            and steps[0]['conclusion']==conclusion,'no_write_step_unproven')


def verify_guard_state(native,parent,checkpoint_value,*,github,coverage=None,core_expense_db=None,rule_enabled=False):
    """Retain every native fence; unrelated normal accounting may progress.

    Immutable audit proves the pinned attempt reached no reservation/financial
    entry and left the seven accounting tables unchanged. Runtime proofs pin
    the card state/anchor, rather than freezing all unrelated source ledgers.
    Later checkpoints need the existing authenticated coverage chain.
    """
    from .aupay_card_incremental_recovery import _hash,_rows
    from .aupay_card_incremental_coverage import PROTOCOL,successful_coverage_proofs
    from .aupay_card_window_preview import checkpoint
    cp=datetime.fromisoformat(checkpoint_value)
    require(cp>=datetime.fromisoformat(GUARD_CHECKPOINT),'no_write_checkpoint_regression')
    checkpoint(native,checkpoint_value)
    require(all(v['phase']=='ready' and not v['attempt'] and not v['error'] for v in parent['sources'].values()),'parent_pending')
    rows=[json.loads(r['summary_json']) for r in _rows(native,'recurring.sqlite3','recurring_runs')]
    require(sum(_hash(row)==GUARD_ANCHOR for row in rows)==1,'no_write_coverage_anchor_changed')
    if checkpoint_value==GUARD_CHECKPOINT:
        require(_hash(parent['sources']['aupay_card'])==GUARD_PARENT_CARD,'no_write_state_changed')
        if _hash(native)!=GUARD_NATIVE:
            require(core_expense_db is not None,'no_write_state_changed')
            from .aupay_card_core_expense_coverage import verify
            verify(native,checkpoint_value,db=core_expense_db,rule_enabled=rule_enabled)
        return
    coverage=successful_coverage_proofs(native,parent,checkpoint_value) if coverage is None else coverage
    successors=[r for r in rows if r.get('coverage_protocol')==PROTOCOL and r.get('checkpoint_before')==GUARD_CHECKPOINT
        and r.get('github_execution',{}).get('id') in coverage and
        datetime.fromisoformat(r['github_execution']['created_at'].replace('Z','+00:00'))>datetime.fromisoformat(GUARD_EXECUTION['created_at'].replace('Z','+00:00'))]
    require(len(successors)==1,'no_write_followup_unproven')
    proof=coverage[successors[0]['github_execution']['id']];actual=github.get(f"actions/runs/{proof['id']}")
    require(all(actual.get(k)==v for k,v in proof.items()),'no_write_followup_unproven')


def verify_run(github):
    run = github.get(f"actions/runs/{RUN}")
    require(all(run.get(k) == v for k, v in EXECUTION.items()), "no_write_run_unproven")
    jobs = github.get(f"actions/runs/{RUN}/jobs?per_page=100")
    require(jobs["total_count"] == len(jobs["jobs"]) == 1, "no_write_jobs_unproven")
    job = jobs["jobs"][0]
    require(job["id"] == JOB and job["run_id"] == RUN and job["name"] == "apply"
            and job["status"] == "completed" and job["conclusion"] == "failure", "no_write_job_unproven")
    for number, name, conclusion in (
        (5, "Live main and run guard with job-start validated and flags", "success"),
        (6, "Install reviewed hash-pinned wheels before Google credentials", "success"),
        (7, "One checkpoint Apply with protected reviews and exact readback", "failure"),
    ):
        steps = [s for s in job["steps"] if s["number"] == number]
        require(len(steps) == 1 and steps[0]["name"] == name and steps[0]["status"] == "completed"
                and steps[0]["conclusion"] == conclusion, "no_write_step_unproven")


def verify_state(native, parent, checkpoint_value, *, github, coverage=None):
    from .aupay_card_incremental_recovery import _hash, _rows
    from .aupay_card_incremental_coverage import PROTOCOL, successful_coverage_proofs
    from .aupay_card_window_preview import checkpoint
    cp = datetime.fromisoformat(checkpoint_value)
    require(cp >= datetime.fromisoformat(CHECKPOINT), "no_write_checkpoint_regression")
    checkpoint(native, checkpoint_value)  # Keeps every existing lease/journal/UNKNOWN guard.
    require(all(v["phase"] == "ready" and not v["attempt"] and not v["error"]
                for v in parent["sources"].values()), "parent_pending")
    rows = [json.loads(r["summary_json"]) for r in _rows(native, "recurring.sqlite3", "recurring_runs")]
    require(sum(_hash(r) == ANCHOR_SHA256 for r in rows) == 1, "no_write_coverage_anchor_changed")
    if checkpoint_value == CHECKPOINT:
        # Amazon checkpoint/generation and normal bank no-ops are independent
        # of the immutable card/no-write proof. Other sources remain pinned.
        require(_hash(native) == NATIVE_SHA256
                and _hash({k: v for k, v in parent["sources"].items() if k not in {"amazon", "bank"}})
                    == PARENT_SOURCES_SHA256, "no_write_state_changed")
        return
    coverage = successful_coverage_proofs(native, parent, checkpoint_value) if coverage is None else coverage
    successors = [r for r in rows if r.get("coverage_protocol") == PROTOCOL
        and r.get("checkpoint_before") == CHECKPOINT and r.get("github_execution", {}).get("id") in coverage
        and datetime.fromisoformat(r["github_execution"]["created_at"].replace("Z", "+00:00"))
            > datetime.fromisoformat(EXECUTION["created_at"].replace("Z", "+00:00"))]
    require(len(successors) == 1, "no_write_followup_unproven")
    proof = coverage[successors[0]["github_execution"]["id"]]
    actual = github.get(f"actions/runs/{proof['id']}")
    require(all(actual.get(k) == v for k, v in proof.items()), "no_write_followup_unproven")


def verify_first_financial(checkpoint_value, *, financial, money):
    """Before the first reservation only; no historical-parent SHA coupling."""
    from .aupay_card_incremental_recovery import _hash, NO_WRITE_MONEY_KEYS
    if checkpoint_value == CHECKPOINT:
        require(_hash({t + "|" + v: rows for (t, v), rows in financial().items()}) == FINANCIAL_SHA256,
                "no_write_financial_changed")
        require(_hash({k: money.read(k) for k in NO_WRITE_MONEY_KEYS}) == DOCUMENTS_SHA256,
                "no_write_money_changed")
