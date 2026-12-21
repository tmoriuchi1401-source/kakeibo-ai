"""Invented bank no-op history; original receipt approval never changes."""
from copy import deepcopy
from hashlib import sha256
from types import SimpleNamespace
import base64,json,sqlite3
from unittest.mock import Mock
import pytest

from app import receipt_parent_bank_progress as p,receipt_pdf_intake_recovery as r
from app.page_receipt_model import digest
from app.drive_run_state import StateBinding,envelope,StateError
from test_receipt_pdf_observed_intake_recovery import observed
from test_aupay_card_bank_premises import bank_step


def fixture(monkeypatch):
    k,ai,db=observed(monkeypatch);binding=k['binding'];fid='synthetic-bank-native-0123'
    con=sqlite3.connect(':memory:')
    con.executescript('CREATE TABLE recurring_checkpoint (singleton INTEGER PRIMARY KEY, successful_window_end TEXT, run_id TEXT);'
        'CREATE TABLE recurring_runs (run_id TEXT PRIMARY KEY, recorded_at TEXT, status TEXT, window_start TEXT, window_end TEXT, summary_json TEXT);')
    data=con.serialize();con.close()
    bb=StateBinding('bank_pdf_drive',binding.spreadsheet_id,binding.folder_id,fid)
    raw=envelope(bb,{'bank-recurring.sqlite3':dict(data=base64.b64encode(data).decode(),sha256=sha256(data).hexdigest())},generation=17)
    step,_=bank_step(k['parent'].read(),raw,1)
    k['record']['failed_sha']=step['run']['head_sha']
    k['record']['evidence_reference']=digest({key:value for key,value in k['record'].items()if key!='evidence_reference'})
    meta={label:dict(id=binding.file_id if label=='parent'else fid,version='5')for label in ('parent','bank')}
    descriptor={label:[deepcopy(n['ref'])for n in step[label]]for label in ('parent','bank')}
    descriptor.update(bank_file_id=fid,run_id=step['run']['id'],job_id=step['job']['id'],
        parent_metadata_sha256=digest(meta['parent']),bank_metadata_sha256=digest(meta['bank']))
    context=dict(schema=p.SCHEMA,record_sha256=digest(k['record']),descriptor=descriptor)
    context['evidence_reference']=digest(context)
    log=json.loads(step['log'].splitlines()[1]);log['sources']['bank'].update(dict.fromkeys(p.LOG_ZEROS,0),duration_seconds=5.25)
    text=step['log'].splitlines()[0]+'\n'+json.dumps(log)
    proof=dict(nodes={label:deepcopy(step[label])for label in ('parent','bank')},metadata=meta,
        run=deepcopy(step['run']),job=deepcopy(step['job']),log=p.log_observation(text,step['run']['id'],step['job']['id']),
        code_sha256={key:sha256(value.encode()).hexdigest()for key,value in step['code'].items()})
    observation=dict(context=context,proof=proof)
    k['parent'].payload=base64.b64decode(step['parent'][-1]['raw_b64'])
    return k,observation,text,step,ai,db


def test_fixed_approved_business_with_literal_bank_noop_releases_only_receipts(monkeypatch):
    k,obs,_,_,ai,db=fixture(monkeypatch);parent=k['parent'];native=k['native'];transport=native.transport
    original=deepcopy(native.value);raw=parent.read();nw=transport.writes;pw=parent.writes;business=digest(k['record'])
    with pytest.raises(StateError):r.reconcile(**k)  # Old exact-parent path is still strict.
    assert r.reconcile(**dict(k,apply=False,parent_progress=obs))['native_archive_write_requests']==0
    assert parent.writes==pw and transport.writes==nw
    result=r.reconcile(**k,parent_progress=obs)
    assert result['native_archive_write_requests']==2 and result['parent_write_requests']==1
    assert result['intake_requests']==result['financial_write_requests']==result['registry_write_requests']==0
    after=json.loads(parent.read());expected=json.loads(raw);expected['generation']+=1
    expected['sources']['receipts'].update(phase='ready',attempt='',error='')
    assert after==expected and after['sources']['bank']==json.loads(raw)['sources']['bank']
    archive=native.value[r.HISTORY][k['record']['evidence_reference']]
    assert archive['parent_observation']==obs['context']and archive['parent_observation_proof_sha256']==digest(obs['proof'])
    restored=deepcopy(native.value);restored.pop(r.HISTORY);restored['receipt_hosted_v1']['requests'][k['record']['entry']['request_id']]['state']='started'
    assert restored==original and digest(k['record'])==business and transport.writes==nw+2 and parent.writes==pw+1
    assert db.calls==ai.analyze_receipt.call_count==0
    with pytest.raises(StateError):r.reconcile(**k,parent_progress=obs)
    assert transport.writes==nw+2 and parent.writes==pw+1


