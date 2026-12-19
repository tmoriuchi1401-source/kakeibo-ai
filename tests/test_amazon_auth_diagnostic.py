from workflow_log_view import business_run
import json
from copy import deepcopy
from types import SimpleNamespace
from pathlib import Path
import pytest
from google.auth.exceptions import RefreshError
from app import amazon_auth_diagnostic as diagnostic
from app.amazon_gmail_preview import credentials_from_token,GMAIL_READONLY
from app.drive_run_state import StateError

def environment():
    return dict(GITHUB_ACTIONS='true',RUNNER_ENVIRONMENT='github-hosted',RUNNER_OS='Linux',
        GITHUB_RUN_ATTEMPT='1',GITHUB_EVENT_NAME='workflow_dispatch',GITHUB_RUN_ID='123',
        GITHUB_REPOSITORY=diagnostic.REPO,GITHUB_REF='refs/heads/main',GITHUB_SHA='a'*40,
        GITHUB_WORKFLOW_SHA='a'*40,EXPECTED_SHA='a'*40,KAKEIBO_VALIDATED_MAIN_SHA='a'*40,
        GITHUB_WORKFLOW_REF=diagnostic.REPO+'/'+diagnostic.WORKFLOW+'@refs/heads/main',
        GITHUB_ACTOR='tmoriuchi1401-source',GITHUB_TRIGGERING_ACTOR='tmoriuchi1401-source',
        KAKEIBO_PRODUCTION_ENABLED='true',KAKEIBO_LEGACY_DISABLED='true',MODE='auth',CONFIRM=diagnostic.CONFIRM)

class GitHub:
    def __init__(self):
        self.run=dict(head_sha='a'*40,event='workflow_dispatch',path=diagnostic.WORKFLOW,status='in_progress',
            run_attempt=1,head_branch='main',actor={'login':'tmoriuchi1401-source'},triggering_actor={'login':'tmoriuchi1401-source'})
    def get(self,path):
        if path=='git/ref/heads/main':return {'object':{'sha':'a'*40}}
        assert path=='actions/runs/123';return deepcopy(self.run)

@pytest.mark.parametrize('key,value',[('GITHUB_RUN_ATTEMPT','2'),('EXPECTED_SHA','b'*40),('MODE','release'),
    ('GITHUB_WORKFLOW_REF','other'),('GITHUB_ACTOR','other'),('RUNNER_DEBUG','1'),
    ('GOOGLE_SERVICE_ACCOUNT_JSON','must not enter diagnostic'),('GOOGLE_RECEIPT_OWNER_TOKEN_JSON','private'),
    ('RECOVERY_CAPSULE','private'),('RECORD_SHA256','a'*64),('GEMINI_API_KEY','private'),('CONFIRM','')])
def test_auth_diagnostic_boundary_denies_other_operations_and_credentials(key,value):
    env=environment();diagnostic.boundary(env,'a'*40,GitHub());env[key]=value
    with pytest.raises(StateError):diagnostic.boundary(env,'a'*40,GitHub())

@pytest.mark.parametrize('actor,trigger',[('other','other'),('other','tmoriuchi1401-source'),('tmoriuchi1401-source','other')])
def test_live_run_actor_check_is_not_an_inequality_chain(actor,trigger):
    github=GitHub();github.run['actor']['login']=actor;github.run['triggering_actor']['login']=trigger
    with pytest.raises(StateError):diagnostic.boundary(environment(),'a'*40,github)

def info(**changes):
    value=dict(scopes=[GMAIL_READONLY],client_id='123-synthetic.apps.googleusercontent.com',
               client_secret='synthetic-sensitive-secret',refresh_token='synthetic-refresh')
    value.update(changes)
    return json.dumps(value)

def reader_factory(*,expired=False,error=None):
    class Credentials:
        @classmethod
        def from_authorized_user_info(cls,info,scopes):return cls()
        def __init__(self):self.expired=expired;self.valid=not expired;self.refresh_token='synthetic'
        def has_scopes(self,scopes):return scopes==[GMAIL_READONLY]
        def refresh(self,request):
            request(url='https://oauth2.googleapis.com/token',method='POST',body='synthetic-sensitive-body')
            if error:raise error
            self.valid=True;self.expired=False
    return lambda raw,**kwargs:credentials_from_token(raw,credentials_type=Credentials,**kwargs)

@pytest.mark.parametrize('expired',[False,True])
def test_auth_check_refreshes_exactly_once_without_mail_or_state(expired):
    requests=[]
    result=diagnostic.diagnose(info(),reader=reader_factory(expired=expired),
        request_factory=lambda:lambda **kwargs:requests.append(kwargs))
    assert result['success'] and result['credential_status']=='valid' and len(requests)==1
    assert all(result[key]==0 for key in ('mail_reads','mail_writes','state_reads','state_writes','financial_write_calls'))
    assert result['refresh_http_calls']==1
    assert 'synthetic-sensitive' not in json.dumps(result)

def test_provider_error_status_is_allowlisted_and_description_never_propagates():
    error=RefreshError('synthetic-sensitive-provider-body',{'error':'invalid_grant','error_description':'synthetic-sensitive-secret'})
    result=diagnostic.diagnose(info(),reader=reader_factory(error=error),request_factory=lambda:lambda **kwargs:None)
    assert not result['success'] and result['credential_status']=='refresh_failed' and result['oauth_error']=='invalid_grant'
    assert 'synthetic-sensitive' not in json.dumps(result)

@pytest.mark.parametrize('raw',[info(token_uri='https://other.invalid/token'),info(scopes=[GMAIL_READONLY,'extra']),'{malformed'])
def test_unexpected_scope_or_destination_fails_before_refresh(raw):
    def deny():pytest.fail('request before validation')
    result=diagnostic.diagnose(raw,request_factory=deny)
    assert not result['success'] and result['refresh_http_calls']==0

def test_main_rejects_boundary_without_evaluating_the_gmail_secret(monkeypatch,capsys):
    monkeypatch.setattr(diagnostic.subprocess,'check_output',lambda *a,**k:'a'*40)
    monkeypatch.setattr(diagnostic,'diagnose',lambda *a,**k:pytest.fail('secret before boundary'))
    monkeypatch.setenv('MODE','release');monkeypatch.setenv('GH_TOKEN','synthetic')
    with pytest.raises(SystemExit):diagnostic.main()
    assert json.loads(capsys.readouterr().out)['credential_status']=='boundary_failed'

def test_auth_workflow_injects_only_gmail_and_never_runs_the_state_step():
    import yaml
    value=yaml.safe_load((Path(__file__).parents[1]/diagnostic.WORKFLOW).read_text())
    steps=value['jobs']['reconcile']['steps']
    auth=next(s for s in steps if business_run(s)=='python -B -m app.amazon_auth_diagnostic')
    state=next(s for s in steps if business_run(s)=='python -B -m app.amazon_pending_recovery')
    assert auth['if']=="${{ inputs.mode == 'auth' }}" and state['if']=="${{ inputs.mode != 'auth' }}"
    secrets=[(key,val) for key,val in auth['env'].items() if 'secrets.' in val]
    assert secrets==[('GOOGLE_GMAIL_TOKEN_JSON','${{ secrets.GOOGLE_GMAIL_TOKEN_JSON }}')]
    assert value['concurrency']['group']=='kakeibo-production'
