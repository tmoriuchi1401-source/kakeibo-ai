"""Standard-library-only manual/daily boundary, before Google credentials."""
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime
import io
import json
import logging
import os
import re
from pathlib import Path
import socket
import subprocess
import sys

from .aupay_card_window_preview import END, FLAGS, REPO, ROOT, SOURCE, GitHub, require
from .aupay_card_incremental_recovery import FAILED_RUN, FAILED_SHA, RECOVERED_CHECKPOINT, verify_failed_run
from .aupay_card_incremental_recovery import (
    NO_WRITE_RUN, NO_WRITE_SHA, NO_WRITE_CHECKPOINT, verify_no_write_run,
    CATCHUP_NO_WRITE_RUN, CATCHUP_NO_WRITE_CHECKPOINT, CATCHUP_NO_WRITE_EXECUTION, verify_catchup_no_write_state,
)
from . import aupay_card_scheduled_no_write as scheduled_no_write
from . import aupay_card_december_no_write as december_no_write
from .aupay_card_reconciliation_diagnostics import exception_summary

WORKFLOW = "aupay-card-incremental-apply.yml"
CONFIRM = "APPLY_CHECKPOINT_FRESH_PLAN_ONCE"
DAILY_CRON = "23 0 * * *"


def verify_skipped_run(github, prior):
    """Only a fully skipped apply job proves no Apply body ever started."""
    run = github.get(f"actions/runs/{prior['id']}")
    require(run["id"] == prior["id"] and run["head_sha"] == prior["head_sha"]
            and run["head_branch"] == "main" and run["run_attempt"] == 1
            and run["status"] == "completed" and run["conclusion"] == "skipped"
            and run["event"] in {"schedule", "workflow_dispatch"}
            and run["path"] == ".github/workflows/" + WORKFLOW, "skipped_run_unproven")
    jobs = github.get(f"actions/runs/{prior['id']}/jobs?per_page=100")
    require(jobs["total_count"] == len(jobs["jobs"]) == 1, "skipped_jobs_unproven")
    job = jobs["jobs"][0]
    require(job["name"] == "apply" and job["status"] == "completed"
            and job["conclusion"] == "skipped" and job.get("steps") == [],
            "skipped_apply_body_unproven")


