"""Value-free source diagnostics. Observations never authorize a retry or write."""
import re
from .aupay_card_reconciliation_diagnostics import exception_summary

STAGES = frozenset({'entry', 'settings', 'state_open', 'clients', 'authority', 'window',
                    'gmail_collection', 'money_setup', 'money_processing',
                    'local_checkpoint', 'checkpoint_readback', 'child_process'})
CLASSES = frozenset({'HttpError', 'HTTPError', 'SSLError', 'SSLEOFError', 'TimeoutError',
                     'ConnectionError', 'RefreshError', 'RuntimeError', 'StateError',
                     'MoneyError', 'ValueError', 'TypeError', 'KeyError', 'OSError', 'OtherError',
                     'GmailPreviewAuthError','AttributeError','NameError','ImportError','ModuleNotFoundError',
                     'FileNotFoundError','DefaultCredentialsError','ZoneInfoNotFoundError'})
EFFECTS = frozenset({'not_started', 'attempted_unconfirmed', 'unknown'})
RETRY = frozenset({'read_retry_candidate', 'reconcile_before_retry', 'not_classified'})
GMAIL_STATUS={'gmail_token_status: invalid_json':'invalid_json','gmail_scope_status: insufficient_or_unexpected':'scope_unexpected',
    'gmail_token_status: invalid':'invalid','gmail_scope_status: insufficient':'scope_insufficient',
    'gmail_token_status: expired':'expired','gmail_token_status: refresh_failed':'refresh_failed',
    'gmail_token_status: invalid_or_revoked':'invalid_or_revoked'}
OAUTH_ERRORS=frozenset({'invalid_grant','invalid_client','unauthorized_client','temporarily_unavailable','invalid_scope','access_denied'})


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
    if 'gmail_credential_status' in value:
        item=value['gmail_credential_status']
        if value['exception_class']!='GmailPreviewAuthError' or type(item) is not str or item not in GMAIL_STATUS.values():return {}
        result['gmail_credential_status']=item
    if 'oauth_error' in value:
        item=value['oauth_error']
        if (result.get('gmail_credential_status')!='refresh_failed' or type(item) is not str or item not in OAUTH_ERRORS):return {}
        result['oauth_error']=item
    if 'oauth_client_id_digest' in value:
        item=value['oauth_client_id_digest']
        if value['exception_class']!='GmailPreviewAuthError' or type(item) is not str or not re.fullmatch('[a-f0-9]{64}',item):return {}
        result['oauth_client_id_digest']=item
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
        value=dict(stage=self.stage,exception_class=name,http_status=status,external_writes=self.external_writes,retry_hint=retry)
        if name=='GmailPreviewAuthError':
            from .amazon_gmail_preview import GmailPreviewAuthError
            fingerprint=getattr(error,'oauth_client_id_digest',None)
            if type(error) is GmailPreviewAuthError and type(fingerprint) is str and re.fullmatch('[a-f0-9]{64}',fingerprint):
                value['oauth_client_id_digest']=fingerprint
            if type(error) is GmailPreviewAuthError and error.args and type(error.args[0]) is str and error.args[0] in GMAIL_STATUS:
                value['gmail_credential_status']=GMAIL_STATUS[error.args[0]]
                # Provider descriptions, identities, tokens and response bodies
                # remain private. Only an exact known error enum crosses parent.
                cause=error.__cause__
                if value['gmail_credential_status']=='refresh_failed' and cause is not None:
                    for arg in cause.args:
                        if type(arg) is dict and type(arg.get('error')) is str and arg['error'] in OAUTH_ERRORS:
                            value['oauth_error']=arg['error'];break
        return safe_diagnostic(value)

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
