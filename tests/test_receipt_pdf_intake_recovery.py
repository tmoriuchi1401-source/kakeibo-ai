"""Invented packet, real durable v3 store/parent, no live IO or authority."""
from copy import deepcopy
from hashlib import sha256
import base64,json
from types import SimpleNamespace
from unittest.mock import Mock
import pytest

from app import receipt_pdf_intake_recovery as r,receipt_source_identity as identity
from app.receipt_hosted import ReceiptOwner
from app.receipt_review_purposes import make_case
from app.page_receipt_model import digest
from app.drive_run_state import StateError
from test_receipt_existing_parent_recovery import fixture as parent_fixture
from test_receipt_normal_source_owners import prepare


def fixture(monkeypatch):
    k,ai,db=parent_fixture(monkeypatch);native=k['native']
    root,source,baseline=prepare(SimpleNamespace(owner=SimpleNamespace(store=native)))
    root=deepcopy(root);source=deepcopy(source);source['classification']='normal'
    baseline=deepcopy(baseline);baseline['source']=source
    baseline['digest']=digest({k:v for k,v in baseline.items()if k!='digest'})
    root=identity.add_baseline(root,baseline);root[identity.OWNER_POLICY]=identity.proposed_owner_policy(root)
    root['receipt_hosted_v1']['financial_write_enabled']=True
    entry=make_case('pdf_structure',source['source_id'],dict(synthetic='frozen native snapshot'),source=source)
    original=deepcopy(root);rid=entry['request_id']
    root['receipt_hosted_v1']['requests'][rid]=dict(schema='receipt-native-review-request-v1',state='started',phase='intake',
        kind=entry['kind'],purpose=entry['purpose'],case_id=entry['case_id'],native_ref=entry['native_ref'],
        entry_digest=digest(entry),snapshot_digest=entry['baseline_digest'])
    native.transport.binding=SimpleNamespace(file_id='synthetic-native-0123');native.save(root)
    old=k['record']
    record=dict(schema=r.SCHEMA,failed_run=old['failed_run'],failed_sha=old['failed_sha'],failed_event='workflow_dispatch',
        parent_sha256=old['parent_sha256'],parent_attempt=old['parent_attempt'],initial_parent_exact_b64=old['initial_parent_exact_b64'],
        native_sha256=sha256(native.payload).hexdigest(),native_file_id=native.transport.binding.file_id,
        native_logical_sha256=digest(root),before_native_logical_sha256=digest(original),manifest_digest=digest(root['manifest']),
        before_registry_sha256='4'*64,before_ui_sha256='b'*64,failure_evidence_sha256='c'*64,
        case_count=2,history_present=False,new_request_ids=[rid],entry=entry,baseline=baseline,
        grouping_before=dict(sheet=[],book=[],hidden=[]),**{key:str(i+1)*64 for i,key in enumerate(r.OBS)})
    record['before_registry_sha256']=record['registry_sha256'];record['evidence_reference']=digest(record)
    observe=Mock(return_value={key:record[key]for key in r.OBS})
    def deliver(value):
        assert value==entry and native.value['receipt_hosted_v1']['requests'][rid]['state']=='started'
        observe.return_value['ui_sha256']='f'*64
    k.update(record=record,observe=observe,verify=Mock(return_value=deepcopy(entry)),deliver=Mock(side_effect=deliver))
    return k,ai,db


def test_preview_then_one_original_uuid_delivery_and_exact_parent_release(monkeypatch):
    k,ai,db=fixture(monkeypatch);native=k['native'];transport=native.transport
    original=deepcopy(native.value);raw=k['parent'].read();nw=transport.writes;pw=k['parent'].writes
    with pytest.raises(StateError,match='unknown_no_retry'):ReceiptOwner(native,financial_apply=True)
    assert r.reconcile(**dict(k,apply=False))['intake_requests']==0
    assert not k['deliver'].called and native.value==original and k['parent'].read()==raw and transport.writes==nw
    result=r.reconcile(**k)
    assert result['intake_requests']==1 and result['native_archive_write_requests']==2 and result['parent_write_requests']==1
    assert result['financial_write_requests']==result['registry_write_requests']==0 and result['automatic_resume']is False
    assert k['deliver'].call_count==1 and transport.writes==nw+2 and k['parent'].writes==pw+1
    restored=deepcopy(native.value);archive=restored.pop(r.HISTORY)[k['record']['evidence_reference']]
    rid=k['record']['entry']['request_id'];restored['receipt_hosted_v1']['requests'][rid]['state']='started'
    assert restored==original and archive['delivery_phase']=='complete'and archive['financial_write_reached']is False
    expected=json.loads(raw);expected['generation']+=1;expected['sources']['receipts'].update(phase='ready',attempt='',error='')
    assert json.loads(k['parent'].read())==expected and db.calls==ai.analyze_receipt.call_count==0
    ReceiptOwner(native,financial_apply=True).read()
    with pytest.raises(StateError):r.reconcile(**k)
    assert k['deliver'].call_count==1


