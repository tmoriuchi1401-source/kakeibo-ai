"""A successful capacity child must remain one parseable source result."""
from copy import deepcopy
from types import SimpleNamespace
import json
import pytest

from app import receipt_capacity_derived_steps as steps
from app import receipt_review_capacity_cutover as capacity
from app import production_flow
from app.drive_run_state import StateError
from test_receipt_capacity_derived_steps import retained_fixture


@pytest.mark.parametrize('limit,event,phase', [
    (1, 'receipt_capacity_checkpoint', 'started'),
    (8, 'receipt_capacity_controls_verified', 'verified'),
])
def test_completed_child_result_survives_the_actual_parent_parser(
        retained_fixture, monkeypatch, capsys, limit, event, phase):
    native, config, approval, args, calls, port, observer, plan, db, parent, ai = retained_fixture()
    protected = deepcopy((db.rows, parent.value, port.state['requests'], port.state['cases']))
    capsys.readouterr()
    monkeypatch.setattr(steps, 'MAX_NEW_STEPS', limit)
    counts = steps.run(native, config, approval, **dict(args, keep_stopped=True))
    progress = capsys.readouterr()
    operation = native.value[capacity.HISTORY][capacity.digest(config)]
    assert operation['phase'] == phase
    assert all(s['phase'] == 'verified' for s in operation['derived_steps']['steps'])
    assert args['status'](False, True)
    assert not {'capacity_finish', 'capacity_resume'} & set(calls)
    assert (db.rows, parent.value, port.state['requests'], port.state['cases']) == protected
    assert db.calls == ai.analyze_receipt.call_count == 0

    # The real CLI emits its one final result after returning from the worker.
    # Use the existing parent parser, without accepting a last-line fallback.
    stdout = progress.out + json.dumps(counts)
    child = SimpleNamespace(returncode=0, stdout=stdout, stderr=progress.err)
    monkeypatch.setattr(production_flow.subprocess, 'run', lambda *a, **k: child)
    assert production_flow.invoke('receipts', apply=True, env={}) == counts
    assert json.loads(stdout) == counts
    assert progress.out == ''
    assert json.loads(progress.err)['event'] == event


@pytest.mark.parametrize('stdout', [
    '{"event":"progress"}\n{"written":0}',
    '{"written":0}\n{"written":0}',
    'unexpected output\n{"written":0}',
])
def test_parent_still_rejects_mixed_or_ambiguous_results(monkeypatch, stdout):
    child = SimpleNamespace(returncode=0, stdout=stdout, stderr='')
    monkeypatch.setattr(production_flow.subprocess, 'run', lambda *a, **k: child)
    with pytest.raises(StateError, match='^source_result_invalid$'):
        production_flow.invoke('receipts', apply=True, env={})
