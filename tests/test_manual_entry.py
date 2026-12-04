import json
from uuid import UUID

import pytest

from app.manual_entry import HEADER, execute, execute_queue, queue_boundary, expense_id
from app.drive_run_state import StateError


FIRST = '12345678-1234-1234-1234-123456789abc'
CANCEL = '12345678-1234-1234-1234-123456789abd'


class FakeDB:
    def __init__(self):
        self.queue = [HEADER[:]]
        self.ledger = []
        self.writes = []

    def add(self, request_id=FIRST, payload=None):
        payload = payload or {'date': '2026-09-24', 'amount': 500, 'merchant': 'お祭り',
                              'major': 'その他', 'minor': '未分類', 'note': '', 'payment': '現金'}
        self.queue.append([request_id, 'dispatching', json.dumps(payload, ensure_ascii=False), '', '', ''])

    def get_raw(self, range_):
        assert range_ == "'_手入力受付'!A1:F"
        return [r[:] for r in self.queue]

    def set_raw_range(self, range_, rows):
        self.writes.append((range_, rows))
        if range_.startswith("'_手入力受付'!"):
            self.queue[int(range_.split('A')[-1]) - 1] = rows[0][:]
        else:
            number = int(range_.split('M')[-1])
            self.ledger[number-2][12] = rows[0][0]

    def categories(self):
        return [('その他', '未分類'), ('食費', '外食')]

    def expense_records(self):
        return {row[0]: (i, row[:]) for i, row in enumerate(self.ledger, 2)}

    def expense_index(self):
        return {row[0]: i for i, row in enumerate(self.ledger, 2)}

    def ensure_expense_status_column(self):
        pass

    def append_raw(self, sheet, rows):
        assert sheet == '支出明細'
        self.ledger.extend([row[:] for row in rows])


def test_post_and_replay_are_idempotent_and_do_not_expose_receipt():
    db = FakeDB()
    db.add()
    refreshed = []
    assert execute(db, FIRST, refresh_projection=lambda: refreshed.append(True)) == {'manual_posted': 1}
    row = db.ledger[0]
    assert row == [expense_id(FIRST), '2026-09-24', 'お祭り', '手入力', 500,
                   'その他', '未分類', '現金', 'manual', '', 'manual:' + FIRST, '', 'active']
    assert db.queue[1][1] == 'complete'
    assert execute(db, FIRST) == {'manual_ignored': 1}
    assert len(db.ledger) == len(refreshed) == 1


def test_cancel_before_post_skips_queued_request():
    db = FakeDB()
    db.add()
    db.add(CANCEL, {'target': FIRST})
    assert execute(db, CANCEL) == {'manual_cancelled': 1}
    assert execute(db, FIRST) == {'manual_ignored': 1}
    assert db.ledger == []
    assert db.queue[1][1] == 'cancelled'


def test_cancel_after_post_voids_without_deleting_ledger():
    db = FakeDB()
    db.add()
    execute(db, FIRST)
    db.add(CANCEL, {'target': FIRST})
    assert execute(db, CANCEL) == {'manual_cancelled': 1}
    assert db.ledger[0][12] == 'void'
    assert len(db.ledger) == 1
    assert db.queue[1][1] == 'cancelled'
    assert execute(db, CANCEL) == {'manual_ignored': 1}


def test_invalid_category_is_rejected_before_claim_or_ledger_write():
    db = FakeDB()
    db.add(payload={'date': '2026-09-24', 'amount': 500, 'merchant': 'お祭り',
                    'major': '食費', 'minor': '未分類', 'note': '', 'payment': '現金'})
    with pytest.raises(StateError, match='manual_payload_invalid'):
        execute(db, FIRST)
    assert db.queue[1][1] == 'error'
    assert db.ledger == []


def test_queue_preview_and_legacy_uncertain_requests_are_never_claimed():
    db = FakeDB()
    for i, state in enumerate(('dispatching', 'dispatch_failed', 'running', 'error', 'complete', 'queued')):
        db.add(f'00000000-0000-0000-0000-{i:012x}')
        db.queue[-1][1] = state
    before = json.loads(json.dumps(db.queue))
    assert execute_queue(db) == {'manual_queued': 1, 'manual_selected': 1, 'write_requests': 0}
    assert db.queue == before and db.writes == db.ledger == []
    assert execute_queue(db, apply=True)['manual_posted'] == 1
    assert db.queue[1:6] == before[1:6]
    assert len(db.ledger) == 1
    assert execute_queue(db, apply=True)['manual_posted'] == 0