@pytest.mark.parametrize('fault',[*r.OBS,'native','old_input','parent','other_parent','started','financial_off','stopped','new_UUID','entry','before_root','before_registry','file','unproved_view','record'])
def test_every_unproved_change_stops_before_any_write_or_delivery(monkeypatch,fault):
    k,_,_=fixture(monkeypatch);native=k['native'];record=k['record'];rid=record['entry']['request_id']
    if fault in r.OBS:k['observe'].return_value[fault]='0'*64
    if fault=='native':native.payload+=b' '
    if fault=='old_input':native.value['retained_input']='synthetic changed input'
    if fault=='parent':k['parent'].payload+=b' '
    if fault=='other_parent':
        value=json.loads(k['parent'].payload);value['sources']['bank']['counts']={'written':1};k['parent'].payload=json.dumps(value).encode()
    if fault=='started':native.value['receipt_hosted_v1']['requests'][rid]['state']='draft'
    if fault=='financial_off':native.value['receipt_hosted_v1']['financial_write_enabled']=False
    if fault=='stopped':native.value['receipt_hosted_v1']['stopped']=True
    if fault=='new_UUID':record['entry']['request_id']='00000000-0000-4000-8000-000000000001'
    if fault=='entry':record['entry']['draft']['note']='synthetic changed draft'
    if fault=='before_root':record['before_native_logical_sha256']='0'*64
    if fault=='before_registry':record['before_registry_sha256']='0'*64
    if fault=='file':record['native_file_id']='synthetic-wrong-file'
    if fault=='unproved_view':k['verify'].return_value=None
    if fault=='record':record['case_count']+=1
    nw=native.transport.writes;pw=k['parent'].writes
    with pytest.raises((StateError,KeyError)):r.reconcile(**k)
    assert native.transport.writes==nw and k['parent'].writes==pw and not k['deliver'].called


def delivered_fixture(monkeypatch):
    k,ai,db=fixture(monkeypatch);transport=k['native'].transport;deliver=k['deliver'].side_effect
    def lost(value):deliver(value);raise TimeoutError('synthetic lost UI acknowledgement')
    k['deliver'].side_effect=lost
    with pytest.raises(TimeoutError):r.reconcile(**k)
    assert k['native'].value['receipt_hosted_v1']['requests'][k['record']['entry']['request_id']]['state']=='started'
    completion=dict(schema=r.DELIVERED,native_sha256=sha256(k['native'].payload).hexdigest(),ui_sha256='f'*64,
        effect_proof_sha256='d'*64,delivery_operator=deepcopy(k['operator']))
    completion['evidence_reference']=digest(dict(record_digest=digest(k['record']),**completion))
    k.update(completion=completion,operator=dict(run_id=789,sha='d'*40,attempt=1))
    k['native'].transport=transport;k['deliver'].reset_mock();k['deliver'].side_effect=AssertionError('never redeliver')
    return k,ai,db


def test_uncertain_delivery_is_not_replayed_and_proved_delivery_closes_read_only(monkeypatch):
    k,ai,db=delivered_fixture(monkeypatch);native=k['native'];transport=native.transport
    with pytest.raises(StateError):r.reconcile(**{key:value for key,value in k.items()if key!='completion'})
    nw=transport.writes;pw=k['parent'].writes
    assert r.reconcile(**dict(k,apply=False))['intake_requests']==0
    result=r.reconcile(**k)
    assert result['intake_requests']==0 and transport.writes==nw+1 and k['parent'].writes==pw+1 and not k['deliver'].called
    assert ai.analyze_receipt.call_count==db.calls==0
    with pytest.raises(StateError):r.reconcile(**k)


def test_new_record_or_evidence_hash_cannot_rearm_a_previously_attempted_UUID(monkeypatch):
    k,_,_=delivered_fixture(monkeypatch);native=k['native'];record=deepcopy(k['record'])
    record.update(native_sha256=sha256(native.payload).hexdigest(),native_logical_sha256=digest(native.value),
        history_present=True,failure_evidence_sha256='9'*64)
    before=deepcopy(native.value);before['receipt_hosted_v1']['requests'].pop(record['entry']['request_id'])
    record['before_native_logical_sha256']=digest(before)
    record['evidence_reference']=digest({key:value for key,value in record.items()if key!='evidence_reference'})
    nw=native.transport.writes;pw=k['parent'].writes
    with pytest.raises(StateError):r.reconcile(**dict({key:value for key,value in k.items()if key!='completion'},record=record))
    assert native.transport.writes==nw and k['parent'].writes==pw and not k['deliver'].called