def test_unknown_metadata_attempt_stops_and_only_explicit_completion_can_finish(monkeypatch):
    k,obs,_,_,_,_=fixture(monkeypatch);native=k['native'];transport=native.transport
    nw=transport.writes;pw=k['parent'].writes
    k['guard'].side_effect=[None,None,StateError('synthetic late observation denied')]
    with pytest.raises(StateError):r.reconcile(**k,parent_progress=obs)
    assert transport.writes==nw+1 and k['parent'].writes==pw
    k['guard'].side_effect=None
    native.transport=transport
    with pytest.raises(StateError):r.reconcile(**k,parent_progress=obs)
    assert transport.writes==nw+1 and k['parent'].writes==pw
    completion=dict(schema=r.DELIVERED,native_sha256=sha256(native.payload).hexdigest(),
        ui_sha256=k['record']['ui_sha256'],effect_proof_sha256='d'*64,delivery_operator=deepcopy(k['operator']))
    completion['evidence_reference']=digest(dict(record_digest=digest(k['record']),**completion))
    k.update(completion=completion,operator=dict(run_id=789,sha='d'*40,attempt=1))
    assert r.reconcile(**dict(k,apply=False),parent_progress=obs)['intake_requests']==0
    result=r.reconcile(**k,parent_progress=obs)
    assert result['intake_requests']==0 and transport.writes==nw+2 and k['parent'].writes==pw+1


def test_readonly_parent_observation_is_never_permission_for_absent_UI_delivery(monkeypatch):
    k,obs,_,_,_,_=fixture(monkeypatch)
    k['record']['schema']=r.SCHEMA
    k['record']['evidence_reference']=digest({key:value for key,value in k['record'].items()if key!='evidence_reference'})
    k['deliver']=Mock(side_effect=AssertionError('No delivery capability permitted'))
    nw=k['native'].transport.writes;pw=k['parent'].writes
    with pytest.raises(StateError):r.reconcile(**k,parent_progress=obs)
    assert k['native'].transport.writes==nw and k['parent'].writes==pw
    k['deliver'].assert_not_called()


def reseal(obs,label,index,value):
    raw=json.dumps(value,sort_keys=True,separators=(',',':')).encode()
    node=obs['proof']['nodes'][label][index]
    node['raw_b64']=base64.b64encode(raw).decode();node['ref']['sha256']=sha256(raw).hexdigest()
    obs['context']['descriptor'][label][index]=deepcopy(node['ref'])
    obs['context']['evidence_reference']=digest({k:v for k,v in obs['context'].items()if k!='evidence_reference'})
    return raw


@pytest.mark.parametrize('fault',['business','context_digest','before_parent','other_source','receipt_token','generation',
    'bank_pending','bank_ready','bank_binding','native_file','native_generation','native_pending',
    'run_event','run_head','run_failure','run_attempt','job_failure','wrong_job','log_nonzero','log_time','log_duration',
    'log_short_duration','code_contract','timestamp','proof_extra','metadata','bank_id','UUID'])
