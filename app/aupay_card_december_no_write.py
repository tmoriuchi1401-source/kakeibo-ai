"""Ten fixed, independently audited no-effect attempts; no replay authority.

This extends the existing fixed no-write proof path, not the reservation
recovery path. No failure is accepted from its conclusion or log text alone.
Private audit payloads remain outside Git; only immutable metadata and hashes
are pinned here. Current ordinary authority and all old fences still apply.
"""
from datetime import datetime
import json

from .aupay_card_window_preview import require

# Generated from the independent GET/code/state audit, never caller input.
CHECKPOINT = '2026-12-08T20:02:46+09:00'
NATIVE_SHA256 = 'cc4e180f6b0622b035d73b16bf71934ba7a43146c81cbf76512fd9146397b2ca'
PARENT_CARD_SHA256 = '51f6a9511d9bb0e1e56133be31a70520895d9cc16d62f20172f275e73c21fc94'
ANCHOR_SHA256 = '0b49858c451a028735e732ed892867b3c420f5efd892c68bfd1d6374e5b4a0b6'
AUDIT_BYTES_SHA256 = '73246b784c57b34ec08d083bc5f37497342bc4bd33ee46289db8dfb95a9edd8a'
RECORDS = {48294091664: {'created_at': '2026-12-09T11:42:21Z',
               'head_sha': '53718f96aa86100b099ce8b14d0fd4f1c1408b54',
               'job_id': 148268810014,
               'stage': 'release_guard',
               'workflow_blob': 'c72e0553e8d226330230c05c7661f1cdfa630095'},
 48569947159: {'created_at': '2026-12-10T14:36:57Z',
               'head_sha': 'de99149e3b00644d0d3bf265633f5fcba85dfc23',
               'job_id': 149234916439,
               'stage': 'native_guard',
               'workflow_blob': 'c72e0553e8d226330230c05c7661f1cdfa630095'},
 48813281480: {'created_at': '2026-12-11T15:25:07Z',
               'head_sha': 'd164ad99d638d0d735862c8d2fdaffc1cbf01588',
               'job_id': 150082095154,
               'stage': 'native_guard',
               'workflow_blob': 'c72e0553e8d226330230c05c7661f1cdfa630095'},
 48988297864: {'created_at': '2026-12-12T14:55:52Z',
               'head_sha': 'f4869e4272f5d823712eef8767ee3ea9361b38f4',
               'job_id': 150676767425,
               'stage': 'precredential',
               'workflow_blob': 'c72e0553e8d226330230c05c7661f1cdfa630095'},
 49116425441: {'created_at': '2026-12-13T13:37:45Z',
               'head_sha': '4511c28c29a1ceb4421eadc16c6a990a280820d0',
               'job_id': 151087630459,
               'stage': 'precredential',
               'workflow_blob': 'c72e0553e8d226330230c05c7661f1cdfa630095'},
 49310157350: {'created_at': '2026-12-14T14:32:43Z',
               'head_sha': 'f99f2bab4b39d4ba39ddd1e51e2f6745e031b5fa',
               'job_id': 151725221523,
               'stage': 'precredential',
               'workflow_blob': 'c72e0553e8d226330230c05c7661f1cdfa630095'},
 49629974292: {'created_at': '2026-12-15T19:39:58Z',
               'head_sha': 'acda92630f9f91a937ea447e028876fa5daf0aa7',
               'job_id': 152848089349,
               'stage': 'native_guard',
               'workflow_blob': 'c72e0553e8d226330230c05c7661f1cdfa630095'},
 49789441138: {'created_at': '2026-12-16T11:48:09Z',
               'head_sha': '5484f645e8663db221c2ba64cfe6c564486b73f5',
               'job_id': 153393447629,
               'stage': 'native_guard',
               'workflow_blob': 'c72e0553e8d226330230c05c7661f1cdfa630095'},
 50233730007: {'created_at': '2026-12-18T05:38:08Z',
               'head_sha': '1499639935be7ffee5595fd4c349ff51f9dc0db7',
               'job_id': 154929613659,
               'stage': 'native_guard',
               'workflow_blob': 'c72e0553e8d226330230c05c7661f1cdfa630095'},
 50449015862: {'created_at': '2026-12-19T05:28:32Z',
               'head_sha': 'acc10a14044ecd1dc0085700eb2cdfbdf707742b',
               'job_id': 155662670263,
               'stage': 'native_guard',
               'workflow_blob': '75a0af134c29d513bb0809deb033b38a966ad813'}}


