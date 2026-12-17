"""Normal native question handoff, actual existing owner/Script and no live IO."""
from copy import deepcopy
from hashlib import sha256
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app import receipt_scan_questions as questions
from app.drive_run_state import StateError
from app.receipt_hosted import KEY
from app.receipt_purpose_owner import NativePurposeServices
from app.receipt_confirmation import ReceiptConfirmation,review_id
from app.receipt_intake_review import IntakeReviews
from test_receipt_purpose_owner import rig as native_rig,register,review_only_plan


def rig(monkeypatch):
    runtime,transport,ai,port,db,args,parent,entry,service,_=native_rig(monkeypatch,'medical')
    runtime.legacy_migration=False;args['legacy_migration']=False
    runtime.source_owner_check=Mock(return_value=False);runtime.pdf_owner_check=Mock(return_value=True)
    runtime.purpose_services.intake=IntakeReviews(service)
    rows=questions.references({},service.items,'synthetic-folder')
    return runtime,transport,ai,port,db,args,parent,entry,service,rows


def test_new_question_reaches_existing_one_tab_and_one_registration_returns_native_validation(monkeypatch):
    runtime,_,ai,port,db,_,parent,entry,service,rows=rig(monkeypatch)
    before=deepcopy((service.items,db.rows,parent.value))
    assert questions.stage(runtime,rows,'synthetic-folder')==1
    request=next(iter(runtime.owner.read()['requests'].values()))
    assert request['state']=='draft' and request['native_ref']==entry['native_ref']
    assert port.calls.count('intake')==1 and port.calls.count('claim')==0
    staged=json.loads(port.state['cases'][-1][4])
    rid=register(port,staged,dict(date='2026-01-01',merchant='Synthetic facility',amount=100,
        category='医療・保険｜病院',payment='現金'))
    result=runtime.register(rid)
    assert result['state']=='検証済み・未記帳' and result['financial_write_count']==0
    assert json.loads(port.read(rid)['row'][8])==result
    state=deepcopy(runtime.owner.store.value)
    assert questions.stage(runtime,rows,'synthetic-folder')==0
    assert runtime.owner.store.value==state
    assert (service.items,db.rows,parent.value)==before and db.calls==ai.analyze_receipt.call_count==0


def test_parent_handoff_does_not_adopt_old_questions_or_choices(monkeypatch):
    *_,service,rows=rig(monkeypatch)
    before=deepcopy(service.items)
    assert questions.references(before,service.items,'synthetic-folder')==[]
    after=deepcopy(service.items);item=next(iter(after.values()));item['inputs'][7]='retained choice'
    assert questions.references(before,after,'synthetic-folder')==[]
    with pytest.raises(StateError):questions.references({},after,'synthetic-folder')


@pytest.mark.parametrize('change',['financial','migration','fixed_plan','native','version','folder','parent','duplicate','owner','pdf','inputs'])
def test_changed_handoff_or_owner_boundary_stops_before_any_intake(monkeypatch,change):
    runtime,_,_,port,db,_,_,entry,service,rows=rig(monkeypatch)
    if change=='financial':
        # A mismatched caller capability is still denied. A fully consistent
        # normal composition now stages questions without financial authority.
        runtime.native_apply=True
    elif change=='migration':runtime.legacy_migration=True
    elif change=='fixed_plan':review_only_plan(runtime,entry)
    elif change=='native':rows[0]['native_ref']['snapshot_digest']='0'*64
    elif change=='version':service.verify_source=lambda *_:dict(version='999')
    elif change=='folder':rows[0]['folder_id']='different-inbox'
    elif change=='parent':runtime.writer.authority.env['RECEIPT_PARENT_ATTEMPT']='revoked'
    elif change=='duplicate':rows.append(deepcopy(rows[0]))
    elif change=='owner':runtime.source_owner_check.return_value=True
    elif change=='pdf':runtime.pdf_owner_check.return_value=False
    elif change=='inputs':
        value=deepcopy(runtime.owner.store.value);value['confirmation_items'][rows[0]['native_ref']['key']]['inputs'][0]='new draft'
        runtime.owner.store.save(value)
    before=deepcopy((runtime.owner.store.value,db.rows))
    with pytest.raises(StateError):questions.stage(runtime,rows,'synthetic-folder')
    assert (runtime.owner.store.value,db.rows)==before and port.calls.count('intake')==0


