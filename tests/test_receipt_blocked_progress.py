"""Old multipage holds cannot consume every later normal scan; synthetic IO."""
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock
import json
import pytest

from app import receipt_confirmation_production as scan,pdf_intake_production as pdf
from app.drive_run_state import StateError
from test_receipt_normal_runtime import opened


def prepared(monkeypatch,tmp_path,*,owned=False):
    runtime,transport,ai,port,db,parent,entry,request,history,source,raw=opened(monkeypatch,financial=True)
    settings=SimpleNamespace(spreadsheet_id=runtime.owner.store.spreadsheet_id,
        receipt_drive_folder_id=port.state['config']['folder_id'],processed_drive_folder_id='synthetic-processed-folder')
    multi=dict(id='synthetic-older-multipage',version='1',mimeType='application/pdf',sha256Checksum='a'*64)
    single=dict(id=source['source_id'],version=source['version'],mimeType=source['mime_type'],sha256Checksum=source['sha256'])
    reader=Mock();reader.files().list().execute.return_value=dict(files=[multi,single])
    monkeypatch.setattr('app.google_clients.read_only_drive_service',lambda:reader)
    monkeypatch.setattr(scan,'open_context',lambda *_:(settings,runtime.owner.store,db,lambda src,folder:dict(id=src['source_id'],version=src['version'])))
    monkeypatch.setattr('app.receipt_hosted.production_authority',lambda *_:runtime.writer.authority)
    download=Mock(side_effect=lambda sid,*_:b'synthetic two-page original'if sid==multi['id']else raw)
    monkeypatch.setattr('app.google_clients.download_drive_file',download)
    monkeypatch.setattr(pdf,'page_count',lambda _:2)
    pages={}if not owned else dict(old=dict(page=dict(source=dict(source_file_id=multi['id'],source_content_hash='a'*64))))
    registry=SimpleNamespace(load=lambda:deepcopy(dict(pages=pages)))
    monkeypatch.setattr(pdf,'open_ownership_registry',lambda *_:registry)
    privacy=Mock(return_value=SimpleNamespace(classification='normal',gemini_allowed=True))
    monkeypatch.setattr(scan,'evaluate_receipt_privacy',privacy)
    def run(number,event='schedule',enabled='false',limit='1'):
        path=tmp_path/('plan'+str(number)+'.json')
        result=scan.execute(dict(RECEIPT_SCAN_PLAN=str(path),RECEIPT_HOSTED_REVIEW_BINDING='synthetic-owner-binding',
            RECEIPT_PARENT_ATTEMPT=runtime.writer.authority.attempt,GITHUB_EVENT_NAME=event,
            PDF_INTAKE_AUTOMATION_ENABLED=enabled,PDF_INTAKE_CONFIG_FILE_ID='synthetic-config',RECEIPT_INTAKE_LIMIT=limit),True)
        return result,json.loads(path.read_text())
    return runtime,transport,ai,db,multi,single,registry,download,privacy,run


@pytest.mark.parametrize('event',['schedule','workflow_dispatch'])
def test_new_hold_is_durable_and_next_run_reaches_normal_original_without_rereading_pdf(monkeypatch,tmp_path,event):
    runtime,transport,ai,db,multi,single,registry,download,privacy,run=prepared(monkeypatch,tmp_path)
    finance=deepcopy(db.rows);before=deepcopy(runtime.owner.store.value)
    first,plan=run(1,event)
    assert first['blocked']==1 and plan['sources']==[] and not plan['multipage_sources']
    privacy.assert_not_called()
    holds=[i for i in runtime.owner.store.value['confirmation_items'].values()if i['source']['source_id']==multi['id']]
    assert len(holds)==1 and holds[0]['status']=='waiting' and holds[0]['gate']['classification']=='sensitive_unknown'
    assert holds[0]['inputs']==['']*8 and '複数ページPDFの自動取込は停止中' in holds[0]['reason']
    assert all(runtime.owner.store.value['confirmation_items'][k]==v for k,v in before.get('confirmation_items',{}).items())
    second,plan=run(2,event)
    assert second['blocked']==0 and [s['source_id']for s in plan['sources']]==[single['id']]
    assert [c.args[0]for c in download.call_args_list]==[multi['id'],single['id']]
    assert db.rows==finance and db.calls==ai.analyze_receipt.call_count==0
    assert {k:v for k,v in runtime.owner.store.value.items()if k!='confirmation_items'}=={k:v for k,v in before.items()if k!='confirmation_items'}


