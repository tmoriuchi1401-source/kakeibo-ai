"""Recognize both supported GenAI error families without trusting error bodies."""
from functools import lru_cache
from importlib import import_module

from google.genai.errors import APIError


@lru_cache(maxsize=1)
def _api_error_types():
    types = [APIError]
    # Interactions has a separate hierarchy, including in google-genai 2.24.
    # Earlier Interactions releases used the other compatibility path.
    for module in ('google.genai._gaos.lib.compat_errors', 'google.genai._interactions'):
        try:
            candidate = getattr(import_module(module), 'APIError', None)
        except ModuleNotFoundError as error:
            if error.name != module and not module.startswith(error.name + '.'):
                raise
            continue
        if isinstance(candidate, type) and issubclass(candidate, Exception):
            types.append(candidate)
    return tuple(types)


def is_gemini_api_error(error):
    return isinstance(error, _api_error_types())


def gemini_api_status(error):
    """Only actual SDK exceptions may qualify for extraction deferral."""
    if not is_gemini_api_error(error):
        return None
    code = getattr(error, 'status_code', None)
    if code is None:
        code = getattr(error, 'code', None)
    return code if type(code) is int and 400 <= code < 600 else None


def transient_read_metadata(error, *, now=None):
    """Returned AI overload/quota only, never transport or financial errors.

    Persist fixed labels and a delay, never headers, URLs or server messages.
    A lost response still has unknown delivery and is deliberately not retried.
    """
    import time
    from email.utils import parsedate_to_datetime
    status = gemini_api_status(error)
    if status not in (429, 503):
        return None
    now = time.time() if now is None else now
    response = getattr(error, 'response', None)
    headers = getattr(response, 'headers', {}) or {}
    value = headers.get('retry-after')
    delay = 0
    if isinstance(value, str):
        try:
            delay = max(0, int(value))
        except ValueError:
            try:
                from math import ceil
                delay = max(0, ceil(parsedate_to_datetime(value).timestamp() - now))
            except (ValueError, TypeError, OverflowError):
                pass
    return dict(http_status=status, retry_after_seconds=delay,
                service_reason='quota_or_rate_limit' if status == 429 else 'service_unavailable')