def test_second_invalid_native_reference_denies_first_question_before_write(monkeypatch):
    runtime,_,_,port,_,_,_,_,service,rows=rig(monkeypatch)
    other=deepcopy(rows[0]);other['native_ref']['key']='missing-native-key';rows.append(other)
    before=deepcopy(runtime.owner.store.value)
    with pytest.raises(StateError):questions.stage(runtime,rows,'synthetic-folder')
    assert runtime.owner.store.value==before and port.calls.count('intake')==0


def test_lost_intake_reply_keeps_started_owner_and_never_replays(monkeypatch):
    runtime,_,_,port,_,_,_,_,_,rows=rig(monkeypatch)
    old=port.intake
    def lost(*args):old(*args);raise TimeoutError()
    port.intake=lost
    with pytest.raises(TimeoutError):questions.stage(runtime,rows,'synthetic-folder')
    assert port.calls.count('intake')==1
    assert next(iter(runtime.owner.store.value[KEY]['requests'].values()))['state']=='started'
    with pytest.raises(StateError):questions.stage(runtime,rows,'synthetic-folder')
    assert port.calls.count('intake')==1


def test_new_question_backlog_resumes_after_budget_without_adopting_old_questions(monkeypatch):
    runtime,_,ai,port,db,_,_,_,service,rows=rig(monkeypatch)
    before=deepcopy(service.items)
    questions.enqueue(runtime.owner.store,rows,runtime.writer.authority.check)
    assert questions.backlog(runtime.owner.store.value)==rows and service.items==before
    assert questions.stage_queued(runtime,'synthetic-folder',SimpleNamespace(can_start=lambda _:False))==dict(staged=0,deferred=1)
    assert 'intake'not in port.calls
    result=questions.stage_queued(runtime,'synthetic-folder',SimpleNamespace(can_start=lambda _:True))
    assert result==dict(staged=1,deferred=0) and questions.BACKLOG not in runtime.owner.store.value
    requests=deepcopy(runtime.owner.read()['requests'])
    assert questions.stage_queued(runtime,'synthetic-folder',SimpleNamespace(can_start=lambda _:True))==dict(staged=0,deferred=0)
    assert port.calls.count('intake')==1 and runtime.owner.read()['requests']==requests
    assert service.items==before and ai.analyze_receipt.call_count==db.calls==0


def test_more_than_three_new_questions_collect_without_adopting_before_or_old_inputs():
    from app.receipt_confirmation import medical_waiting_item
    items={}
    for n in range(5):
        source=dict(source_id='synthetic-new-held-source-'+str(n),version='1',sha256=str(n)*64,mime_type='image/png')
        items[review_id('medical',source)]=medical_waiting_item(source,'synthetic-folder')
    before={next(iter(items)):deepcopy(next(iter(items.values())))}
    rows=questions.references(before,items,'synthetic-folder',limit=None)
    assert len(rows)==4 and all(r['native_ref']['key']not in before for r in rows)
    with pytest.raises(StateError):questions.references(before,items,'synthetic-folder')
    modified=deepcopy(items);modified[next(k for k in items if k not in before)]['inputs'][0]='owner draft'
    with pytest.raises(StateError):questions.references(before,modified,'synthetic-folder',limit=None)


