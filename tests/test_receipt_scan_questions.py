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
        runtime.native_apply=True;runtime.owner.financial_apply=True
        value=deepcopy(runtime.owner.store.value);value[KEY]['financial_write_enabled']=True;runtime.owner.store.save(value)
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
