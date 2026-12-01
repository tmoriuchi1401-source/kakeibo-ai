"""Distinct inbox/processed folders across the real legacy factory composition."""
from copy import deepcopy
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.drive_run_state import StateError
from app import receipt_hosted as hosted,receipt_purpose_owner as purposes
from app.receipt_reimport_production import digest
from test_receipt_purpose_owner import bootstrap_rig

OPEN_SERVICES=purposes.open_services


def historical(monkeypatch):
    rig=bootstrap_rig(monkeypatch)
    runtime,transport,_,port,_,_,_,entry,_,settings,env,_=rig
    settings.receipt_drive_folder_id='synthetic-inbox-folder'
    settings.processed_drive_folder_id='synthetic-processed-folder'
    value=deepcopy(runtime.owner.store.value)
    value['manifest']['folder_id']=settings.processed_drive_folder_id
    runtime.owner.store.expected_digest=digest(value['manifest'])
    runtime.owner.store.save(value)
    return rig


def test_distinct_processed_namespace_and_runtime_use_same_bound_folder(monkeypatch):
    from app import receipt_hosted_review,receipt_confirmation_production,production_flow
    runtime,transport,ai,port,db,_,_,entry,_,settings,env,_=historical(monkeypatch)
    opened=Mock(return_value=port)
    monkeypatch.setattr(receipt_hosted_review,'open_review',opened)
    assert hosted.ensure_review_namespace(settings,env)
    assert opened.call_args.args[3]==settings.processed_drive_folder_id
    verify=Mock(return_value=dict(version=entry['source']['version']))
    monkeypatch.setattr(receipt_confirmation_production,'open_context',lambda *a,**kw:(settings,runtime.owner.store,db,verify))
    monkeypatch.setattr(production_flow,'verify_execution_boundary',lambda *a:None)
    cloud=dict(env,RUNNER_ENVIRONMENT='github-hosted',RUNNER_OS='Linux')
    pipeline=SimpleNamespace(db=db,clock=lambda:'2026-01-01')
    result=hosted.open_pipeline(settings,pipeline,[],cloud)
    assert opened.call_args.args[3]==settings.processed_drive_folder_id
    result._fresh(entry['source'])
    verify.assert_called_once_with(entry['source'],settings.processed_drive_folder_id)
    assert settings.receipt_drive_folder_id=='synthetic-inbox-folder'
    assert result.native_apply is False and db.calls==ai.analyze_receipt.call_count==0


def test_legacy_native_validation_uses_bound_processed_scope(monkeypatch):
    # Use the real lazy factory, not a replacement NativePurposeServices mock.
    runtime,_,_,_,db,_,_,entry,_,settings,env,_=historical(monkeypatch)
    from app import google_clients,sheets,receipt_hosted_writer
    monkeypatch.setattr(google_clients,'read_only_sheets_service',lambda:object())
    monkeypatch.setattr(sheets,'SheetsDB',lambda *a,**kw:db)
    monkeypatch.setattr(receipt_hosted_writer,'ReadOnlyFinancialDB',lambda current:current)
    monkeypatch.setattr(receipt_hosted_writer,'LedgerReader',lambda current:current)
    verify=Mock(return_value=dict(version=entry['source']['version']))
    service=OPEN_SERVICES(settings,runtime.owner.store,verify,env)
    service.observe(entry)
    verify.assert_called_once_with(entry['source'],settings.processed_drive_folder_id)
    changed=deepcopy(entry['source']);changed['version']='999'
    with pytest.raises(StateError,match='historical_source_unbound'):
        service._get('legacy')['verify'](changed)
    assert verify.call_count==1 and db.calls==0


@pytest.mark.parametrize('change',['folder','financial_book','source_id','hash','version','installed_plan'])
def test_historical_scope_substitution_fails_before_any_source_or_state_write(monkeypatch,change):
    runtime,transport,_,_,_,_,_,entry,_,settings,env,_=historical(monkeypatch)
    source=deepcopy(entry['source'])
    if change=='folder':runtime.owner.store.value['manifest']['folder_id']='synthetic-unrelated-folder'
    if change=='financial_book':settings.spreadsheet_id='synthetic-other-ledger'
    if change=='source_id':source['source_id']='synthetic-unrelated-source'
    if change=='hash':source['sha256']='f'*64
    if change=='version':source['version']='999'
    if change=='installed_plan':
        plan=json.loads(env['GOOGLE_RECEIPT_OWNER_TOKEN_JSON'])['review_only_plan']
        plan['entries'][0]['draft']['note']='changed installed plan'
        plan['digest']=purposes.digest(plan['entries'])
        runtime.owner.store.value[hosted.KEY]=dict(review_only_plan=plan)
    writes=transport.writes
    with pytest.raises(StateError):purposes.review_source_folder(settings,runtime.owner.store,env,source)
    assert transport.writes==writes


