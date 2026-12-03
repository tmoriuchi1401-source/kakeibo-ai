import json
from datetime import timedelta
from types import SimpleNamespace

import pytest
from googleapiclient.errors import HttpError
from httplib2 import Response

from app.source_diagnostics import SourceDiagnostics, safe_diagnostic
from app import production_flow as flow
from app.production_run import execute_serial, SourceFailure


@pytest.mark.parametrize('status', [401, 403, 429, 500, 503])
def test_status_and_stage_cross_child_parent_without_private_content(monkeypatch, status):
    d = SourceDiagnostics(); d.mark('gmail_collection')
    error = HttpError(Response({'status': str(status)}), b'SECRET private email body', uri='https://private.invalid/account')
    proof = d.report(error)
    child = json.dumps(dict(failure=1, diagnostic=proof, failure_reason='SECRET'))
    monkeypatch.setattr(flow.subprocess, 'run', lambda *a, **kw: SimpleNamespace(returncode=1, stdout=child, stderr='SECRET'))
    report = execute_serial({'amazon': lambda: flow.invoke('amazon', apply=True, env={})},
                            selected_sources=frozenset({'amazon'}))
    outcome = report['sources']['amazon']
    assert outcome['diagnostic'] == proof
    assert proof['http_status'] == status and proof['stage'] == 'gmail_collection'
    assert proof['exception_class'] == 'HttpError' and proof['external_writes'] == 'not_started'
    assert proof['retry_hint'] == ('read_retry_candidate' if status in {429, 500, 503} else 'not_classified')
    assert not report['success'] and outcome['error'] == 'source_command_failed'
    assert 'SECRET' not in json.dumps(report) and 'private.invalid' not in json.dumps(report)


def test_wrapped_http_status_survives_without_exception_text():
    d = SourceDiagnostics()
    try:
        try: raise HttpError(Response({'status': '429'}), b'SECRET')
        except HttpError: raise RuntimeError('SECRET') from None
    except RuntimeError as error:
        proof = d.report(error)
    assert proof['http_status'] == 429 and proof['exception_class'] == 'RuntimeError'


def test_write_observer_delegates_once_and_lost_response_stays_unknown():
    d = SourceDiagnostics(); calls = []
    def write(*args, **kw):
        calls.append((args, kw)); raise TimeoutError('SECRET')
    proxy = d.observe(SimpleNamespace(write=write, sid='synthetic'), {'write'})
    assert proxy.sid == 'synthetic'
    with pytest.raises(TimeoutError) as caught: proxy.write('private', expected='value')
    assert len(calls) == 1
    proof = d.report(caught.value)
    assert proof['external_writes'] == 'attempted_unconfirmed' and proof['retry_hint'] == 'reconcile_before_retry'
    assert 'private' not in json.dumps(proof) and 'SECRET' not in json.dumps(proof)


@pytest.mark.parametrize('bad', [None, [], {'stage': ['private']}, {'stage': 'private'}])
def test_untrusted_diagnostic_rejected(bad):
    assert safe_diagnostic(bad) == {}


def test_unparseable_child_has_unknown_effects_and_no_retry(monkeypatch):
    calls = []
    def child(*a, **kw):
        calls.append(1); return SimpleNamespace(returncode=1, stdout='SECRET', stderr='SECRET')
    monkeypatch.setattr(flow.subprocess, 'run', child)
    with pytest.raises(SourceFailure) as caught: flow.invoke('amazon', apply=True, env={})
    proof = caught.value.amazon_diagnostics
    assert len(calls) == 1 and proof['external_writes'] == 'unknown'
    assert proof['retry_hint'] == 'reconcile_before_retry'


