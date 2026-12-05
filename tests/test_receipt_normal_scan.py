"""Actual ordinary scanner with an installed owner, synthetic IO only."""
from copy import deepcopy
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app import receipt_confirmation_production as runtime
from app.drive_run_state import StateError
from app.receipt_confirmation import ReceiptConfirmation
from app.receipt_hosted import KEY
from test_receipt_confirmation import medical,confirm


def scanner(monkeypatch,tmp_path,files=()):
    review,store,db,verify,source=medical()
    confirm(db)
    # Old UI has a live posting choice, but has never been captured/registered
    # through the unified tab. An ordinary hosted scan must not consume it.
    store.value[KEY]=dict(schema=KEY,enabled=True,financial_write_enabled=False,
        records={},requests={},stopped=False)
    before=deepcopy((store.value,db.rows))
    settings=SimpleNamespace(receipt_drive_folder_id='synthetic-inbox',processed_drive_folder_id='processed')
    api=Mock();api.files().list().execute.return_value=dict(files=list(files))
    monkeypatch.setattr(runtime,'open_context',lambda *a:(settings,store,db,verify))
    monkeypatch.setattr('app.google_clients.read_only_drive_service',lambda:api)
    downloads=Mock(side_effect=lambda sid,*a:sid.encode())
    monkeypatch.setattr('app.google_clients.download_drive_file',downloads)
    for name in ('capture_inputs','prepare_general','resolve_general_without_writes','apply_confirmations','render','refresh_needed','route_owner_intake','resolve_intake_kind','finish_intake_scan','ui_rows'):
        monkeypatch.setattr(ReceiptConfirmation,name,Mock(side_effect=AssertionError('old UI/writer: '+name)))
    monkeypatch.setattr(runtime,'configure_ui',Mock(side_effect=AssertionError('old UI configuration')))
    monkeypatch.setattr(runtime,'sync_review_visibility',Mock(side_effect=AssertionError('old UI visibility')))
    monkeypatch.setattr('app.receipt_confirmation_archive.archive_confirmations',Mock(side_effect=AssertionError('legacy source move')))
    path=tmp_path/'existing-parent-plan.json'
    env=dict(RECEIPT_SCAN_PLAN=str(path),RECEIPT_HOSTED_REVIEW_BINDING='existing-owner-binding')
    api.reset_mock()
    return store,db,api,downloads,path,env,before


def test_old_confirmed_medical_choice_is_not_a_second_writer_or_ui(monkeypatch,tmp_path):
    store,db,api,downloads,path,env,before=scanner(monkeypatch,tmp_path)
    result=runtime.execute(env,True)
    assert result['written']==result['archived']==result['review_rows']==0
    assert (store.value,db.rows)==before
    assert not downloads.called
    assert json.loads(path.read_text())==dict(sources=[],multipage_sources=[],hosted_receipts=True)


def test_ordinary_normal_scan_still_prepares_real_parent_child_plan(monkeypatch,tmp_path):
    file=dict(id='synthetic-new-normal',version='1',mimeType='image/png')
    store,db,api,downloads,path,env,before=scanner(monkeypatch,tmp_path,[file])
    monkeypatch.setattr(runtime,'evaluate_receipt_privacy',lambda *a,**kw:SimpleNamespace(classification='normal',gemini_allowed=True))
    result=runtime.execute(env,True)
    plan=json.loads(path.read_text())
    assert result['found']==1 and result['written']==0 and downloads.call_count==1
    assert plan['hosted_receipts'] and len(plan['sources'])==1 and plan['multipage_sources']==[]
    assert plan['sources'][0]['source_id']==file['id']
    assert db.rows==before[1] and store.value==before[0]


@pytest.mark.parametrize('classification,kind',[('medical','medical'),('unknown','intake')])
def test_new_sensitive_or_unknown_source_keeps_native_manual_question_only(monkeypatch,tmp_path,classification,kind):
    file=dict(id='synthetic-new-question',version='1',mimeType='image/png')
    store,db,api,downloads,path,env,before=scanner(monkeypatch,tmp_path,[file])
    gate=SimpleNamespace(classification=classification,gemini_allowed=False)
    monkeypatch.setattr(runtime,'evaluate_receipt_privacy',lambda *a,**kw:gate)
    result=runtime.execute(env,True)
    plan=json.loads(path.read_text())
    new=[v for k,v in store.value['confirmation_items'].items() if k not in before[0]['confirmation_items']]
    assert len(new)==1 and new[0]['kind']==kind and new[0]['status']=='waiting' and new[0]['inputs']==['']*8
    assert plan['sources']==[] and plan['multipage_sources']==[] and plan['hosted_receipts']
    assert len(plan['native_questions'])==1
    question=plan['native_questions'][0]
    from app.page_receipt_model import digest
    from app.receipt_confirmation import review_id
    assert question==dict(kind=kind,source=new[0]['source'],folder_id='synthetic-inbox',
        native_ref=dict(namespace='receipt_confirmation',key=review_id(kind,new[0]['source']),snapshot_digest=digest(new[0])))
    assert db.rows==before[1] and result['written']==0
    assert all(store.value['confirmation_items'][k]==v for k,v in before[0]['confirmation_items'].items())


@pytest.mark.parametrize('failure',['binding','plan','stop','unknown','financial'])
def test_missing_boundary_or_unknown_never_reaches_legacy_or_drive(monkeypatch,tmp_path,failure):
    store,db,api,downloads,path,env,before=scanner(monkeypatch,tmp_path)
    if failure=='binding':env.pop('RECEIPT_HOSTED_REVIEW_BINDING')
    elif failure=='plan':env.pop('RECEIPT_SCAN_PLAN')
    elif failure=='stop':store.value[KEY]['stopped']=True
    elif failure=='financial':store.value[KEY]['financial_write_enabled']=True
    else:
        store.value[KEY]['requests']['ecf72e94-ecb8-46a6-b4b6-aaeec7af69c9']=dict(state='started',source_id='missing',snapshot_digest='0'*64)
    with pytest.raises(StateError):runtime.execute(env,True)
    api.files.assert_not_called()
    downloads.assert_not_called()
    assert not path.exists() and db.rows==before[1]