def test_unproved_progress_has_zero_writes_and_never_rearms(monkeypatch,fault):
    k,obs,_,_,_,_=fixture(monkeypatch);parent=k['parent'];native=k['native'];raw=parent.read()
    if fault=='business':obs['context']['record_sha256']='0'*64
    if fault=='context_digest':obs['context']['evidence_reference']='0'*64
    if fault=='before_parent':obs['context']['descriptor']['parent'][0]['sha256']='0'*64
    if fault in {'other_source','receipt_token','generation','bank_ready'}:
        value=json.loads(raw)
        if fault=='other_source':value['sources']['amazon']['counts']={'written':1}
        if fault=='receipt_token':value['sources']['receipts']['attempt']='f'*32
        if fault=='generation':value['generation']+=1
        if fault=='bank_ready':value['sources']['bank'].update(phase='pending',attempt='e'*32)
        parent.payload=reseal(obs,'parent',2,value)
    if fault=='bank_pending':
        value=json.loads(base64.b64decode(obs['proof']['nodes']['parent'][1]['raw_b64']));value['sources']['bank']['error']='source_execution_failed';reseal(obs,'parent',1,value)
    if fault in {'bank_binding','native_file','native_generation','native_pending'}:
        index=1 if fault=='native_pending'else 2
        value=json.loads(base64.b64decode(obs['proof']['nodes']['bank'][index]['raw_b64']))
        if fault=='bank_binding':value['binding']='0'*64
        if fault=='native_generation':value['generation']+=1
        if fault=='native_file':value['files']['unexpected.sqlite3']=deepcopy(value['files']['bank-recurring.sqlite3'])
        if fault=='native_pending':value['phase']='ready';value['attempt']=''
        reseal(obs,'bank',index,value)
    if fault=='run_event':obs['proof']['run']['event']='workflow_dispatch'
    if fault=='run_head':obs['proof']['run']['head_sha']='f'*40
    if fault=='run_failure':obs['proof']['run']['conclusion']='failure'
    if fault=='run_attempt':obs['proof']['run']['run_attempt']=2
    if fault=='job_failure':obs['proof']['job']['conclusion']='failure'
    if fault=='wrong_job':obs['proof']['job']['id']+=1
    if fault=='log_nonzero':obs['proof']['log']['zero_fields']=[]
    if fault=='log_time':obs['proof']['log']['last_success']='2026-01-01T00:00:00+00:00'
    if fault=='log_duration':obs['proof']['log']['duration_seconds']=99999
    if fault=='log_short_duration':obs['proof']['log']['duration_seconds']=0
    if fault=='code_contract':obs['proof']['code_sha256']['app/production_flow.py']='0'*64
    if fault=='timestamp':obs['proof']['job']['started_at']=obs['proof']['run']['updated_at']
    if fault=='proof_extra':obs['proof']['permission']=True
    if fault=='metadata':obs['proof']['metadata']['bank']['version']='999'
    if fault=='bank_id':obs['context']['descriptor']['bank_file_id']='synthetic-other-bank-0001'
    if fault=='UUID':k['record']['entry']['request_id']='00000000-0000-4000-8000-000000000001'
    nw=native.transport.writes;pw=parent.writes
    with pytest.raises((StateError,KeyError)):r.reconcile(**k,parent_progress=obs)
    assert native.transport.writes==nw and parent.writes==pw and k['deliver']is None


@pytest.mark.parametrize('fault',['financial','history_loss','wrong_source','wrong_status','unsafe_noop','checkpoint','schema'])
def test_bank_sqlite_change_cannot_masquerade_as_noop(monkeypatch,fault):
    k,obs,_,_,_,_=fixture(monkeypatch)
    node=obs['proof']['nodes']['bank'][-1];value=json.loads(base64.b64decode(node['raw_b64']))
    con=sqlite3.connect(':memory:');con.deserialize(base64.b64decode(value['files']['bank-recurring.sqlite3']['data']))
    row=con.execute('SELECT run_id,summary_json FROM recurring_runs').fetchone();result=json.loads(row[1])
    if fault=='financial':result['write_requests']=1
    if fault=='wrong_source':result['source']='au_pay_card_gmail'
    if fault=='wrong_status':result['status']='complete'
    if fault=='unsafe_noop':result['safe_noop']=False
    if fault=='history_loss':con.execute('DELETE FROM recurring_runs')
    elif fault=='checkpoint':con.execute('INSERT INTO recurring_checkpoint VALUES (1,?,?)',('2099-01-01T00:00:00+00:00',row[0]))
    elif fault=='schema':con.execute('CREATE INDEX unreviewed ON recurring_runs(status)')
    else:con.execute('UPDATE recurring_runs SET summary_json=?',(json.dumps(result),))
    con.commit();data=con.serialize();con.close()
    value['files']['bank-recurring.sqlite3']=dict(data=base64.b64encode(data).decode(),sha256=sha256(data).hexdigest());reseal(obs,'bank',2,value)
    nw=k['native'].transport.writes;pw=k['parent'].writes
    with pytest.raises(StateError):r.reconcile(**k,parent_progress=obs)
    assert k['native'].transport.writes==nw and k['parent'].writes==pw