def test_lost_queued_intake_never_acknowledges_or_resends(monkeypatch):
    runtime,_,_,port,db,_,_,_,_,rows=rig(monkeypatch)
    questions.enqueue(runtime.owner.store,rows,runtime.writer.authority.check)
    intake=port.intake
    def lost(*args):intake(*args);raise TimeoutError()
    port.intake=lost
    with pytest.raises(TimeoutError):questions.stage_queued(runtime,'synthetic-folder',SimpleNamespace(can_start=lambda _:True))
    assert questions.backlog(runtime.owner.store.value)==rows
    with pytest.raises(StateError):questions.stage_queued(runtime,'synthetic-folder',SimpleNamespace(can_start=lambda _:True))
    assert port.calls.count('intake')==1 and db.calls==0
    assert next(iter(runtime.owner.store.value[KEY]['requests'].values()))['state']=='started'


def test_queue_cooldown_expiry_retains_unsent_case_before_second_intake(monkeypatch):
    from app.receipt_confirmation import medical_waiting_item
    from app.sheets import SheetsReadPacer
    items={}
    for n in range(2):
        source=dict(source_id='synthetic-queued-'+str(n),version='1',sha256=str(n)*64,mime_type='image/png')
        items[review_id('medical',source)]=medical_waiting_item(source,'synthetic-folder')
    rows=questions.references({},items,'synthetic-folder')
    store=SimpleNamespace(value={questions.BACKLOG:rows},payload=b'unchanged',transport=SimpleNamespace(read=lambda:b'unchanged'))
    store.save=lambda value,**kwargs:setattr(store,'value',value)
    runtime=SimpleNamespace(owner=SimpleNamespace(store=store),writer=SimpleNamespace(authority=SimpleNamespace(check=Mock())))
    now=[0];sent=[]
    pacer=SheetsReadPacer(interval=61,clock=lambda:now[0],sleep=lambda delay:now.__setitem__(0,now[0]+delay))
    monkeypatch.setattr(questions,'stage',lambda r,rs,f:sent.append((now[0],rs[0]))or 1)
    result=questions.stage_queued(runtime,'synthetic-folder',SimpleNamespace(can_start=lambda _:now[0]<30),case_pacer=pacer)
    assert result==dict(staged=1,deferred=1) and now[0]==61
    assert sent==[(0,rows[0])] and questions.backlog(store.value)==rows[1:]


def test_actual_source_entry_hands_new_questions_to_existing_owner(monkeypatch,tmp_path):
    from app import production_source as source,receipt_hosted
    runtime,_,ai,port,db,_,parent,_,service,rows=rig(monkeypatch)
    path=tmp_path/'existing-scan.json'
    path.write_text(json.dumps(dict(sources=[],multipage_sources=[],hosted_receipts=True,native_questions=rows)))
    monkeypatch.setenv('RECEIPT_SCAN_PLAN',str(path));monkeypatch.setenv('RECEIPT_CONFIRMATION_BINDING','existing')
    monkeypatch.setenv('RECEIPT_HOSTED_REVIEW_BINDING','existing')
    monkeypatch.setattr(source,'SheetsDB',Mock(return_value=db))
    monkeypatch.setattr(source,'make_receipt_pipeline',Mock(return_value=runtime.pipeline))
    monkeypatch.setattr(receipt_hosted,'open_pipeline',Mock(return_value=runtime))
    monkeypatch.setattr(source,'process_inbox',Mock())
    before=deepcopy((service.items,db.rows,parent.value))
    settings=SimpleNamespace(spreadsheet_id='synthetic-sheet',receipt_drive_folder_id='synthetic-folder',
        processed_drive_folder_id='',validate=Mock())
    result=source.receipts(settings,apply=True)
    assert result['needs_review']==1 and result['written']==0 and port.calls.count('intake')==1
    assert (service.items,db.rows,parent.value)==before and ai.analyze_receipt.call_count==db.calls==0


