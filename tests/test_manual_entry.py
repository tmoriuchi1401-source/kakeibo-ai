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
