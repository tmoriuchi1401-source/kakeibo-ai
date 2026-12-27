"""Owner Execution API transport. Single attempt; no GitHub credential relay.

Uses the existing authorized-user credential format and receiver ScriptLock.
Provisioning, consent and API executable deployment are separate operations.
"""
import json
import re
from time import monotonic

from .drive_run_state import StateError

SCOPES = (
    'https://www.googleapis.com/auth/spreadsheets',
    'https://www.googleapis.com/auth/script.scriptapp',
    'https://www.googleapis.com/auth/script.external_request',
    'https://www.googleapis.com/auth/userinfo.email',
    'https://www.googleapis.com/auth/drive.readonly',
)

# scripts.run can execute for six minutes. Allow its terminal response and a
# small delivery margin, without retrying an uncertain command. This is the
# official API example's 380-second read bound, not a new posting permission.
RPC_TIMEOUT = (10, 380)


class OwnerReviewPort:
    def __init__(self, session, script_id, deployment_id):
        if (not re.fullmatch(r'[A-Za-z0-9_-]{10,150}', script_id)
                or not re.fullmatch(r'[A-Za-z0-9_-]{10,150}', deployment_id)
                or script_id == deployment_id):
            raise StateError('receipt_review_script_binding_invalid')
        self.session, self.script_id = session, script_id
        self.deployment_id = deployment_id

    def rpc(self, action, **data):
        if action not in {'lookup', 'lookup_case', 'pending', 'read', 'intake', 'claim', 'writing', 'finish', 'rearm', 'status','observe_candidate','claim_candidate'}:
            raise StateError('receipt_review_command_forbidden')
        return self._execute('receiptHostedBackend',[dict(action=action,**data)])

    def _execute(self, function, parameters):
        from .receipt_execution_diagnostics import RPC_CAPACITY_ACTIONS, RPC_FUNCTIONS, mark, rpc_429_detail
        if function not in RPC_FUNCTIONS:
            raise StateError('receipt_review_command_forbidden')
        action=parameters[0].get('action') if function in {'receiptHostedBackend','receiptHostedPostValidated'} else None
        mark('registration' if action in {'claim','writing','finish','begin'} else 'owner')
        operation = function
        if function == 'receiptHostedColumnCutover':
            subcommand = parameters[0].get('action')
            if type(subcommand) is str and subcommand in RPC_CAPACITY_ACTIONS:
                operation = subcommand
        from requests.exceptions import RequestException, Timeout
        started = monotonic()
        status = None
        try:
            try:
                response = self.session.post(
                    'https://script.googleapis.com/v1/scripts/' + self.deployment_id + ':run',
                    json={'function': function, 'parameters': parameters},
                    timeout=RPC_TIMEOUT, allow_redirects=False)
            except RequestException as error:
                error.receipt_rpc_error = 'transport_timeout' if isinstance(error, Timeout) else 'transport_error'
                raise  # Delivery is unknown; never refresh/replay a state command.
            status = response.status_code
            if status != 200:
                self._unknown('http_rejected')
            try:
                body = response.json()
            except ValueError:
                self._unknown('invalid_response')
            return self._result(body)
        except (StateError, RequestException) as error:
            error.receipt_rpc_operation = operation
            error.receipt_rpc_http_status = status
            error.receipt_rpc_elapsed_ms = round((monotonic() - started) * 1000)
            if status == 429:
                detail = rpc_429_detail(response)
                error.receipt_rpc_quota_reason = detail.get('rpc_quota_reason')
                error.receipt_rpc_retry_after_seconds = detail.get('rpc_retry_after_seconds')
            raise

    def _result(self, body):
        if type(body) is not dict:self._unknown('invalid_response')
        if 'error' in body:
            error=body['error'];code=error.get('code') if type(error) is dict else None
            details=error.get('details',[]) if type(error) is dict else []
            busy=type(details) is list and any(type(x) is dict and type(x.get('errorMessage')) is str
                and x['errorMessage'].startswith('Error: receipt_sheets_busy') for x in details)
            from .receipt_execution_diagnostics import remote_sheet_batch,remote_sheet_read
            self._unknown('remote_timeout' if code==10 else 'remote_cancelled' if code==1 else 'remote_busy' if busy else 'remote_exception',
                batch=remote_sheet_batch(details),read=remote_sheet_read(details))
        payload=body.get('response')
        if (body.get('done') is not True or type(payload) is not dict
                or payload.get('@type') !=
                'type.googleapis.com/google.apps.script.v1.ExecutionResponse'
                or 'result' not in payload):
            self._unknown('invalid_response')
        return payload['result']

    @staticmethod
    def _unknown(code, *, batch=None,read=None):
        error=StateError('receipt_review_rpc_unknown');error.receipt_rpc_error=code
        if batch:error.receipt_sheets_batch=batch
        if read:error.receipt_sheets_read=read
        raise error from None

    def begin_bootstrap(self, rid, plan_digest):
        return self._execute('receiptHostedBootstrap',[dict(action='begin',request_id=rid,plan_digest=plan_digest)])

    def install_source_bindings(self,operation_id,file_id,payload_sha256):
        return self._execute('receiptHostedInstallSourceBindings',[dict(action='install',operation_id=operation_id,
            file_id=file_id,payload_sha256=payload_sha256)])

    def registration_status(self,rid):
        if not isinstance(rid,str) or not re.fullmatch('[a-f0-9-]{36}',rid):
            raise StateError('receipt_review_command_forbidden')
        return self._execute('receiptReviewRegistrationStatus',[rid,False])

    def finish_bootstrap(self, rid, plan_digest, file_id, payload_sha256):
        return self._execute('receiptHostedBootstrap',[dict(action='finish',request_id=rid,plan_digest=plan_digest,
            file_id=file_id,payload_sha256=payload_sha256)])

    def lookup_source(self, sid, hashed): return self.rpc('lookup', source_id=sid, sha256=hashed)
    def lookup_case(self, cid, rid): return self.rpc('lookup_case', case_id=cid, request_id=rid)
    def pending(self): return self.rpc('pending')
    def status(self): return self.rpc('status')
    def read(self, rid): return self.rpc('read', request_id=rid)
    def observe_candidate(self,rid):return self.rpc('observe_candidate',request_id=rid)
    def claim_candidate(self,rid,file_id,payload_sha256):return self.rpc('claim_candidate',request_id=rid,file_id=file_id,payload_sha256=payload_sha256)
    def intake(self, entry, row): return self.rpc('intake', entry=entry, row=row)
    def claim(self, rid, before): return self.rpc('claim', request_id=rid, before=before)
    def writing(self, rid, before, result): return self.rpc('writing', request_id=rid, before=before, result=result)
    def finish(self, rid, before, result): return self.rpc('finish', request_id=rid, before=before, result=result)
    def rearm(self, rid, before, entry): return self.rpc('rearm', request_id=rid, before=before, entry=entry)

    def reconcile_validation(self, action, record, file_id, payload_sha256):
        return self._execute('receiptHostedReconcileValidation',[dict(action=action,record=record,file_id=file_id,payload_sha256=payload_sha256)])

    def post_validated(self, action, rid, file_id, payload_sha256):
        return self._execute('receiptHostedPostValidated', [dict(action=action, request_id=rid,
            file_id=file_id, payload_sha256=payload_sha256)])

    def cutover_columns(self,action,record_digest,file_id,payload_sha256,*,formula_repair=None):
        command=dict(action=action,record_digest=record_digest,file_id=file_id,payload_sha256=payload_sha256)
        if formula_repair is not None:
            command['formula_repair']=formula_repair
        return self._execute('receiptHostedColumnCutover',[command])

    def capacity_financial_status(self):
        return self._execute('receiptReviewCapacityFinancialStatus',[])

    def normal_scope(self,action,record_digest,file_id,payload_sha256):
        return self._execute('receiptHostedNormalScope',[dict(action=action,record_digest=record_digest,
            file_id=file_id,payload_sha256=payload_sha256)])

    def normal_scope_status(self):
        return self._execute('receiptHostedNormalScopeStatus',[])