def test_queued_entry_and_cancel_use_the_existing_writer_and_stable_identity():
    db = FakeDB(); db.add(); db.queue[-1][1] = 'queued'
    assert execute_queue(db, apply=True)['manual_posted'] == 1
    db.add(CANCEL, {'target': FIRST}); db.queue[-1][1] = 'queued'
    assert execute_queue(db, apply=True)['manual_cancelled'] == 1
    assert len(db.ledger) == 1 and db.ledger[0][0] == expense_id(FIRST) and db.ledger[0][12] == 'void'
    assert execute_queue(db, apply=True) == {'manual_posted': 0, 'manual_cancelled': 0, 'manual_ignored': 0}


def test_cancel_queued_before_original_never_posts_original():
    db = FakeDB(); db.add(); db.add(CANCEL, {'target': FIRST})
    db.queue[1], db.queue[2] = db.queue[2], db.queue[1]
    for row in db.queue[1:]: row[1] = 'queued'
    result = execute_queue(db, apply=True)
    assert result == {'manual_posted': 0, 'manual_cancelled': 1, 'manual_ignored': 1}
    assert db.ledger == []


@pytest.mark.parametrize('state', ['dispatching','dispatch_failed','running','error'])
def test_fresh_cancel_cannot_adopt_historical_uncertain_attempt(state):
    db = FakeDB(); db.add(); db.queue[-1][1] = state
    before = db.queue[1][:]
    db.add(CANCEL, {'target': FIRST}); db.queue[-1][1] = 'queued'
    with pytest.raises(StateError, match='manual_cancel_reconciliation_required'):
        execute_queue(db, apply=True)
    assert db.queue[1] == before and db.ledger == []
    assert db.queue[2][1] == 'error'
    assert execute_queue(db, apply=True)['manual_cancelled'] == 0


def test_queue_changed_snapshot_stops_before_writing():
    db = FakeDB(); db.add(); db.queue[-1][1] = 'queued'
    original = db.get_raw
    reads = []
    def race(range_):
        reads.append(True)
        if len(reads) == 2: db.queue[1][2] = '{}'
        return original(range_)
    db.get_raw = race
    with pytest.raises(StateError, match='manual_request_changed'):
        execute_queue(db, apply=True)
    assert db.writes == db.ledger == []


def test_unknown_append_is_not_retried_by_the_next_queue_run():
    db = FakeDB(); db.add(); db.queue[-1][1] = 'queued'
    calls = []
    def unknown(sheet, rows):
        calls.append(rows)
        db.ledger.extend(rows)
        raise RuntimeError('synthetic append response lost')
    db.append_raw = unknown
    with pytest.raises(RuntimeError): execute_queue(db, apply=True)
    assert db.queue[1][1] == 'error'
    assert execute_queue(db, apply=True)['manual_posted'] == 0
    assert len(calls) == len(db.ledger) == 1


def test_six_hour_or_longer_wait_does_not_expire_or_repost_an_accepted_request():
    db = FakeDB(); db.add(); db.queue[1][1] = 'queued'
    db.queue[1][3] = '2026-11-01T15:12:00Z'  # Older than a six-hour/month boundary.
    saved = db.queue[1][:]
    assert execute_queue(db, apply=True)['manual_posted'] == 1
    assert db.queue[1][0] == saved[0] and db.queue[1][2:4] == saved[2:4]
    assert db.ledger[0][0] == expense_id(FIRST)
    assert execute_queue(db, apply=True)['manual_posted'] == 0
    assert len(db.ledger) == 1


def test_cancel_accepted_during_wait_prevents_even_a_temporary_expense():
    db = FakeDB(); db.add(); db.add(CANCEL, {'target': FIRST})
    for row in db.queue[1:]:
        row[1] = 'queued'; row[3] = '2026-11-30T15:13:00Z'
    refreshes = []
    assert execute_queue(db, apply=True, refresh_projection=lambda: refreshes.append(True)) == {
        'manual_posted': 0, 'manual_cancelled': 1, 'manual_ignored': 1}
    assert db.ledger == refreshes == []
    assert db.queue[1][1] == 'cancelled' and db.queue[2][1] == 'complete'
    before = [row[:] for row in db.queue]
    assert execute_queue(db, apply=True)['manual_posted'] == 0
    assert db.queue == before


def test_cancel_after_the_old_first_batch_boundary_is_checked_before_its_original():
    db = FakeDB()
    ids = [str(UUID(int=i+1)) for i in range(10)]
    for request_id in ids:
        db.add(request_id); db.queue[-1][1] = 'queued'
    db.add(CANCEL, {'target': ids[0]}); db.queue[-1][1] = 'queued'
    first = execute_queue(db, apply=True)
    assert first == {'manual_posted': 8, 'manual_cancelled': 1, 'manual_ignored': 1}
    assert expense_id(ids[0]) not in db.expense_index()
    assert db.queue[10][1] == 'queued'  # Unclaimed remainder persists for the next run.
    assert execute_queue(db, apply=True)['manual_posted'] == 1
    assert len(db.ledger) == 9 and len(db.expense_index()) == 9