def test_all_scope_source_finishes_normal_work_before_question_cooldowns(monkeypatch,tmp_path):
    from app import production_source as source,receipt_hosted
    runtime,_,ai,port,db,_,_,_,service,rows=rig(monkeypatch)
    questions.enqueue(runtime.owner.store,rows,runtime.writer.authority.check)
    path=tmp_path/'all-scan.json'
    path.write_text(json.dumps(dict(sources=[dict(source_id='synthetic-ready-normal')],multipage_sources=[],hosted_receipts=True)))
    for name,value in dict(RECEIPT_SCAN_PLAN=str(path),RECEIPT_CONFIRMATION_BINDING='existing',
            RECEIPT_HOSTED_REVIEW_BINDING='existing',RECEIPT_INTAKE_LIMIT='all').items():monkeypatch.setenv(name,value)
    monkeypatch.setattr(source,'SheetsDB',Mock(return_value=db))
    monkeypatch.setattr(source,'make_receipt_pipeline',Mock(return_value=runtime.pipeline))
    monkeypatch.setattr(receipt_hosted,'open_pipeline',Mock(return_value=runtime))
    order=[]
    runtime.process_pending=Mock(side_effect=lambda **k:order.append('pending'))
    runtime.flush_pdf_projections=Mock(side_effect=lambda:order.append('pdf_questions')or{})
    monkeypatch.setattr(source,'process_inbox',lambda *a,**k:order.append('normal_work'))
    handoff=questions.stage_queued
    def after(*args,**kwargs):
        order.append('questions');kwargs['case_pacer']=None
        return handoff(*args,**kwargs)
    monkeypatch.setattr(questions,'stage_queued',after)
    settings=SimpleNamespace(spreadsheet_id='synthetic-sheet',receipt_drive_folder_id='synthetic-folder',processed_drive_folder_id='',validate=Mock())
    result=source.receipts(settings,apply=True)
    assert order==['pending','normal_work','pdf_questions','questions']
    assert result['needs_review']==1 and port.calls.count('intake')==1 and not questions.backlog(runtime.owner.store.value)
    assert ai.analyze_receipt.call_count==db.calls==0


@pytest.mark.parametrize('kind',['medical','intake'])
def test_new_question_uses_existing_case_column_registration_and_same_column_result(monkeypatch,kind):
    from test_receipt_column_layout import ColumnScriptReview
    from app import receipt_review_layout as layout
    runtime,_,ai,old,db,_,parent,entry,service,rows=rig(monkeypatch)
    if kind=='intake':
        source=deepcopy(next(iter(service.items.values()))['source'])
        value=deepcopy(service.store.value);value['confirmation_items']={};service.store.save(value)
        service.observe_intake_hold(source,'synthetic-folder',SimpleNamespace(classification='unknown'))
        rows=questions.references({},service.items,'synthetic-folder')
    port=ColumnScriptReview();runtime.review=port
    initial=deepcopy((service.items,db.rows,parent.value))
    assert questions.stage(runtime,rows,'synthetic-folder')==1
    entry=json.loads(port.state['cases'][-1][4]);case_id=entry['case_id']
    assert port.state['column_grid'][0]==['案件ID',case_id]
    values=(dict(date='2026-01-01',merchant='Synthetic clinic',amount=100,
        category='医療・保険｜病院',payment='現金') if kind=='medical'
        else dict(action='種類を確認',kind='医療'))
    port.register_case(entry,values)
    result=runtime.register(entry['request_id'])
    assert result['state']=='検証済み・未記帳' and result['financial_write_count']==0
    assert json.loads(port.read(entry['request_id'])['row'][8])==result
    result_row=next(i for i,(_,key) in enumerate(layout.fields()) if key==6)
    # This receiver executes real Script IO, but does not emulate Google calc.
    # Prove the same column retains the request-backed result formula instead
    # of mistaking its fixture's stale effective scalar for a live display.
    formula=port.state['column_cells'][str(result_row+1)+':2']['userEnteredValue']['formulaValue']
    assert "'_receipt_requests'!" in formula and entry['purpose'] in formula
    assert '検証済み・未記帳' in formula and 'COLUMN()' in formula
    uuid_row=next(i for i,(_,key) in enumerate(layout.fields()) if key==93)
    assert port.state['column_grid'][uuid_row][1]==entry['request_id']
    assert port.state['column_grid'][0]==['案件ID',case_id]
    assert (service.items,db.rows,parent.value)==initial and db.calls==ai.analyze_receipt.call_count==0