def controls(env, head, github, *, expected_checkpoint=None, reconciliation_state=None,
             defer_reconciliation=False,core_expense_db=None,rule_enabled=False):
    scheduled = env.get("GITHUB_EVENT_NAME") == "schedule"
    require(len(head) == 40 and all(c in "0123456789abcdef" for c in head), "commit_invalid")
    require(env.get("GITHUB_ACTIONS") == "true" and env.get("GITHUB_REPOSITORY") == REPO
            and env.get("GITHUB_REF") == "refs/heads/main"
            and env.get("GITHUB_EVENT_NAME") in {"workflow_dispatch", "schedule"}, "main_event_required")
    require(head == env.get("GITHUB_SHA") == env.get("WORKFLOW_SHA")
            == env.get("EXPECTED_COMMIT") == env.get("KAKEIBO_VALIDATED_MAIN_SHA"), "commit_mismatch")
    require(env.get("WORKFLOW_REF") == f"{REPO}/.github/workflows/{WORKFLOW}@refs/heads/main",
            "workflow_mismatch")
    require(env.get("GITHUB_RUN_ATTEMPT") == "1", "attempt_one_required")
    if scheduled:
        require(env.get("KAKEIBO_CARD_SCHEDULE_ENABLED") == "true", "card_schedule_disabled")
        event = json.loads(Path(env["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8"))
        require(env.get("SCHEDULE_CRON") == event.get("schedule") == DAILY_CRON,
                "card_schedule_cron_mismatch")
        # Native is unavailable before credential injection. Never read or
        # export a manual input/GitHub Variable as the scheduled checkpoint.
        checkpoint_value = expected_checkpoint
    else:
        require(env.get("GITHUB_ACTOR") == env.get("GITHUB_TRIGGERING_ACTOR") == REPO.split("/")[0]
                and env.get("CONFIRM") == CONFIRM, "owner_once_approval_required")
        require(expected_checkpoint is None or expected_checkpoint == env["EXPECTED_CHECKPOINT"],
                "manual_checkpoint_override_forbidden")
        checkpoint_value = env["EXPECTED_CHECKPOINT"]
    require(env.get("PREVIEW_SOURCE") == SOURCE, "source_forbidden")
    cp = datetime.fromisoformat(checkpoint_value) if checkpoint_value is not None else None
    if cp is not None:
        require(cp.tzinfo is not None and cp.utcoffset() is not None and not cp.microsecond
                and cp.isoformat() == checkpoint_value and cp >= datetime.fromisoformat(END),
                "checkpoint_invalid")
    cutoff = env.get("CUTOFF", "")
    plan_sha = env.get("EXPECTED_PLAN_SHA256", "")
    require(not scheduled or not (cutoff or plan_sha), "scheduled_cutoff_forbidden")
    require(not plan_sha or bool(cutoff), "cutoff_plan_required")
    if cutoff:
        require(bool(re.fullmatch(r"[0-9a-f]{64}",plan_sha)),"cutoff_plan_required")
        end = datetime.fromisoformat(cutoff)
        require(cp is not None and end.tzinfo is not None and end.utcoffset() is not None
                and not end.microsecond and end.isoformat() == cutoff and end.utcoffset().total_seconds() == 32400
                and 0 < (end-cp).total_seconds() <= 12*86400, "cutoff_invalid")
    require(env.get("RUNNER_DEBUG", "0") != "1" and not env.get("ACTIONS_STEP_DEBUG")
            and not env.get("ACTIONS_RUNNER_DEBUG"), "debug_forbidden")
    require(all(env.get(k) == v for k, v in FLAGS.items()), "production_flags_mismatch")
    require(github.get("git/ref/heads/main")["object"]["sha"] == head, "main_changed")
    current = int(env["GITHUB_RUN_ID"])
    require(current not in december_no_write.RECORDS, "previous_dispatch_no_retry")
    require(current not in {CATCHUP_NO_WRITE_RUN, scheduled_no_write.RUN,scheduled_no_write.GUARD_RUN,scheduled_no_write.PRE_CREDENTIAL_RUN,
        scheduled_no_write.CORE_EXPENSE_GUARD_RUN}, "previous_dispatch_no_retry")
    run = github.get(f"actions/runs/{current}")
    require(run["id"] == current and run["head_sha"] == head and run["run_attempt"] == 1
            and run["event"] == env["GITHUB_EVENT_NAME"]
            and run["path"] == ".github/workflows/" + WORKFLOW
            and (cp is None or datetime.fromisoformat(run["created_at"].replace("Z", "+00:00")) > cp),
            "run_identity_mismatch")
    for status in ("in_progress", "queued", "waiting", "pending", "requested"):
        runs = github.get(f"actions/runs?status={status}&per_page=100")
        require(runs["total_count"] <= 100 and len(runs["workflow_runs"]) == runs["total_count"],
                "run_inventory_incomplete")
        require(all(r["id"] == current for r in runs["workflow_runs"]), "competing_run")
    return history_controls(github, head, current=current, checkpoint_value=checkpoint_value,
        reconciliation_state=reconciliation_state, defer_reconciliation=defer_reconciliation, scheduled=scheduled,receipt_env=env,
        core_expense_db=core_expense_db,rule_enabled=rule_enabled)


def history_controls(github, head, *, checkpoint_value, current=None,
                     reconciliation_state=None, defer_reconciliation=False, scheduled=False,receipt_env=None,
                     core_expense_db=None,rule_enabled=False):
    """Shared GET-only Apply history proof, also usable by the real Preview.

    Preview has its own authenticated workflow identity and no Apply run to
    exclude. Apply always supplies its current identity after live controls.
    This function grants no reservation, capability or write authority.
    """
    from .aupay_card_history_reads import HistoryProofReads
    if isinstance(github, HistoryProofReads):
        github.begin_history_epoch()
        github.prime_history()
    cp = datetime.fromisoformat(checkpoint_value) if checkpoint_value is not None else None
    require(current not in december_no_write.RECORDS, "previous_dispatch_no_retry")
    # All revisions and all pages. A dispatch after the approved checkpoint
    # consumes that checkpoint even if it failed before credential injection.
    # Completed successes older than a newer checkpoint allow daily reuse. The
    # one pinned reconciled failure additionally mandates protected state proof.
    seen, page, total = set(), 1, None
    recovered_failure = False
    no_write_failure = False
    catchup_no_write_failure = False
    scheduled_no_write_failure = False
    guard_no_write_failure = False
    december_failures = set()
    december_state_verified = False
    proofs = {}
    coverage = {}
    if reconciliation_state is not None:
        require(cp is not None, "reconciliation_checkpoint_required")
        from .aupay_card_incremental_recovery import preserved_unknown_proofs
        proofs = preserved_unknown_proofs(*reconciliation_state, checkpoint_value)
        from .aupay_card_incremental_recovery import reservation_receipts
        for receipt in reservation_receipts(*reconciliation_state,checkpoint_value,env=receipt_env):
            failure=receipt['record']['failed_execution'];operator=receipt['operator']
            actual_operator=github.get(f"actions/runs/{operator['id']}")
            require(all(actual_operator.get(k)==v for k,v in operator.items())
                and actual_operator['status']=='completed' and actual_operator['conclusion'] in {'success','failure'},
                'reservation_failure_unproven')
            actual=github.get(f"actions/runs/{failure['id']}")
            require(all(actual.get(k)==v for k,v in failure.items()),'reservation_failure_unproven')
            jobs=github.get(f"actions/runs/{failure['id']}/jobs?per_page=100")
            require(jobs['total_count']==len(jobs['jobs'])==1 and jobs['jobs'][0]['id']==receipt['record']['failed_job_id']
                and jobs['jobs'][0]['conclusion']=='failure','reservation_failure_unproven')
            require(failure['id'] not in proofs,'reservation_receipt_invalid')
            proofs[failure['id']]=failure
        from .aupay_card_incremental_coverage import successful_coverage_proofs
        coverage = successful_coverage_proofs(*reconciliation_state, checkpoint_value)
        # Repair executions can occur weeks AFTER the business coverage time.
        # Every archived failure, including other repair workflows, must still
        # match its actual attempt; a checkpoint timestamp is not its clock.
        for failure_id,expected in proofs.items():
            actual=github.get(f"actions/runs/{failure_id}")
            require(all(actual.get(k)==v for k,v in expected.items()),"previous_dispatch_no_retry")
        from .aupay_card_reservation_recovery import summaries
        for completed in summaries(reconciliation_state[0]).values():
            if completed.get("status")=="complete" and completed.get("github_execution"):
                identity=completed["github_execution"]
                actual=github.get(f"actions/runs/{identity['id']}")
                require(actual.get("status")=="completed" and actual.get("conclusion")=="success"
                        and all(actual.get(k)==v for k,v in identity.items()),"recovery_completion_execution_unproven")
    while True:
        result = github.get(f"actions/workflows/{WORKFLOW}/runs?per_page=100&page={page}")
        if total is None:
            total = result["total_count"]
        require(total == result["total_count"] and 1 <= total <= 10000, "run_inventory_incomplete")
        runs = result["workflow_runs"]
        require(len(runs) == min(100, total - len(seen)), "run_inventory_incomplete")
        for prior in runs:
            require(prior["id"] not in seen, "run_inventory_incomplete")
            seen.add(prior["id"])
            if prior["id"] == current:
                require(prior["head_sha"] == head and prior["run_attempt"] == 1, "run_identity_mismatch")
                continue
            if prior['id'] in december_no_write.RECORDS:
                require(all(prior.get(k) == v for k, v in december_no_write.execution(prior['id']).items()),
                    'no_write_run_unproven')
                december_no_write.verify_run(github, prior['id'])
                require(defer_reconciliation or reconciliation_state is not None, 'no_write_state_required')
                if reconciliation_state is not None and not december_state_verified:
                    december_no_write.verify_state(*reconciliation_state, checkpoint_value, github=github, coverage=coverage)
                    december_state_verified = True
                december_failures.add(prior['id'])
                continue
            if prior['id']==scheduled_no_write.CORE_EXPENSE_GUARD_RUN:
                require(all(prior.get(k)==v for k,v in scheduled_no_write.CORE_EXPENSE_GUARD_EXECUTION.items()),'no_write_run_unproven')
                scheduled_no_write.verify_core_expense_guard_run(github)
                require(defer_reconciliation or reconciliation_state is not None,'no_write_state_required')
                if reconciliation_state is not None:
                    scheduled_no_write.verify_precredential_state(*reconciliation_state,checkpoint_value)
                continue
            if prior['id']==scheduled_no_write.PRE_CREDENTIAL_RUN:
                require(all(prior.get(k)==v for k,v in scheduled_no_write.PRE_CREDENTIAL_EXECUTION.items()),'no_write_run_unproven')
                scheduled_no_write.verify_precredential_run(github)
                require(defer_reconciliation or reconciliation_state is not None,'no_write_state_required')
                if reconciliation_state is not None:
                    scheduled_no_write.verify_precredential_state(*reconciliation_state,checkpoint_value)
                continue
            if prior['id']==scheduled_no_write.GUARD_RUN:
                require(all(prior.get(k)==v for k,v in scheduled_no_write.GUARD_EXECUTION.items()),'no_write_run_unproven')
                scheduled_no_write.verify_guard_run(github)
                require(defer_reconciliation or reconciliation_state is not None,'no_write_state_required')
                if reconciliation_state is not None:
                    scheduled_no_write.verify_guard_state(*reconciliation_state,checkpoint_value,github=github,coverage=coverage,
                        core_expense_db=core_expense_db,rule_enabled=rule_enabled)
                guard_no_write_failure=True
                continue
            if prior["id"] == scheduled_no_write.RUN:
                require(cp is None or cp >= datetime.fromisoformat(scheduled_no_write.CHECKPOINT),
                        "no_write_checkpoint_regression")
                require(all(prior.get(k) == v for k, v in scheduled_no_write.EXECUTION.items()),
                        "no_write_run_unproven")
                scheduled_no_write.verify_run(github)
                require(defer_reconciliation or reconciliation_state is not None, "no_write_state_required")
                if reconciliation_state is not None:
                    scheduled_no_write.verify_state(*reconciliation_state, checkpoint_value,
                        github=github, coverage=coverage)
                scheduled_no_write_failure = True
                continue
            if prior["id"] == FAILED_RUN:
                require(cp is None or cp >= datetime.fromisoformat(RECOVERED_CHECKPOINT),
                        "reconciled_checkpoint_regression")
                require(prior["head_sha"] == FAILED_SHA and prior["run_attempt"] == 1
                        and prior["status"] == "completed" and prior["conclusion"] == "failure",
                        "reconciled_run_identity_unproven")
                verify_failed_run(github)
                recovered_failure = True
                continue
            if prior["id"] == NO_WRITE_RUN:
                require(cp is None or cp >= datetime.fromisoformat(NO_WRITE_CHECKPOINT),
                        "no_write_checkpoint_regression")
                require(prior["head_sha"] == NO_WRITE_SHA and prior["run_attempt"] == 1
                        and prior["status"] == "completed" and prior["conclusion"] == "failure",
                        "no_write_run_unproven")
                verify_no_write_run(github)
                no_write_failure = True
                continue
            if prior["id"] == CATCHUP_NO_WRITE_RUN:
                require(cp is None or cp >= datetime.fromisoformat(CATCHUP_NO_WRITE_CHECKPOINT),
                        "no_write_checkpoint_regression")
                require(all(prior.get(k) == v for k,v in CATCHUP_NO_WRITE_EXECUTION.items()),
                        "no_write_run_unproven")
                verify_no_write_run(github, CATCHUP_NO_WRITE_RUN)
                require(defer_reconciliation or reconciliation_state is not None, "no_write_state_required")
                if reconciliation_state is not None:
                    verify_catchup_no_write_state(*reconciliation_state, checkpoint_value,receipt_env=receipt_env)
                catchup_no_write_failure = True
                continue
            if prior["status"] == "completed" and prior["conclusion"] == "skipped":
                require(prior["run_attempt"] == 1, "skipped_attempt_unproven")
                verify_skipped_run(github, prior)
                continue
            if prior["status"] == "completed" and prior["conclusion"] == "failure":
                # Precredential inspection may defer proof, never authorize an
                # effect. The runtime repeats this with protected Google state
                # BEFORE prepare/begin/writer. Default callers still deny it.
                require(isinstance(prior.get("created_at"), str), "previous_dispatch_no_retry")
                require(prior["run_attempt"] == 1,
                        "previous_dispatch_no_retry")
                if not defer_reconciliation:
                    actual = github.get(f"actions/runs/{prior['id']}") if prior["id"] in proofs else {}
                    require(prior["id"] in proofs and all(prior.get(k) == actual.get(k) == v
                            for k, v in proofs[prior["id"]].items()),
                            "previous_dispatch_no_retry")
                continue
            historical = cp is not None and datetime.fromisoformat(prior["created_at"].replace("Z", "+00:00")) >= cp
            require(prior["status"] == "completed" and prior["conclusion"] == "success"
                    and prior["run_attempt"] == 1 and (not historical or defer_reconciliation
                        or (prior["id"] in coverage and all(prior.get(k) == v for k,v in coverage[prior["id"]].items()))),
                    "previous_dispatch_no_retry")
        if len(seen) == total:
            break
        page += 1
    require(current is None or current in seen, "run_inventory_incomplete")
    if cp is not None and cp >= datetime.fromisoformat(december_no_write.CHECKPOINT):
        require(december_failures == set(december_no_write.RECORDS), 'no_write_history_missing')
    if scheduled or (cp is not None and cp >= datetime.fromisoformat(RECOVERED_CHECKPOINT)):
        require(recovered_failure, "reconciled_history_missing")
    if cp is not None and cp >= datetime.fromisoformat(NO_WRITE_CHECKPOINT):
        require(no_write_failure, "no_write_history_missing")
    if cp is not None and cp >= datetime.fromisoformat(CATCHUP_NO_WRITE_CHECKPOINT):
        require(catchup_no_write_failure, "no_write_history_missing")
    if cp is not None and cp >= datetime.fromisoformat(scheduled_no_write.CHECKPOINT):
        require(scheduled_no_write_failure, "no_write_history_missing")
    if cp is not None and cp>=datetime.fromisoformat(scheduled_no_write.GUARD_CHECKPOINT):
        require(guard_no_write_failure,'no_write_history_missing')
    # True mandates protected native/parent proof before any prepare or writer.
    return recovered_failure


def main():
    logging.disable(logging.CRITICAL)
    socket.setdefaulttimeout(30)
    try:
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            require(not sys.argv[1:], "arguments_forbidden")
            env = dict(os.environ)
            head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
            controls(env, head, GitHub(env), defer_reconciliation=True)
        result = dict(success=True, guard=True)
    except BaseException as error:
        result = dict(success=False, error="incremental_guard_stopped_no_retry",diagnostic=exception_summary(error))
    print(json.dumps(result, sort_keys=True))
    return 0 if result["success"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