def _open_port(env, manifest, spreadsheet_id, folder_id):
    """No token minting, interactive consent, SA fallback or broad scope upgrade."""
    from google.oauth2.credentials import Credentials
    from google.auth.transport.requests import AuthorizedSession
    config = json.loads(env.get('RECEIPT_HOSTED_REVIEW_BINDING', 'null'))
    if (type(config) is not dict or set(config) != {'script_id', 'deployment_id', 'owner_email', 'spreadsheet_id', 'folder_id'}
            or config['owner_email'] != manifest['owner_email']
            or not re.fullmatch(r'[A-Za-z0-9_-]{10,150}', config['spreadsheet_id'])
            or config['folder_id'] != folder_id or manifest['spreadsheet_id'] != spreadsheet_id):
        raise StateError('receipt_review_binding_required')
    info = json.loads(env.get('GOOGLE_RECEIPT_OWNER_TOKEN_JSON', 'null'))
    if (type(info) is not dict or info.get('type', 'authorized_user') != 'authorized_user'
            or info.get('token_uri') != 'https://oauth2.googleapis.com/token'
            or any(type(info.get(k)) is not str or not info[k] for k in ('refresh_token','client_id','client_secret'))
            or not set(SCOPES) <= set(info.get('scopes', []))):
        raise StateError('receipt_review_existing_owner_scopes_required')
    credentials = Credentials.from_authorized_user_info(info, scopes=list(SCOPES))
    # AuthorizedSession normally retries an RPC after refreshing a rejected
    # token. Refresh before the request instead; never replay a Sheets command.
    session = AuthorizedSession(credentials, max_refresh_attempts=0)
    return OwnerReviewPort(session, config['script_id'], config['deployment_id']),config