def test_cli_sanitizes_failure_and_retains_stage(monkeypatch, capsys):
    from app import cli
    monkeypatch.setattr('sys.argv', ['cli', 'amazon-gmail-recurring', '--catch-up', '--dry-run'])
    monkeypatch.setattr(cli, 'money_enabled', lambda: True, raising=False)
    monkeypatch.setenv('KAKEIBO_AMAZON_MONEY_MODE', 'confirmed-v1')
    class Settings:
        def validate(self, **kwargs): raise ValueError('SECRET email address and HTTP body')
    monkeypatch.setattr(cli, 'Settings', Settings)
    with pytest.raises(SystemExit): cli.main()
    output = capsys.readouterr().out
    value = json.loads(output)
    assert value['diagnostic']['stage'] == 'settings'
    assert value['diagnostic']['exception_class'] == 'ValueError'
    assert 'SECRET' not in output and 'HTTP body' not in output


def test_recurring_gmail_failure_reports_stage_without_state_or_money_effects(tmp_path, monkeypatch):
    from test_amazon_catchup import components, NOW
    from app import amazon_production as amazon
    parts = components(tmp_path, monkeypatch)
    state, authority, db, store, ledger, _ = parts
    before = state.path.read_bytes()
    def fetch(*a, **kw): raise TimeoutError('SECRET')
    monkeypatch.setattr(amazon, 'fetch_bounded_amazon_messages', fetch)
    diagnostic = SourceDiagnostics()
    with pytest.raises(TimeoutError) as caught:
        amazon.run_amazon_recurring(gmail_service=object(), db=db, state=state,
            authority_provider=authority, now=NOW+timedelta(hours=1), catch_up=True, diagnostics=diagnostic)
    assert diagnostic.report(caught.value)['stage'] == 'gmail_collection'
    assert diagnostic.external_writes == 'not_started' and state.path.read_bytes() == before
    assert not ledger.rows['取込データ'] and not ledger.rows['支出明細']


def test_factory_observes_projection_and_financial_writes_without_extra_calls(monkeypatch):
    from app import amazon_money_runtime as runtime
    diagnostic = SourceDiagnostics(); calls = []
    store = SimpleNamespace(write=lambda *a, **kw: calls.append(('document', a, kw)))
    db = SimpleNamespace(sid='synthetic', append_raw=lambda *a, **kw: calls.append(('financial', a, kw)))
    monkeypatch.setattr('app.projection_store.store_from_environment', lambda *a, **kw: store)
    monkeypatch.setattr(runtime, '_configured_writer', lambda db, store, env: (db, store))
    observed_db, observed_store = runtime.money_writer(db, {'KAKEIBO_AMAZON_MONEY_MODE': 'confirmed-v1'}, diagnostics=diagnostic)
    assert diagnostic.external_writes == 'not_started' and not calls
    observed_store.write('synthetic', {})
    observed_db.append_raw('synthetic', [])
    assert [v[0] for v in calls] == ['document', 'financial']
    assert diagnostic.external_writes == 'attempted_unconfirmed'


def test_parent_timeout_is_unknown_and_does_not_retry(monkeypatch):
    calls = []
    def child(*a, **kw):
        calls.append(1); raise flow.subprocess.TimeoutExpired('SECRET', 900, output='SECRET')
    monkeypatch.setattr(flow.subprocess, 'run', child)
    with pytest.raises(SourceFailure) as caught: flow.invoke('amazon', apply=True, env={})
    assert len(calls) == 1 and str(caught.value) == 'source_command_timed_out'
    assert caught.value.amazon_diagnostics['external_writes'] == 'unknown'