def test_native_owned_original_is_excluded_without_creating_a_second_owner(monkeypatch,tmp_path):
    runtime,transport,ai,db,multi,single,registry,download,privacy,run=prepared(monkeypatch,tmp_path,owned=True)
    before=transport.read();result,plan=run(1)
    assert [s['source_id']for s in plan['sources']]==[single['id']]
    assert [c.args[0]for c in download.call_args_list]==[single['id']]
    assert transport.read()==before and db.calls==ai.analyze_receipt.call_count==0


def test_registry_failure_never_assumes_absent_ownership_or_reads_an_original(monkeypatch,tmp_path):
    runtime,transport,ai,db,multi,single,registry,download,privacy,run=prepared(monkeypatch,tmp_path)
    registry.load=Mock(side_effect=StateError('synthetic_registry_unknown'));before=transport.read()
    with pytest.raises(StateError):run(1)
    download.assert_not_called();privacy.assert_not_called()
    assert transport.read()==before and db.calls==ai.analyze_receipt.call_count==0


def test_explicitly_enabled_native_pdf_path_remains_reachable_for_its_existing_owner(monkeypatch,tmp_path):
    from app import pdf_intake_runner as engine
    runtime,transport,ai,db,multi,single,registry,download,privacy,run=prepared(monkeypatch,tmp_path,owned=True)
    # Enabled intake must inspect ownership too, so completed/manual/UNKNOWN
    # originals cannot monopolize the normal scheduled slot.
    native_page=dict(source=dict(source_file_id=multi['id'],source_content_hash=multi['sha256Checksum'],page_count=2),
        automatic_classification='normal',observation_complete=True,clearly_sensitive=False,human_page_kind=None)
    registry.load=Mock(return_value=dict(pages={str(n):dict(page=dict(native_page,page_number=n),
        status='observed',analysis={},units={})for n in (1,2)}))
    context=SimpleNamespace(store=object())
    opened=Mock(return_value=context);observe=Mock(return_value=['synthetic-existing-page-1','synthetic-existing-page-2'])
    monkeypatch.setattr(pdf,'Context',opened);monkeypatch.setattr(engine,'observe_source',observe)
    before=transport.read();result,plan=run(1,enabled='true')
    assert [p['source_id']for p in plan['multipage_sources']]==[multi['id']]
    opened.assert_called_once();observe.assert_called_once();privacy.assert_not_called()
    assert transport.read()==before and db.calls==ai.analyze_receipt.call_count==0


def test_partial_pdf_observation_does_not_block_later_normal_original_in_all_scope(monkeypatch,tmp_path):
    from app import pdf_intake_runner as engine
    from app.receipt_work_window import PROGRESS
    runtime,transport,ai,db,multi,single,registry,download,privacy,run=prepared(monkeypatch,tmp_path)
    monkeypatch.setattr(pdf,'Context',lambda *a,**k:SimpleNamespace(store=object()))
    monkeypatch.setattr(engine,'observe_source',Mock(return_value=['synthetic-first-page-only']))
    before=deepcopy(runtime.owner.store.value)
    result,plan=run(1,enabled='true',limit='all')
    assert result['inbox_evaluated']==2 and result['receipt_budget_deferred']==1
    assert not plan['multipage_sources'] and [s['source_id']for s in plan['sources']]==[single['id']]
    after=deepcopy(runtime.owner.store.value);cursor=after.pop(PROGRESS)
    assert after==before and cursor['scan'] in {multi['id'],single['id']}
    assert db.calls==ai.analyze_receipt.call_count==0


def test_four_new_medical_holds_do_not_block_normal_plan_or_three_case_handoff(monkeypatch,tmp_path):
    from app.receipt_scan_questions import backlog
    runtime,transport,ai,db,multi,single,registry,download,privacy,run=prepared(monkeypatch,tmp_path)
    held=[dict(id='000-private-held-'+str(n),version='1',mimeType='image/png')for n in range(4)]
    from app.google_clients import read_only_drive_service
    reader=read_only_drive_service()
    reader.files().list().execute.return_value=dict(files=held+[single])
    original_download=download.side_effect
    download.side_effect=lambda sid,*args:b'private-local-only:'+sid.encode() if sid!=single['id'] else original_download(sid,*args)
    # Distinct local observations; neither path opens an external parser.
    monkeypatch.setattr(scan,'evaluate_receipt_privacy',lambda raw,*a,**k:SimpleNamespace(
        classification='medical' if raw.startswith(b'private-') else 'normal',gemini_allowed=not raw.startswith(b'private-')))
    old=deepcopy(runtime.owner.store.value.get('confirmation_items',{}))
    result,plan=run(1,enabled='true',limit='all')
    assert result['inbox_evaluated']==5 and result['medical_detected']==4
    assert download.call_args_list[-1].args[0]==single['id']
    assert [s['source_id']for s in plan['sources']]==[single['id']] and 'native_questions'not in plan
    queued=backlog(runtime.owner.store.value)
    assert len(queued)==4 and {q['source']['source_id']for q in queued}=={f['id']for f in held}
    assert all(runtime.owner.store.value['confirmation_items'][k]==v for k,v in old.items())
    assert db.calls==ai.analyze_receipt.call_count==0