class Service:
    def __init__(self,obs):self.obs=obs;self.calls=[];self.fault=None
    def request(self,value):
        return SimpleNamespace(method='POST'if self.fault=='method'else'GET',execute=lambda **kw:deepcopy(value))
    def label(self,fid):return 'bank'if fid==self.obs['context']['descriptor']['bank_file_id']else'parent'
    def files(self):return self
    def revisions(self):return self
    def get(self,**kw):self.calls.append('get');return self.request(self.obs['proof']['metadata'][self.label(kw['fileId'])])
    def list(self,**kw):
        self.calls.append('list');refs=[{k:v for k,v in x.items()if k!='sha256'}for x in self.obs['context']['descriptor'][self.label(kw['fileId'])]]
        if self.fault=='extra_revision':refs.append(dict(id='extra',modifiedTime=refs[-1]['modifiedTime']))
        return self.request(dict(revisions=refs))
    def get_media(self,**kw):
        self.calls.append('get_media');nodes=self.obs['proof']['nodes'][self.label(kw['fileId'])]
        found=next((x for x in nodes if x['ref']['id']==kw.get('revisionId')),nodes[-1])
        value=base64.b64decode(found['raw_b64'])
        if self.fault=='media':value+=b' '
        return self.request(value)


def github(obs,step):
    def get(path):
        if path=='actions/runs/'+str(obs['context']['descriptor']['run_id']):return deepcopy(obs['proof']['run'])
        if path.endswith('/jobs?per_page=100'):return dict(total_count=1,jobs=[deepcopy(obs['proof']['job'])])
        if path.startswith('contents/'):
            name=path.removeprefix('contents/').split('?ref=')[0]
            return dict(content=base64.b64encode(step['code'][name].encode()).decode())
        raise AssertionError('unexpected GET')
    return SimpleNamespace(get=get)


def test_collector_checks_independent_GETs_and_keeps_only_safe_log_fields(monkeypatch):
    k,obs,text,step,_,_=fixture(monkeypatch);service=Service(obs)
    actual=p.collect(obs['context'],k['record'],service,github(obs,step),k['binding'],obs['context']['descriptor']['bank_file_id'],log_read=lambda _:text)
    assert actual==obs and service.calls and all(v in {'get','get_media','list'}for v in service.calls)
    assert 'text'not in actual['proof']and 'log_sha256'not in actual['proof']['log']


@pytest.mark.parametrize('fault',['method','extra_revision','media','wrong_file'])
def test_collector_cannot_accept_extra_revision_wrong_file_or_non_GET(monkeypatch,fault):
    k,obs,text,step,_,_=fixture(monkeypatch);service=Service(obs);service.fault=fault
    fid='synthetic-wrong-0001'if fault=='wrong_file'else obs['context']['descriptor']['bank_file_id']
    with pytest.raises(StateError):p.collect(obs['context'],k['record'],service,github(obs,step),k['binding'],fid,log_read=lambda _:text)
    if fault=='wrong_file':assert service.calls==[]