@pytest.mark.parametrize('fault',['wire','ui','registry','source','receiver','parent','operator','record','view'])
def test_delivered_completion_denies_stale_or_unproved_context(monkeypatch,fault):
    k,_,_=delivered_fixture(monkeypatch);native=k['native']
    if fault=='wire':native.payload+=b' '
    if fault=='ui':k['observe'].return_value['ui_sha256']='0'*64
    if fault=='registry':k['observe'].return_value['registry_sha256']='0'*64
    if fault=='source':k['observe'].return_value['source_identity_sha256']='0'*64
    if fault=='receiver':k['observe'].return_value['receiver_sha256']='0'*64
    if fault=='parent':k['parent'].payload+=b' '
    if fault=='operator':k['completion']['delivery_operator']['run_id']+=1
    if fault=='record':k['record']['failure_evidence_sha256']='0'*64
    if fault=='view':k['verify'].return_value=None
    nw=native.transport.writes;pw=k['parent'].writes
    with pytest.raises(StateError):r.reconcile(**k)
    assert native.transport.writes==nw and k['parent'].writes==pw and not k['deliver'].called


def test_existing_router_selects_only_fixed_operator_schema(monkeypatch):
    from app import receipt_parent_recovery as router
    k,_,_=fixture(monkeypatch);env=dict(GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(dict(receipt_parent_reconciliation=k['record'])))
    called=Mock(return_value=dict(success=True));monkeypatch.setattr(r,'run_from_environment',called)
    assert router._run_from_environment(env,apply=False)==dict(success=True)
    called.assert_called_once_with(env,apply=False)


def test_new_operator_diagnostic_keeps_only_allowlisted_site_and_class():
    from app.receipt_execution_diagnostics import failure
    try:r.require(False)
    except StateError as error:diagnostic=failure(error,phase='native')
    assert diagnostic['exception_class']=='StateError'and diagnostic['phase']=='native'
    assert diagnostic['site'].startswith('receipt_pdf_intake_recovery.py:')
    assert set(diagnostic)=={'phase','exception_class','site'}


def test_existing_kind_and_inbox_answers_are_passive_and_preserved():
    from app.receipt_intake_application import KEY as KIND,SCHEMA as KIND_SCHEMA
    from app.receipt_inbox_confirmation import KEY as INBOX,SCHEMA as INBOX_SCHEMA
    info={KIND:dict(schema=KIND_SCHEMA,approval_reference='Synthetic existing owner answer'),
        INBOX:dict(schema=INBOX_SCHEMA,reference='Synthetic prior frozen inbox',folder_id='synthetic-inbox-0123',
            sources={'synthetic-source-0123':dict(version='1',sha256='a'*64,size=1,mime_type='application/pdf',page_hashes=['b'*64],intake=None)}),
        'review_shared_sources':dict(synthetic='existing pointer')}
    before=deepcopy(info);r.passive_configuration(info);assert info==before


@pytest.mark.parametrize('mode',['review_only_plan','review_pdf_posting','review_manual_posting','review_column_cutover','review_source_binding_installation'])
def test_competing_operator_configuration_is_never_a_permission(mode):
    with pytest.raises(StateError):r.passive_configuration({mode:{}})


@pytest.mark.parametrize('fault',['guard','observation'])
def test_late_denial_keeps_started_request_and_parent_without_UI_delivery(monkeypatch,fault):
    k,_,_=fixture(monkeypatch);native=k['native'];transport=native.transport;raw=k['parent'].read();nw=transport.writes
    if fault=='guard':k['guard'].side_effect=[None,None,StateError('synthetic late stop')]
    else:k['observe'].side_effect=[k['observe'].return_value,k['observe'].return_value,{}]
    with pytest.raises(StateError):r.reconcile(**k)
    assert transport.writes==nw+1 and k['parent'].read()==raw and not k['deliver'].called
    assert native.value['receipt_hosted_v1']['requests'][k['record']['entry']['request_id']]['state']=='started'
    with pytest.raises(StateError,match='unknown_no_retry'):ReceiptOwner(native,financial_apply=True)