def test_ordinary_intake_keeps_current_inbox_and_existing_port_guard(monkeypatch):
    from app.receipt_hosted_review import open_review
    runtime,_,_,_,_,_,_,_,_,settings,_,_=historical(monkeypatch)
    store=runtime.owner.store
    assert purposes.review_source_folder(settings,store,{})==settings.receipt_drive_folder_id
    config=dict(script_id='synthetic-script-id',deployment_id='synthetic-deployment-id',
        owner_email=store.value['manifest']['owner_email'],spreadsheet_id='synthetic-review-book',
        folder_id=settings.processed_drive_folder_id)
    # A processed review binding cannot authorize ordinary inbox intake.
    env=dict(RECEIPT_HOSTED_REVIEW_BINDING=json.dumps(config))
    with pytest.raises(StateError,match='binding_required'):
        open_review(env,store.value['manifest'],settings.spreadsheet_id,
            purposes.review_source_folder(settings,store,env))


def test_historical_scope_does_not_follow_changed_current_folder_settings(monkeypatch):
    runtime,_,_,_,_,_,_,entry,_,settings,env,_=historical(monkeypatch)
    original=runtime.owner.store.value['manifest']['folder_id']
    settings.receipt_drive_folder_id='synthetic-new-inbox'
    settings.processed_drive_folder_id='synthetic-new-processed'
    assert purposes.review_source_folder(settings,runtime.owner.store,env,entry['source'])==original


def test_historical_scope_passes_actual_owner_factory_without_relaxing_owner_or_folder(monkeypatch):
    import google.auth.transport.requests as transport
    from app.receipt_hosted_review import SCOPES,OwnerReviewPort
    runtime,_,_,_,_,_,_,_,_,settings,env,_=historical(monkeypatch)
    # bootstrap_rig mocks the public factory; exercise its original function.
    from test_receipt_hosted_connection import open_review as actual_open_review
    store=runtime.owner.store
    config=dict(script_id='synthetic-script-id',deployment_id='synthetic-deployment-id',
        owner_email=store.value['manifest']['owner_email'],spreadsheet_id='synthetic-review-book',
        folder_id=settings.processed_drive_folder_id)
    info=json.loads(env['GOOGLE_RECEIPT_OWNER_TOKEN_JSON'])
    info.update(token_uri='https://oauth2.googleapis.com/token',scopes=list(SCOPES),
        refresh_token='SYNTHETIC',client_id='SYNTHETIC',client_secret='SYNTHETIC')
    env.update(RECEIPT_HOSTED_REVIEW_BINDING=json.dumps(config),GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(info))
    status=dict(enabled=True,stopped=False,financial_write_count=0,
        binding={k:v for k,v in config.items() if k!='deployment_id'})
    session=Mock();session.post.return_value=SimpleNamespace(status_code=200,json=lambda:dict(done=True,
        response={'@type':'type.googleapis.com/google.apps.script.v1.ExecutionResponse','result':status}))
    factory=Mock(return_value=session);monkeypatch.setattr(transport,'AuthorizedSession',factory)
    folder=purposes.review_source_folder(settings,store,env)
    assert isinstance(actual_open_review(env,store.value['manifest'],settings.spreadsheet_id,folder),OwnerReviewPort)
    config['owner_email']='another@synthetic.invalid'
    env['RECEIPT_HOSTED_REVIEW_BINDING']=json.dumps(config)
    with pytest.raises(StateError,match='binding_required'):
        actual_open_review(env,store.value['manifest'],settings.spreadsheet_id,folder)
    assert factory.call_count==session.post.call_count==1
    config['owner_email']=store.value['manifest']['owner_email']
    config['folder_id']='synthetic-unrelated-folder'
    env['RECEIPT_HOSTED_REVIEW_BINDING']=json.dumps(config)
    with pytest.raises(StateError,match='binding_required'):
        actual_open_review(env,store.value['manifest'],settings.spreadsheet_id,folder)
    assert factory.call_count==1