def environment(monkeypatch,apply):
    k,obs,_,_,ai,db=fixture(monkeypatch);native=k['native']
    from app.receipt_normal_scope import completed
    folder=completed(native.value)['config']['after_binding']['folder_id']
    settings=SimpleNamespace(spreadsheet_id=native.spreadsheet_id,receipt_drive_folder_id=folder)
    binding=dict(script_id='synthetic-script',owner_email='owner@synthetic.invalid',spreadsheet_id=native.spreadsheet_id,folder_id=folder)
    status=dict(enabled=True,stopped=False,processing_count=0,financial_write_count=0,
        source_owner_policy='existing-native-owners-v1',native_intake_ack='entry-digest-v1',binding=binding)
    port=SimpleNamespace(status=lambda:deepcopy(status),normal_scope_status=lambda:dict(binding=deepcopy(binding)),binding=dict(binding,deployment_id='synthetic-deployment'))
    owner=SimpleNamespace(catalog=lambda:{})
    monkeypatch.setattr('app.aupay_card_window_preview.GitHub',lambda _:object())
    monkeypatch.setattr(r,'execution_guard',Mock())
    monkeypatch.setattr('app.receipt_confirmation_production.open_context',lambda *_:(settings,native,None,None))
    monkeypatch.setattr('app.receipt_hosted_review.open_registration_observer',lambda *_:owner)
    monkeypatch.setattr('app.receipt_hosted_review.open_review',lambda *_:port)
    monkeypatch.setattr('app.receipt_review_layout.supported_status',lambda _:True)
    monkeypatch.setattr('app.receipt_pdf_review.open_reviews',lambda *_:SimpleNamespace(store=SimpleNamespace(load=lambda:{})))
    monkeypatch.setattr('app.receipt_review_column_cutover.read_grid',lambda *_:(None,None))
    monkeypatch.setattr(r.proof,'verify',lambda *args,**kw:deepcopy(k['record']['entry']))
    monkeypatch.setattr('app.google_clients.read_only_drive_service',lambda:object())
    monkeypatch.setattr('app.google_clients.read_only_sheets_service',lambda:object())
    writer=Mock(return_value=object());monkeypatch.setattr('app.google_clients.drive_service',writer)
    monkeypatch.setattr(r,'DriveStateTransport',lambda _,target:k['parent']if target.file_id==k['binding'].file_id else native.transport)
    monkeypatch.setattr(r.existing,'observe_fenced',lambda *_:k['observe']())
    forbidden=Mock(side_effect=AssertionError('No UI delivery'));monkeypatch.setattr(r.existing,'deliver_fenced',forbidden)
    collector=Mock(return_value=obs);monkeypatch.setattr(p,'collect',collector)
    env=dict(MANUAL_SCOPE='receipt_confirmation',MANUAL_MODE='apply'if apply else'preview',
        GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(dict(receipt_parent_reconciliation=k['record'],**{p.KEY:obs['context']})),
        GITHUB_RUN_ID='456',GITHUB_SHA='b'*40,KAKEIBO_STATE_FOLDER_ID=k['binding'].folder_id,
        KAKEIBO_RUN_LEDGER_FILE_ID=k['binding'].file_id,BANK_STATE_FILE_ID=obs['context']['descriptor']['bank_file_id'])
    return env,k,obs,ai,db,writer,forbidden,collector


@pytest.mark.parametrize('apply',[False,True])
def test_existing_environment_route_reads_context_before_any_writer(monkeypatch,apply):
    env,k,obs,ai,db,writer,forbidden,collector=environment(monkeypatch,apply)
    result=r.run_from_environment(env,apply=apply)
    assert result['intake_requests']==result['financial_write_requests']==result['registry_write_requests']==0
    assert result['parent_write_requests']==int(apply)and writer.call_count==int(apply)
    assert collector.call_count==1 and collector.call_args.args[0]==obs['context']
    forbidden.assert_not_called();assert ai.analyze_receipt.call_count==db.calls==0


def test_unproved_environment_context_denies_before_write_client_construction(monkeypatch):
    env,k,obs,ai,db,writer,forbidden,collector=environment(monkeypatch,True)
    collector.side_effect=StateError('synthetic read-only proof failure')
    nw=k['native'].transport.writes;pw=k['parent'].writes
    with pytest.raises(StateError):r.run_from_environment(env,apply=True)
    writer.assert_not_called();forbidden.assert_not_called()
    assert k['native'].transport.writes==nw and k['parent'].writes==pw
