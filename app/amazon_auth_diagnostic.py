"""Owner-only Cloud diagnosis of the existing Gmail grant; no mail or state port."""
from __future__ import annotations
import hashlib,io,json,logging,os,re,subprocess
from contextlib import redirect_stdout,redirect_stderr
from pathlib import Path
from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from .amazon_gmail_preview import credentials_from_token,GmailPreviewAuthError
from .aupay_card_window_preview import GitHub
from .drive_run_state import StateError

REPO='tmoriuchi1401-source/kakeibo-ai'
WORKFLOW='.github/workflows/amazon-pending-recovery.yml'
CONFIRM='GMAIL_AUTH_READONLY'
STATUS={'gmail_token_status: invalid_json':'invalid_json','gmail_scope_status: insufficient_or_unexpected':'scope_unexpected',
    'gmail_token_status: invalid':'invalid','gmail_scope_status: insufficient':'scope_insufficient',
    'gmail_token_status: expired':'expired','gmail_token_status: refresh_failed':'refresh_failed',
    'gmail_token_status: invalid_or_revoked':'invalid_or_revoked'}
OAUTH_ERRORS=frozenset({'invalid_grant','invalid_client','unauthorized_client','temporarily_unavailable','invalid_scope','access_denied'})

def boundary(env,head,github):
    from .production_flow import verify_execution_boundary
    verify_execution_boundary(env,head)
    if (env.get('RUNNER_ENVIRONMENT')!='github-hosted' or env.get('RUNNER_OS')!='Linux'
            or env.get('GITHUB_RUN_ATTEMPT')!='1' or env.get('GITHUB_EVENT_NAME')!='workflow_dispatch'
            or env.get('GITHUB_ACTOR')!=REPO.split('/')[0] or env.get('GITHUB_TRIGGERING_ACTOR')!=REPO.split('/')[0]
            or env.get('GITHUB_WORKFLOW_SHA')!=head or env.get('EXPECTED_SHA')!=head
            or env.get('GITHUB_WORKFLOW_REF')!=REPO+'/'+WORKFLOW+'@refs/heads/main'
            or env.get('MODE')!='auth' or env.get('CONFIRM')!=CONFIRM
            or env.get('KAKEIBO_LEGACY_DISABLED')!='true'
            or env.get('RUNNER_DEBUG','0')!='0' or env.get('ACTIONS_STEP_DEBUG') or env.get('ACTIONS_RUNNER_DEBUG')
            or any(env.get(k) for k in ('GOOGLE_SERVICE_ACCOUNT_JSON','GOOGLE_RECEIPT_OWNER_TOKEN_JSON',
                'GEMINI_API_KEY','RECOVERY_CAPSULE','RECORD_SHA256','BANK_PDF_RECURRING_AUTHORITY_JSON','AUPAY_CARD_RECURRING_AUTHORITY_JSON'))):
        raise StateError('gmail_auth_diagnostic_boundary_required')
    run_id=int(env['GITHUB_RUN_ID'])
    run=github.get('actions/runs/'+str(run_id))
    if (github.get('git/ref/heads/main')['object']['sha']!=head or run['head_sha']!=head
            or run['event']!='workflow_dispatch' or run['path']!=WORKFLOW or run['status']!='in_progress'
            or run['run_attempt']!=1 or run['head_branch']!='main'
            or not (run['actor']['login']==run['triggering_actor']['login']==REPO.split('/')[0])):
        raise StateError('gmail_auth_diagnostic_run_mismatch')

def diagnose(token_json,*,reader=credentials_from_token,request_factory=Request):
    result=dict(success=False,credential_status='not_checked',mail_reads=0,mail_writes=0,
        state_reads=0,state_writes=0,financial_write_calls=0,refresh_http_calls=0)
    try:
        try:info=json.loads(token_json)
        except (ValueError,TypeError):raise GmailPreviewAuthError('gmail_token_status: invalid_json') from None
        if type(info) is not dict:raise GmailPreviewAuthError('gmail_token_status: invalid')
        client=info.get('client_id')
        if type(client) is str and re.fullmatch(r'[0-9]+-[a-z0-9]+\.apps\.googleusercontent\.com',client):
            result['oauth_client_id_digest']=hashlib.sha256(client.encode()).hexdigest()
        if info.get('token_uri','https://oauth2.googleapis.com/token') not in {
                'https://oauth2.googleapis.com/token','https://accounts.google.com/o/oauth2/token'}:
            raise GmailPreviewAuthError('gmail_token_status: invalid')
        def request(url,method='GET',**kwargs):
            if url not in {'https://oauth2.googleapis.com/token','https://accounts.google.com/o/oauth2/token'} or method!='POST' or result['refresh_http_calls']:
                raise StateError('gmail_auth_diagnostic_request_denied')
            result['refresh_http_calls']+=1
            return request_factory()(url=url,method=method,**kwargs)
        credentials=reader(token_json,request_factory=lambda:request)
        if result['refresh_http_calls']==0:
            try:credentials.refresh(request)
            except RefreshError as error:raise GmailPreviewAuthError('gmail_token_status: refresh_failed') from error
        if result['refresh_http_calls']!=1 or not credentials.valid:
            raise GmailPreviewAuthError('gmail_token_status: invalid_or_revoked')
        result.update(success=True,credential_status='valid')
    except Exception as error:
        result['credential_status']=STATUS.get(error.args[0],'undetermined') if type(error) is GmailPreviewAuthError and error.args and type(error.args[0]) is str else 'undetermined'
        if result['credential_status']=='refresh_failed' and error.__cause__ is not None:
            for arg in error.__cause__.args:
                if type(arg) is dict and type(arg.get('error')) is str and arg['error'] in OAUTH_ERRORS:
                    result['oauth_error']=arg['error'];break
    return result

def main():
    previous=logging.root.manager.disable;logging.disable(logging.CRITICAL)
    result=dict(success=False,credential_status='boundary_failed',mail_reads=0,mail_writes=0,state_reads=0,state_writes=0,financial_write_calls=0)
    try:
        with redirect_stdout(io.StringIO()),redirect_stderr(io.StringIO()):
            env=dict(os.environ)
            root=Path(__file__).resolve().parents[1]
            head=subprocess.check_output(['git','rev-parse','HEAD'],cwd=root,text=True).strip()
            boundary(env,head,GitHub(env))
            result=diagnose(env.get('GOOGLE_GMAIL_TOKEN_JSON',''))
    except Exception:pass
    finally:logging.disable(previous)
    print(json.dumps(result,sort_keys=True))
    if not result['success']:raise SystemExit(1)

if __name__=='__main__':main()