def test_actual_cli_gmail_wrapper_preserves_bounded_auth_cause_through_parent(monkeypatch,tmp_path,capsys):
    from app import cli
    from app.amazon_gmail_preview import GmailPreviewAuthError
    from google.auth.exceptions import RefreshError
    monkeypatch.setattr('sys.argv',['cli','amazon-gmail-recurring','--dry-run','--state-dir',str(tmp_path/'state'),
        '--authority-file',str(tmp_path/'authority.json')])
    monkeypatch.setenv('KAKEIBO_AMAZON_MONEY_MODE','confirmed-v1')
    settings=SimpleNamespace(spreadsheet_id='synthetic-book',gmail_token_json='SECRET synthetic token',validate=lambda **_:None)
    monkeypatch.setattr(cli,'Settings',lambda:settings)
    monkeypatch.setattr(cli,'SqliteRecurringRunState',lambda *_a,**_kw:object())
    monkeypatch.setattr(cli,'ProtectedAmazonAuthorityProvider',lambda *_a,**_kw:object())
    monkeypatch.setattr(cli,'read_only_sheets_service',lambda:object())
    monkeypatch.setattr(cli,'SheetsDB',lambda *_a,**_kw:object())
    def rejected(_):
        try:raise RefreshError('SECRET provider text',dict(error='invalid_grant',error_description='SECRET account and token'))
        except RefreshError as error:raise GmailPreviewAuthError('gmail_token_status: refresh_failed') from error
    monkeypatch.setattr(cli,'gmail_readonly_service',rejected)
    with pytest.raises(SystemExit):cli.main()
    output=capsys.readouterr().out;proof=json.loads(output)['diagnostic']
    assert proof['stage']=='clients' and proof['exception_class']=='GmailPreviewAuthError'
    assert proof['gmail_credential_status']=='refresh_failed' and proof['oauth_error']=='invalid_grant'
    assert proof['external_writes']=='not_started' and proof['retry_hint']=='not_classified' and 'SECRET' not in output
    calls=[]
    def child(*_a,**_kw):calls.append(1);return SimpleNamespace(returncode=1,stdout=output,stderr='SECRET stderr')
    monkeypatch.setattr(flow.subprocess,'run',child)
    report=execute_serial({'amazon':lambda:flow.invoke('amazon',apply=False,env={})},selected_sources=frozenset({'amazon'}))
    assert report['sources']['amazon']['diagnostic']==proof and calls==[1] and 'SECRET' not in json.dumps(report)


@pytest.mark.parametrize('change',[dict(gmail_credential_status='SECRET'),dict(oauth_error='SECRET'),dict(exception_class='RuntimeError')])
def test_untrusted_credential_diagnostics_cannot_echo_or_classify_private_text(change):
    base=dict(stage='clients',exception_class='GmailPreviewAuthError',http_status=None,external_writes='not_started',
        retry_hint='not_classified',gmail_credential_status='refresh_failed',oauth_error='invalid_grant')
    assert safe_diagnostic(dict(base,**change))=={}


def test_real_gmail_client_boundary_binds_public_client_only_without_token_fingerprint(monkeypatch):
    from app import amazon_gmail_preview as gmail
    from hashlib import sha256
    client='1234567890-abcdefghijklmnopqrst.apps.googleusercontent.com'
    secret=json.dumps(dict(client_id=client,refresh_token='SECRET token',client_secret='SECRET credential'))
    def rejected(_):raise gmail.GmailPreviewAuthError('gmail_token_status: invalid_or_revoked')
    monkeypatch.setattr(gmail,'credentials_from_token',rejected)
    monkeypatch.setattr(gmail,'build',lambda *_a,**_kw:pytest.fail('auth failure must not open Gmail'))
    with pytest.raises(gmail.GmailPreviewAuthError) as caught:gmail.gmail_readonly_service(secret)
    diagnostic=SourceDiagnostics();diagnostic.mark('clients');proof=diagnostic.report(caught.value)
    assert proof['oauth_client_id_digest']==sha256(client.encode()).hexdigest()
    assert sha256(secret.encode()).hexdigest() not in json.dumps(proof) and 'SECRET' not in json.dumps(proof)
    assert proof['gmail_credential_status']=='invalid_or_revoked' and safe_diagnostic(proof)==proof


def test_private_or_malformed_client_fingerprint_is_rejected():
    base=dict(stage='clients',exception_class='GmailPreviewAuthError',http_status=None,external_writes='not_started',
        retry_hint='not_classified',oauth_client_id_digest='SECRET provider response')
    assert safe_diagnostic(base)=={}