def open_registration_observer(env,manifest,spreadsheet_id,folder_id,*,read_pacer=None):
    """Existing owner status RPC while registration/backend remain OFF."""
    port,config=_open_port(env,manifest,spreadsheet_id,folder_id)
    class Observer:
        def registration_status(self,rid):return port.registration_status(rid)
        def _get(self,suffix,params):
            if read_pacer is not None:read_pacer()
            response=port.session.get('https://sheets.googleapis.com/v4/spreadsheets/'+config['spreadsheet_id']+suffix,
                params=params,timeout=30,allow_redirects=False)
            if response.status_code!=200:raise StateError('receipt_reconciliation_ui_read_failed')
            return response.json()
        def book_metadata(self):return self._get('',{'fields':'spreadsheetId,properties,sheets(properties)'})
        def review_grid(self):return self._get('',{'ranges':"'確認'!A1:DH2000",
            'fields':'spreadsheetId,sheets(properties,protectedRanges,data(startRow,startColumn,columnMetadata,rowMetadata,rowData(values(userEnteredValue,userEnteredFormat,dataValidation,note))))'})
        def catalog(self):return self._get('/values:batchGet',{'ranges':["'_receipt_cases'!A1:G1000","'_receipt_requests'!A1:J1000","'_receipt_policy_reviews'!A1:G1000"],
            'valueRenderOption':'FORMULA','dateTimeRenderOption':'SERIAL_NUMBER'})
    return Observer()


def open_review(env, manifest, spreadsheet_id, folder_id):
    port,config=_open_port(env,manifest,spreadsheet_id,folder_id)
    status = port.rpc('status')
    if (type(status) is not dict or status.get('enabled') is not True or status.get('stopped') is not False
            or status.get('binding') != {k:v for k,v in config.items() if k != 'deployment_id'}
            or status.get('financial_write_count') != 0):
        raise StateError('receipt_review_receiver_not_ready')
    # Non-secret binding already independently checked against the receiver.
    # Preserve it for native registration evidence; it is not a new grant.
    port.binding=dict(config)
    return port
