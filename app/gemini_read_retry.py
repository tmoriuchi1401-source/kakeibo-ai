"""Finite retries of explicitly gated AI reads; no writer or generic wrapper."""
import random
from .receipt_timing import timed
import time
from contextvars import ContextVar
from .gemini_errors import transient_read_metadata

MAX_READ_ATTEMPTS = 3
MAX_INLINE_WAIT = 30
_RETRY_INDEX = ContextVar('receipt_read_retry_index',default=0)


def retry_index():
    """Observability only; never changes retry eligibility or attempts."""
    return _RETRY_INDEX.get()


def read(operation, *, sleep=time.sleep, jitter=random.uniform, clock=time.time):
    # operation rechecks the exact payload, privacy, current source and durable
    # reservation on EVERY wire attempt, including after waiting.
    for attempt in range(MAX_READ_ATTEMPTS):
        try:
            token=_RETRY_INDEX.set(attempt)
            try:return operation()
            finally:_RETRY_INDEX.reset(token)
        except Exception as error:
            metadata = transient_read_metadata(error, now=clock())
            if metadata is None or attempt + 1 == MAX_READ_ATTEMPTS:
                raise
            delay = max(2 ** (attempt + 1) + jitter(0, 1), metadata['retry_after_seconds'])
            if delay > MAX_INLINE_WAIT:
                # Leave longer server instructions to durable next-run state.
                raise
            timed('retry_wait')(sleep)(delay)