def execution(run_id):
    record = RECORDS[run_id]
    return dict(id=run_id, head_sha=record['head_sha'], head_branch='main',
        run_attempt=1, status='completed', conclusion='failure', event='schedule',
        path='.github/workflows/aupay-card-incremental-apply.yml',
        created_at=record['created_at'])


def verify_run(github, run_id):
    require(run_id in RECORDS, 'no_write_run_unproven')
    record = RECORDS[run_id]
    actual = github.get(f'actions/runs/{run_id}')
    require(all(actual.get(k) == v for k, v in execution(run_id).items()), 'no_write_run_unproven')
    require(actual.get('actor', {}).get('login') == actual.get('triggering_actor', {}).get('login')
        == 'tmoriuchi1401-source', 'no_write_run_unproven')
    workflow = github.get('contents/.github/workflows/aupay-card-incremental-apply.yml?ref=' + record['head_sha'])
    require(workflow.get('sha') == record['workflow_blob'], 'no_write_run_unproven')
    jobs = github.get(f'actions/runs/{run_id}/jobs?per_page=100')
    require(jobs['total_count'] == len(jobs['jobs']) == 1, 'no_write_jobs_unproven')
    job = jobs['jobs'][0]
    require(job['id'] == record['job_id'] and job['run_id'] == run_id and job['name'] == 'apply'
        and job['status'] == 'completed' and job['conclusion'] == 'failure'
        and job.get('labels') == ['ubuntu-24.04'] and job.get('runner_group_name') == 'GitHub Actions',
        'no_write_job_unproven')
    precredential = record['stage'] == 'precredential'
    for number, name, conclusion in (
        (2, 'Reject debug logging before credential injection', 'skipped'),
        (3, 'Run actions/checkout@11bd71901bbe5b1630ceea73d27597364c9af683', 'success'),
        (4, 'Run actions/setup-python@a26af69be951a213d495a4c3e4e4022e16d87065', 'success'),
        (5, 'Live main and run guard with job-start validated and flags', 'failure' if precredential else 'success'),
        (6, 'Install reviewed hash-pinned wheels before Google credentials', 'skipped' if precredential else 'success'),
        (7, 'One checkpoint Apply with protected reviews and exact readback', 'skipped' if precredential else 'failure'),
    ):
        steps = [s for s in job['steps'] if s['number'] == number]
        require(len(steps) == 1 and steps[0]['name'] == name and steps[0]['status'] == 'completed'
            and steps[0]['conclusion'] == conclusion, 'no_write_step_unproven')


def verify_state(native, parent, checkpoint_value, *, github, coverage=None):
    """Pin the initial image; later progress needs its real coverage chain."""
    from .aupay_card_incremental_recovery import _hash, _rows
    from .aupay_card_incremental_coverage import PROTOCOL, successful_coverage_proofs
    from .aupay_card_window_preview import checkpoint
    require(checkpoint_value is not None, 'no_write_state_required')
    cp = datetime.fromisoformat(checkpoint_value)
    require(cp >= datetime.fromisoformat(CHECKPOINT), 'no_write_checkpoint_regression')
    checkpoint(native, checkpoint_value)  # Leases, unsealed capability and UNKNOWN journal guards.
    require(all(v['phase'] == 'ready' and not v['attempt'] and not v['error']
        for v in parent['sources'].values()), 'parent_pending')
    rows = [json.loads(r['summary_json']) for r in _rows(native, 'recurring.sqlite3', 'recurring_runs')]
    require(sum(_hash(r) == ANCHOR_SHA256 for r in rows) == 1, 'no_write_coverage_anchor_changed')
    if checkpoint_value == CHECKPOINT:
        require(_hash(native) == NATIVE_SHA256 and _hash(parent['sources']['aupay_card']) == PARENT_CARD_SHA256,
            'no_write_state_changed')
        return
    coverage = successful_coverage_proofs(native, parent, checkpoint_value) if coverage is None else coverage
    last_failure = max(datetime.fromisoformat(r['created_at'].replace('Z', '+00:00')) for r in RECORDS.values())
    successors = [r for r in rows if r.get('coverage_protocol') == PROTOCOL
        and r.get('checkpoint_before') == CHECKPOINT and r.get('github_execution', {}).get('id') in coverage
        and datetime.fromisoformat(r['github_execution']['created_at'].replace('Z', '+00:00')) > last_failure]
    require(len(successors) == 1, 'no_write_followup_unproven')
    proof = coverage[successors[0]['github_execution']['id']]
    actual = github.get(f"actions/runs/{proof['id']}")
    require(all(actual.get(k) == v for k, v in proof.items()), 'no_write_followup_unproven')