def test_missing_list_checksum_cannot_create_a_second_native_owner(monkeypatch,tmp_path):
    from hashlib import sha256
    runtime,transport,ai,db,multi,single,registry,download,privacy,run=prepared(monkeypatch,tmp_path)
    multi.pop('sha256Checksum')
    registry.load=lambda:dict(pages=dict(old=dict(page=dict(source=dict(source_file_id='synthetic-other-owned-id',
        source_content_hash=sha256(b'synthetic two-page original').hexdigest())))))
    before=transport.read()
    with pytest.raises(StateError,match='^receipt_hosted_native_owner_conflict_or_unknown$'):run(1)
    privacy.assert_not_called()


def test_future_multipage_enters_normal_schedule_without_current_owner_declaration(monkeypatch,tmp_path):
    from app import pdf_intake_runner as engine,receipt_inbox_confirmation as confirmation
    runtime,transport,ai,db,multi,single,registry,download,privacy,run=prepared(monkeypatch,tmp_path)
    monkeypatch.setattr(pdf,'Context',lambda *a,**k:SimpleNamespace(store=object()))
    seen=[]
    def observe(raw,sid,store,**kwargs):
        assert not confirmation.content_bound(raw,'application/pdf')
        seen.append(sid);return ['synthetic-page-1','synthetic-page-2']
    monkeypatch.setattr(engine,'observe_source',observe)
    before=transport.read();result,plan=run(1,'schedule',enabled='true')
    assert seen==[multi['id']]and plan['multipage_sources'][0]['source_id']==multi['id']
    assert transport.read()==before and db.calls==ai.analyze_receipt.call_count==0
    assert transport.read()==before and db.calls==ai.analyze_receipt.call_count==0


@pytest.mark.parametrize('classification',['normal','medical','payroll'])
def test_processing_reason_never_overrides_an_existing_privacy_classification(monkeypatch,tmp_path,classification):
    from app.receipt_confirmation import ReceiptConfirmation
    runtime,transport,ai,db,multi,single,registry,download,privacy,run=prepared(monkeypatch,tmp_path)
    service=ReceiptConfirmation(runtime.owner.store,db,Mock())
    before=transport.read()
    with pytest.raises(StateError,match='^confirmation_processing_hold_invalid$'):
        service.observe_intake_hold(dict(source_id=multi['id'],version='1',sha256='a'*64,mime_type='application/pdf'),
            'synthetic-inbox',SimpleNamespace(classification=classification),processing_hold='multipage_automation_disabled')
    assert transport.read()==before and db.calls==ai.analyze_receipt.call_count==0


def test_processing_hold_reaches_existing_case_column_without_financial_or_registration_effect(monkeypatch):
    from test_receipt_scan_questions import rig
    from test_receipt_column_layout import ColumnScriptReview
    from app import receipt_scan_questions as questions
    from app.medical_receipt_privacy import classify_receipt_text
    runtime,transport,ai,old,db,args,parent,entry,service,rows=rig(monkeypatch)
    source=deepcopy(next(iter(service.items.values()))['source']);source['mime_type']='application/pdf'
    value=deepcopy(runtime.owner.store.value);value['confirmation_items']={};runtime.owner.store.save(value)
    service.verify_source=Mock(return_value=dict(version=source['version']))
    service.observe_intake_hold(source,'synthetic-folder',classify_receipt_text(''),processing_hold='multipage_automation_disabled')
    before=deepcopy((service.items,db.rows,parent.value));port=ColumnScriptReview();runtime.review=port
    rows=questions.references({},service.items,'synthetic-folder')
    assert questions.stage(runtime,rows,'synthetic-folder')==1
    case=json.loads(port.state['cases'][-1][4])
    assert '複数ページPDFの自動取込は停止中' in case['draft']['note']
    from app.receipt_review_layout import fields
    note_row=next(i for i,(_,key) in enumerate(fields())if key==7)
    assert port.state['column_grid'][note_row][1]==case['draft']['note']
    assert case['source']==dict(source,classification='unknown')
    assert port.state['column_grid'][0]==['案件ID',case['case_id']]
    assert port.calls.count('intake')==1 and port.calls.count('claim')==0
    assert (service.items,db.rows,parent.value)==before and db.calls==ai.analyze_receipt.call_count==0