@pytest.mark.parametrize('delivered', [False, True])
def test_unknown_cancel_response_never_posts_the_original_in_the_next_run(delivered):
    db = FakeDB(); db.add(); db.add(CANCEL, {'target': FIRST})
    for row in db.queue[1:]: row[1] = 'queued'
    original_update = db.set_raw_range
    def unknown(range_, rows):
        if range_ == "'_手入力受付'!A2":
            if delivered: original_update(range_, rows)
            raise RuntimeError('synthetic cancellation response lost')
        original_update(range_, rows)
    db.set_raw_range = unknown
    with pytest.raises(RuntimeError): execute_queue(db, apply=True)
    assert db.queue[2][1] == 'error' and db.ledger == []
    before = [row[:] for row in db.queue]
    if delivered:
        assert execute_queue(db, apply=True)['manual_posted'] == 0
    else:
        with pytest.raises(StateError, match='manual_cancel_reconciliation_required'):
            execute_queue(db, apply=True)
    assert db.queue == before and db.ledger == []


def test_manual_schedule_utc_maps_to_the_four_approved_jst_times():
    from datetime import datetime, timedelta, timezone
    from pathlib import Path
    import yaml
    workflow = yaml.safe_load((Path(__file__).parents[1]/'.github/workflows/manual-entry.yml').read_text())
    trigger = workflow.get('on', workflow.get(True))
    cron = trigger['schedule'][0]['cron']
    assert cron == '12 3,9,15,21 * * *'
    minute, hours, *_ = cron.split()
    times = sorted(datetime(2026, 12, 31, int(hour), int(minute), tzinfo=timezone.utc)
                   .astimezone(timezone(timedelta(hours=9))).strftime('%H:%M') for hour in hours.split(','))
    assert times == ['00:12', '06:12', '12:12', '18:12']
    assert trigger['workflow_dispatch']['inputs']['mode']['options'] == ['preview', 'apply']
    assert workflow['concurrency']['group'] == 'kakeibo-production'


def queue_env():
    return {'GITHUB_ACTIONS': 'true', 'RUNNER_ENVIRONMENT': 'github-hosted', 'RUNNER_OS': 'Linux',
        'GITHUB_RUN_ATTEMPT': '1', 'GITHUB_WORKFLOW_SHA': 'a'*40,
        'GITHUB_REF': 'refs/heads/main', 'GITHUB_REPOSITORY': 'tmoriuchi1401-source/kakeibo-ai',
        'GITHUB_WORKFLOW_REF': 'tmoriuchi1401-source/kakeibo-ai/.github/workflows/manual-entry.yml@refs/heads/main',
        'GITHUB_EVENT_NAME': 'schedule', 'GITHUB_SHA': 'a'*40, 'KAKEIBO_VALIDATED_MAIN_SHA': 'a'*40,
        'KAKEIBO_PRODUCTION_ENABLED': 'true', 'KAKEIBO_LEGACY_DISABLED': 'true',
        'KAKEIBO_MANUAL_QUEUE_MODE': 'preview', 'MANUAL_QUEUE_MODE': 'preview'}


@pytest.mark.parametrize('key,value', [('KAKEIBO_MANUAL_QUEUE_MODE', 'off'), ('GITHUB_RUN_ATTEMPT','2'),
    ('GITHUB_EVENT_NAME','pull_request'), ('GITHUB_WORKFLOW_SHA','b'*40), ('MANUAL_REQUEST_ID',FIRST),
    ('RUNNER_ENVIRONMENT','self-hosted'), ('RUNNER_DEBUG','1'), ('GITHUB_WORKFLOW_REF','other'),
    ('MANUAL_QUEUE_MODE','apply')])
def test_queue_launch_boundary_rejects_other_paths(key, value):
    env = queue_env(); queue_boundary(env, 'a'*40); env[key] = value
    with pytest.raises(StateError): queue_boundary(env, 'a'*40)


def test_manual_main_rejects_invalid_boundary_before_google_clients(monkeypatch, capsys):
    import app.manual_entry as module
    import subprocess
    monkeypatch.setattr(subprocess, 'check_output', lambda *a, **k: 'a'*40)
    monkeypatch.setattr(module, 'SheetsDB', lambda *a, **k: pytest.fail('Google client before boundary'))
    monkeypatch.setenv('KAKEIBO_MANUAL_QUEUE_MODE', 'off')
    with pytest.raises(SystemExit): module.main()
    assert json.loads(capsys.readouterr().out) == {'success': False, 'error': 'manual_entry_failed'}
