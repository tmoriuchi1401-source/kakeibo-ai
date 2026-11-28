"""Value-free source diagnostics. Observations never authorize a retry or write."""
from .aupay_card_reconciliation_diagnostics import exception_summary

STAGES = frozenset({'entry', 'settings', 'state_open', 'clients', 'authority', 'window',
                    'gmail_collection', 'money_setup', 'money_processing',
                    'local_checkpoint', 'checkpoint_readback', 'child_process'})
CLASSES = frozenset({'HttpError', 'HTTPError', 'SSLError', 'SSLEOFError', 'TimeoutError',
                     'ConnectionError', 'RefreshError', 'RuntimeError', 'StateError',
                     'MoneyError', 'ValueError', 'TypeError', 'KeyError', 'OSError', 'OtherError'})
EFFECTS = frozenset({'not_started', 'attempted_unconfirmed', 'unknown'})
RETRY = frozenset({'read_retry_candidate', 'reconcile_before_retry', 'not_classified'})


def safe_diagnostic(value):
    if not isinstance(value, dict): return {}
    result = {}
    for key, allowed in [('stage', STAGES), ('exception_class', CLASSES),
                         ('external_writes', EFFECTS), ('retry_hint', RETRY)]:
        item = value.get(key)
        if type(item) is not str or item not in allowed: return {}
        result[key] = item
    status = value.get('http_status')
    if status is not None and (type(status) is not int or not 100 <= status <= 599): return {}
    result['http_status'] = status
    return result


class SourceDiagnostics:
    def __init__(self):
        self.stage = 'entry'
        self.external_writes = 'not_started'

    def mark(self, stage):
        if stage not in STAGES: raise ValueError('invalid_diagnostic_stage')
        self.stage = stage

    def report(self, error):
        status = exception_summary(error)['http_status']
        name = type(error).__name__
        name = name if name in CLASSES else 'OtherError'
        # A transient read classification is informational; pending still blocks Apply.
        retry = ('reconcile_before_retry' if self.external_writes != 'not_started' else
                 'read_retry_candidate' if status in {408, 429, 500, 502, 503, 504}
                 or name in {'SSLError', 'SSLEOFError', 'TimeoutError', 'ConnectionError'} else 'not_classified')
        return safe_diagnostic(dict(stage=self.stage, exception_class=name, http_status=status,
                                    external_writes=self.external_writes, retry_hint=retry))

    def observe(self, target, methods):
        """Delegate unchanged calls, marking entry BEFORE any possible external write.

        A returned request is deliberately still unconfirmed here: a later failure
        must never be converted into permission to resend. No retry is added.
        """
        diagnostics = self
        class Observed:
            def __getattr__(self, name):
                value = getattr(target, name)
                if name not in methods: return value
                def call(*args, **kwargs):
                    diagnostics.external_writes = 'attempted_unconfirmed'
                    return value(*args, **kwargs)
                return call
        return Observed()
