"""Finite retries of explicitly gated AI reads; no writer or generic wrapper."""
import random
import time
from .gemini_errors import transient_read_metadata

MAX_READ_ATTEMPTS = 3
MAX_INLINE_WAIT = 30


def read(operation, *, sleep=time.sleep, jitter=random.uniform, clock=time.time):
    # operation rechecks the exact payload, privacy, current source and durable
    # reservation on EVERY wire attempt, including after waiting.
    for attempt in range(MAX_READ_ATTEMPTS):
        try:
            return operation()
        except Exception as error:
            metadata = transient_read_metadata(error, now=clock())
            if metadata is None or attempt + 1 == MAX_READ_ATTEMPTS:
                raise
            delay = max(2 ** (attempt + 1) + jitter(0, 1), metadata['retry_after_seconds'])
            if delay > MAX_INLINE_WAIT:
                # Leave longer server instructions to durable next-run state.
                raise
            sleep(delay)
