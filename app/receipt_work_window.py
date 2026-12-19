"""Admission and fair scheduling in the existing receipt attempt.

No writer, retry, authority or lock is provided here. Once an operation starts,
its existing durable intent and exact readback must finish even past a budget.
"""
from copy import deepcopy
import math
import re
from time import monotonic

from .drive_run_state import StateError

START_ENV = 'RECEIPT_WORK_WINDOW_START'
PROGRESS = 'receipt_intake_progress_v1'
PREPARE_SECONDS = 120
WORK_SECONDS = 300
FINISH_SECONDS = 840  # Inside the existing 900/930-second child/source limits.
SHEET_READ_LIMIT = 240


class WorkWindow:
    def __init__(self, env, *, db=None, clock=None):
        self.clock = clock or monotonic
        now = self.clock()
        try:
            self.started = float(env.get(START_ENV, now))
        except (ValueError, TypeError):
            raise StateError('receipt_work_window_invalid') from None
        if not math.isfinite(self.started) or not 0 <= now-self.started <= 930:
            raise StateError('receipt_work_window_invalid')
        self.db = db

    def can_start(self, kind='work'):
        elapsed = self.clock()-self.started
        limits = {'prepare': PREPARE_SECONDS, 'work': WORK_SECONDS,
                  'analysis': WORK_SECONDS, 'write': WORK_SECONDS,
                  'projection': 600}
        if kind not in limits:
            raise ValueError('receipt_work_kind_invalid')
        # Two independent reads, each with the existing finite 3x90s retry,
        # plus local completion/readback room. Never shrink an in-flight call.
        reserve = 600 if kind == 'analysis' else 120 if kind in {'write','projection'} else 0
        metrics = getattr(self.db, 'sheet_read_metrics', lambda: {})()
        allowed = (elapsed < limits[kind] and FINISH_SECONDS-elapsed >= reserve
                   and metrics.get('attempts', 0) < SHEET_READ_LIMIT-20)
        # Observation only: preserve the exact admission predicate and do not
        # consult a second clock, consume API budget, or interrupt started work.
        try:
            from .receipt_timing import event
            time_blocked=elapsed >= limits[kind]
            finish_blocked=FINISH_SECONDS-elapsed < reserve
            sheets_blocked=metrics.get('attempts',0) >= SHEET_READ_LIMIT-20
            event('preparation'if kind=='prepare'else'execution',event_type='admission',
                outcome='allowed'if allowed else'deferred',budget_kind=kind,
                reason='time_start'if time_blocked else'finish_reserve'if finish_blocked else'sheet_attempts'if sheets_blocked else'none',
                since_start_ms=max(0,int(elapsed*1000)),start_limit_ms=limits[kind]*1000,reserve_ms=reserve*1000,
                sheet_attempts=metrics.get('attempts',0),time_start_blocked=int(time_blocked),
                finish_reserve_blocked=int(finish_blocked),sheet_attempts_blocked=int(sheets_blocked))
        except Exception:pass
        return allowed


def progress(root):
    value = root.get(PROGRESS, {'schema': 1, 'scan': '', 'pdf': '', 'pages': {}})
    if (type(value) is not dict or set(value) != {'schema','scan','pdf','pages'}
            or type(value['schema']) is not int or value['schema'] != 1 or any(type(value[k]) is not str or
                not re.fullmatch(r'[A-Za-z0-9:_-]{0,150}', value[k]) for k in ('scan','pdf'))
            or type(value['pages']) is not dict or any(type(k) is not str or
                not re.fullmatch(r'[A-Za-z0-9_-]{1,150}',k) or type(v) is not str or
                not re.fullmatch(r'[a-f0-9]{64}',v) for k,v in value['pages'].items())):
        raise StateError('receipt_intake_progress_invalid')
    return value


def rotate(values, cursor, *, key=lambda value: value['id']):
    """A missing/removed cursor still has a stable successor; no age authority."""
    values = sorted(values, key=key)
    after = next((i for i,v in enumerate(values) if key(v) > cursor), len(values))
    return values[after:]+values[:after]


def advance(store, kind, identity, guard, *, source_id=None):
    if kind not in {'scan','pdf','page'}:
        raise ValueError('receipt_progress_kind_invalid')
    value = deepcopy(progress(store.value))
    if kind=='page':
        if source_id is None:raise ValueError('receipt_progress_source_required')
        value['pages'][source_id]=identity
    else:value[kind]=identity
    progress({PROGRESS: value})
    if value == store.value.get(PROGRESS):
        return
    guard()
    if store.transport.read() != store.payload:
        raise StateError('receipt_intake_progress_changed')
    root = deepcopy(store.value)
    root[PROGRESS] = value
    store.save(root,preserve_hosted=True)