@pytest.mark.parametrize('scope,mode',[('drive_receipts','apply'),('receipt_confirmation','wrong'),('all','preview')])
def test_scope_denial_precedes_credentials_owner_and_writer_construction(monkeypatch,scope,mode):
    k,_,_=fixture(monkeypatch)
    github=Mock(side_effect=AssertionError('No context may open'))
    monkeypatch.setattr('app.aupay_card_window_preview.GitHub',github)
    env=dict(MANUAL_SCOPE=scope,MANUAL_MODE=mode,GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(dict(receipt_parent_reconciliation=k['record'])))
    with pytest.raises(StateError):r.run_from_environment(env,apply=True)
    github.assert_not_called()


@pytest.mark.parametrize('apply',[False,True])
@pytest.mark.parametrize('mode',['absent','operator_delivered','ordinary_delivered'])
def test_environment_factory_uses_existing_context_common_guard_and_nonfinancial_port(monkeypatch,apply,mode):
    delivered=mode=='operator_delivered'
    k,ai,db=(delivered_fixture if delivered else fixture)(monkeypatch);native=k['native']
    if mode=='ordinary_delivered':
        k['record']['schema']=r.OBSERVED
        k['record']['evidence_reference']=digest({key:value for key,value in k['record'].items()if key!='evidence_reference'})
    info=dict(receipt_parent_reconciliation=k['record'])
    if delivered:info['receipt_parent_reconciliation_completion']=k['completion']
    env=dict(MANUAL_SCOPE='receipt_confirmation',MANUAL_MODE='apply'if apply else'preview',
        GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(info),GITHUB_RUN_ID='456',GITHUB_SHA='b'*40,
        KAKEIBO_STATE_FOLDER_ID=k['binding'].folder_id,KAKEIBO_RUN_LEDGER_FILE_ID=k['binding'].file_id)
    from app.receipt_normal_scope import completed
    folder=completed(native.value)['config']['after_binding']['folder_id']
    settings=SimpleNamespace(spreadsheet_id=native.spreadsheet_id,receipt_drive_folder_id=folder)
    binding=dict(script_id='synthetic-script',owner_email='owner@synthetic.invalid',spreadsheet_id=native.spreadsheet_id,folder_id=folder)
    status=dict(enabled=True,stopped=False,processing_count=0,financial_write_count=0,
        source_owner_policy='existing-native-owners-v1',native_intake_ack='entry-digest-v1',binding=binding)
    port=SimpleNamespace(status=lambda:deepcopy(status),normal_scope_status=lambda:dict(binding=deepcopy(binding)),binding=dict(binding,deployment_id='synthetic-deployment'))
    owner=SimpleNamespace(catalog=lambda:{});registry=SimpleNamespace(load=lambda:{})
    monkeypatch.setattr('app.aupay_card_window_preview.GitHub',lambda _:object())
    guard=Mock();monkeypatch.setattr(r,'execution_guard',guard)
    monkeypatch.setattr('app.receipt_confirmation_production.open_context',lambda *_:(settings,native,None,None))
    monkeypatch.setattr('app.receipt_hosted_review.open_registration_observer',lambda *_:owner)
    monkeypatch.setattr('app.receipt_hosted_review.open_review',lambda *_:port)
    monkeypatch.setattr('app.receipt_review_layout.supported_status',lambda _:True)
    monkeypatch.setattr('app.receipt_pdf_review.open_reviews',lambda *_:SimpleNamespace(store=registry))
    monkeypatch.setattr('app.receipt_review_column_cutover.read_grid',lambda actual:(None,None)if actual is owner else pytest.fail('wrong observer'))
    monkeypatch.setattr(r.proof,'verify',lambda original,current,book,grid,catalog,record,delivered:deepcopy(record['entry']))
    monkeypatch.setattr('app.google_clients.read_only_drive_service',lambda:object())
    monkeypatch.setattr('app.google_clients.read_only_sheets_service',lambda:object())
    monkeypatch.setattr('app.google_clients.drive_service',lambda:object())
    monkeypatch.setattr(r,'DriveStateTransport',lambda _,target:k['parent']if target.file_id==k['binding'].file_id else native.transport)
    monkeypatch.setattr(r.existing,'observe_fenced',lambda *_:k['observe']())
    monkeypatch.setattr(r.existing,'deliver_fenced',lambda actual_owner,actual_port,entry:k['deliver'](entry)if actual_owner is owner and actual_port is port else pytest.fail('wrong port'))
    result=r.run_from_environment(env,apply=apply)
    assert result['financial_write_requests']==0 and k['deliver'].call_count==int(apply and mode=='absent')
    assert guard.call_count>=1 and all(call.kwargs==dict(failed_event='workflow_dispatch')for call in guard.call_args_list)
    assert ai.analyze_receipt.call_count==db.calls==0
