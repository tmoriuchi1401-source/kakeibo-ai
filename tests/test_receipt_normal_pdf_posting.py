"""New normal registration -> existing native PDF writer, synthetic IO only."""
from copy import deepcopy
from types import SimpleNamespace
import json
import pytest
from app.page_receipt_model import digest
from app.drive_run_state import StateError
from app.receipt_hosted import KEY
from app.receipt_hosted_review import OwnerReviewPort
from app.receipt_purpose_owner import make_pdf_case,check_request
from app import receipt_normal_pdf_posting as normal
from app import receipt_pdf_posting as posting
from test_shared_original_script_boundary import rig as shared_rig
from test_receipt_column_layout import ColumnScriptReview
from test_receipt_hosted_connection import hosted
from test_receipt_pdf_review import PDF_RAW
from test_receipt_pdf_posting import financial


def setup(monkeypatch,count=4,*,shared=True,other_queue_metadata=False,inputs=None,blank_quantities=False,native_unprinted_quantities=False,register=True,capacity=None,unsigned_prepared=False):
    if shared:
        runtime,_,ai,old,accounting,_,parent,service,_,db,_,flags=shared_rig(monkeypatch,'pdf_accounting',item_count=count,classification='normal',unsigned_prepared=unsigned_prepared)
    else:
        from test_receipt_scan_pdf_reviews import rig
        runtime,_,ai,old,accounting,_,parent,service,db,_,_,_,_,_,_=rig(monkeypatch,'normal')
        count=38;flags={}
        runtime.owner.store.transport.binding=SimpleNamespace(file_id='existing-owned-synthetic-native')
    service.read_categories=db.categories
    uid=next(uid for r in service.store.load()['pages'].values() for uid in r['units'])
    if native_unprinted_quantities:
        from app.receipt_item_review import prepare,card
        registry=service.store.load();unit=next(r['units'][uid] for r in registry['pages'].values() if uid in r['units'])
        legacy=deepcopy(unit['candidate']['record']['legacy'])
        for item in legacy['parsed']['items']:item['quantity']=None
        legacy.pop('candidate_digest');legacy['candidate_digest']=digest(legacy)
        unit['candidate']['record']=prepare(legacy,db.categories())
        unit['candidate']['view']=card(unit['candidate']['record'],categories=db.categories())
        registry['generation']+=1;service.store.save(registry)
    total=count*100
    if unsigned_prepared and shared:total+=50
    if unsigned_prepared and not shared:
        from app import receipt_item_review as item_review
        from app.pdf_intake_runner import PageIntake
        registry=service.store.load();key,record=next((k,r)for k,r in registry['pages'].items()if uid in r['units'])
        unit=record['units'][uid];current=item_review.fields(unit['candidate']['record']);total+=50
        current.update(action='記帳する',amount=total,memo='Preserved unsigned input')
        current['items'][0].update(name='Corrected original product',amount=150,quantity=2)
        snapshot=item_review.snapshot(item_review.card(unit['candidate']['record'],categories=db.categories()),current)
        denied=lambda *_:pytest.fail('no proof or AI while preparing input')
        preparer=PageIntake(service.store,lambda _:PDF_RAW,db,SimpleNamespace(verify=denied),denied)
        assert preparer.prepare_manual(key,uid,snapshot)['status']=='awaiting_authenticated_confirmation'
        registry=service.store.load();registry['pages'][key]['units'][uid]['candidate']['ui_projected']=True
        registry['generation']+=1;service.store.save(registry)
    entry=make_pdf_case(service,'pdf_accounting',uid)
    bridge=ColumnScriptReview() if capacity is None else ColumnScriptReview(capacity)
    bridge.state['config']=old.state['config'];bridge.bootstrap_transport=runtime.owner.store.transport;bridge.flags=flags
    config=json.loads(bridge.state['properties']['RECEIPT_REVIEW_CONFIG_JSON']);config.update(old.state['config'])
    bridge.state['properties']['RECEIPT_REVIEW_CONFIG_JSON']=json.dumps(config)
    if shared:bridge.state['properties']['RECEIPT_REVIEW_SHARED_SOURCES_JSON']=old.state['properties']['RECEIPT_REVIEW_SHARED_SOURCES_JSON']
    monkeypatch.setattr('test_receipt_column_layout.RAW',PDF_RAW)
    runtime.review=bridge
    if shared:runtime.stage_native(entry)
    else:
        from app.receipt_purpose_owner import stage
        stage(runtime,entry,ordinary_question=True)
    items={}
    if blank_quantities:
        from app.receipt_pdf_items import project
        unit=next(r['units'][uid] for r in service.store.load()['pages'].values() if uid in r['units'])
        cells=project(uid,unit)['cells']
        items={i:cells[i*9:i*9+9] for i in range(count)}
        for row in items.values():row[1]=''
    if register:bridge.register_case(entry,dict(action='原本と全商品を確認',amount=total,**(inputs or {})),items)
    from app import receipt_review_layout as layout
    col=bridge.state['column_grid'][0].index(entry['case_id'])
    for logical,value in ((4,total),(5,0)):
        index=next(i for i,(_,key) in enumerate(layout.fields()) if key==logical)
        bridge.state['column_grid'][index][col]=value
    class Session:
        def post(self,url,**kw):
            assert kw['json']['function']=='receiptHostedBackend' and kw['allow_redirects'] is False
            answer=bridge.call(hosted(**kw['json']['parameters'][0]))
            return SimpleNamespace(status_code=200,json=lambda:dict(done=True,response={
                '@type':'type.googleapis.com/google.apps.script.v1.ExecutionResponse','result':answer}))
    binding=bridge.status()['binding'];port=OwnerReviewPort(Session(),binding['script_id'],'synthetic-deployment-id')
    port.binding=dict(binding,deployment_id=port.deployment_id);runtime.review=port
    service.store.io.config=dict(file_id='synthetic-native-pdf-registry',folder_id='synthetic-private-folder',
        inbox_id='historical-pdf-inbox',processed_id='historical-pdf-processed',owner_digest=digest(binding['owner_email']))
    db.sid=runtime.owner.store.spreadsheet_id;runtime.writer.db=db
    runtime.native_apply=runtime.owner.financial_apply=True;runtime.legacy_migration=False
    value=deepcopy(runtime.owner.store.value);value[KEY]['financial_write_enabled']=True;runtime.owner.store.save(value)
    def observe(_):
        value=financial(db,accounting);value['metadata']['spreadsheetId']=db.sid
        if other_queue_metadata:
            value['metadata']['sheets'].append(dict(properties=dict(title='_手入力受付',sheetId=9999,
                gridProperties=dict(rowCount=2000+bool(db.writes),columnCount=6))))
        value['financial_metadata_sha256']=digest(value['metadata']);return normal.financial_view(value)
    monkeypatch.setattr(normal,'observe_financial',observe)
    from app.pdf_intake_runner import PageIntake
    def runner(current,current_db,*,apply):
        assert apply and current is service and current_db is db
        def denied(*_):pytest.fail('No AI, source bytes or new proof in registered posting')
        return PageIntake(current.store,denied,current_db,None,denied,unit_limit=1)
    monkeypatch.setattr(posting,'open_runner',runner)
    return runtime,bridge,entry,service,db,accounting,ai,parent


def test_one_normal_registration_finishes_native_writer_seven_table_readback_and_same_case(monkeypatch):
    runtime,bridge,entry,service,db,accounting,ai,_=setup(monkeypatch)
    before=deepcopy(service.store.load());answer=runtime.register(entry['request_id'])
    assert answer['state']=='記帳済み' and answer['financial_write_count']==6 and answer['exact_readback'] is True
    assert len(db.writes)==3 and len(db.data['支出明細'])==4 and sum(r[4] for r in db.data['支出明細'])==400
    assert accounting.calls==ai.analyze_receipt.call_count==0
    request=runtime.owner.read()['requests'][entry['request_id']];check_request(request,entry['request_id'])
    assert request['result']['state']=='検証済み・未記帳' and request['posting']['phase']=='complete'
    assert json.loads(runtime.review.read(entry['request_id'])['row'][8])==answer
    assert bridge.calls.count('claim')==bridge.calls.count('writing')==bridge.calls.count('finish')==1
    assert 'manual_post' not in bridge.calls
    old=next(r['units'][entry['native_ref']['key']] for r in before['pages'].values() if entry['native_ref']['key'] in r['units'])
    unit=next(r['units'][entry['native_ref']['key']] for r in service.store.load()['pages'].values() if entry['native_ref']['key'] in r['units'])
    assert unit['candidate']==old['candidate'] and unit['status']=='imported' and unit['intent']['status']=='complete'
    state=runtime.owner.store.transport.read();writes=deepcopy(db.writes)
    with pytest.raises(StateError):runtime.register(entry['request_id'])
    assert runtime.owner.store.transport.read()==state and db.writes==writes


@pytest.mark.parametrize('shared',[False,True])
def test_new_real_registration_posts_unsigned_prepared_values_once_without_adopting_old_proof(monkeypatch,shared):
    runtime,bridge,entry,service,db,accounting,ai,_=setup(monkeypatch,shared=shared,unsigned_prepared=True)
    assert json.loads(entry['native_snapshot_json'])['items_view']['schema']=='native-pdf-unit-items-view-v3'
    old=deepcopy(service.store.load());result=runtime.register(entry['request_id'])
    assert result['state']=='記帳済み'and result['exact_readback']is True
    assert sum(row[4]for row in db.data['支出明細'])==entry['draft']['amount'] and len(db.writes)==3
    before_unit=next(r['units'][entry['native_ref']['key']]for r in old['pages'].values()if entry['native_ref']['key']in r['units'])
    unit=next(r['units'][entry['native_ref']['key']]for r in service.store.load()['pages'].values()if entry['native_ref']['key']in r['units'])
    assert unit['candidate']==before_unit['candidate']and unit['status']=='imported'
    from app.pdf_intake_runner import plan as native_plan
    page=next(r['page']for r in old['pages'].values()if entry['native_ref']['key']in r['units'])
    assert unit['intent']['plan']==native_plan(before_unit['candidate']['posting']['parsed'],entry['native_ref']['key'],
        page,db.categories(),before_unit['candidate']['prepared_at'])
    assert accounting.calls==ai.analyze_receipt.call_count==0
    assert bridge.calls.count('claim')==bridge.calls.count('writing')==bridge.calls.count('finish')==1
    state=runtime.owner.store.transport.read();writes=deepcopy(db.writes)
    with pytest.raises(StateError):runtime.register(entry['request_id'])
    assert runtime.owner.store.transport.read()==state and db.writes==writes


@pytest.mark.parametrize('after',[1,2,3])
def test_lost_native_append_keeps_both_fences_and_never_replays(monkeypatch,after):
    runtime,_,entry,service,db,_,ai,_=setup(monkeypatch);db.fail_after=after
    with pytest.raises(StateError):runtime.register(entry['request_id'])
    root=runtime.owner.store.transport.read();native=deepcopy(service.store.load());writes=deepcopy(db.writes)
    with pytest.raises(StateError,match='unknown_no_retry'):runtime.owner.read()
    assert len(writes)==after and runtime.owner.store.transport.read()==root and service.store.load()==native and db.writes==writes
    assert ai.analyze_receipt.call_count==0


def test_off_only_validates_and_does_not_open_native_writer(monkeypatch):
    runtime,_,entry,service,db,_,ai,_=setup(monkeypatch)
    value=deepcopy(runtime.owner.store.value);value[KEY]['financial_write_enabled']=False;runtime.owner.store.save(value)
    before=deepcopy(service.store.load());answer=runtime.register(entry['request_id'])
    assert answer['state']=='検証済み・未記帳' and answer['financial_write_count']==0
    assert service.store.load()==before and not db.writes and ai.analyze_receipt.call_count==0


def test_parent_revocation_before_first_native_append_denies_effects(monkeypatch):
    runtime,_,entry,_,db,_,_,parent=setup(monkeypatch)
    original=posting.open_runner
    def revoked(*args,**kwargs):
        value=original(*args,**kwargs);parent.fail('receipts');return value
    monkeypatch.setattr(posting,'open_runner',revoked)
    with pytest.raises(StateError):runtime.register(entry['request_id'])
    assert not db.writes


def test_ordinary_owned_PDF_does_not_require_a_historical_shared_source_plan(monkeypatch):
    runtime,_,entry,service,db,_,ai,_=setup(monkeypatch,shared=False)
    assert service.shared_sources is None
    answer=runtime.register(entry['request_id'])
    assert answer['state']=='記帳済み' and answer['financial_write_count']==40
    assert len(db.data['支出明細'])==38 and len(db.writes)==3 and ai.analyze_receipt.call_count==0
    assert runtime.owner.read()['requests'][entry['request_id']]['posting']['phase']=='complete'


def test_nonfinancial_intake_grid_growth_does_not_become_a_false_unknown_accounting_result(monkeypatch):
    runtime,_,entry,_,db,_,_,_=setup(monkeypatch,other_queue_metadata=True)
    result=runtime.register(entry['request_id'])
    assert result['state']=='記帳済み' and result['exact_readback'] is True and len(db.writes)==3
    assert runtime.owner.read()['requests'][entry['request_id']]['posting']['phase']=='complete'


@pytest.mark.parametrize('wrong_dependency',[False,True])
def test_existing_category_return_formula_has_a_separate_exact_native_dependency(monkeypatch,wrong_dependency):
    from app.category_navigation import return_formula,WORKFLOW
    runtime,_,entry,_,db,accounting,_,_=setup(monkeypatch)
    def observe(_):
        value=financial(db,accounting);value['metadata']['spreadsheetId']=db.sid
        value['metadata']['sheets'].append(dict(properties=dict(title=WORKFLOW,sheetId=9999 if wrong_dependency else 8888,
            gridProperties=dict(rowCount=1000,columnCount=26))))
        for region in value['values']['FORMULA']:
            if region['range'].startswith("'支出明細'!"):
                for row in region.get('values',[])[1:]:
                    if row and str(row[0]).startswith('R-pdf-receipt-'):
                        row.extend(['']*max(0,13-len(row)));row.append(return_formula(db.sid,8888))
        value['financial_sha256']=digest(value['values']);value['financial_metadata_sha256']=digest(value['metadata'])
        return normal.financial_view(value)
    monkeypatch.setattr(normal,'observe_financial',observe)
    if wrong_dependency:
        with pytest.raises(StateError):runtime.register(entry['request_id'])
        assert runtime.owner.store.value[KEY]['requests'][entry['request_id']]['posting']['phase']=='writer_started'
    else:
        assert runtime.register(entry['request_id'])['state']=='記帳済み'
        assert runtime.owner.read()['requests'][entry['request_id']]['posting']['phase']=='complete'
    assert len(db.writes)==3


@pytest.mark.parametrize('operation',['writing','finish'])
def test_lost_delivered_UI_reply_does_not_reclaim_or_repeat_native_write(monkeypatch,operation):
    runtime,_,entry,service,db,_,ai,_=setup(monkeypatch)
    original=getattr(runtime.review,operation)
    def lost(*args):original(*args);raise TimeoutError()
    monkeypatch.setattr(runtime.review,operation,lost)
    with pytest.raises(TimeoutError):runtime.register(entry['request_id'])
    root=runtime.owner.store.transport.read();native=deepcopy(service.store.load());calls=deepcopy(db.writes)
    with pytest.raises(StateError,match='unknown_no_retry'):runtime.owner.read()
    assert len(calls)==(0 if operation=='writing' else 3)
    assert runtime.owner.store.transport.read()==root and service.store.load()==native and db.writes==calls
    assert ai.analyze_receipt.call_count==0


def test_original_version_changed_after_one_append_stops_before_the_next(monkeypatch):
    runtime,_,entry,service,db,_,_,_=setup(monkeypatch)
    original=service.shared_sources.verify
    def changed(*args,**kwargs):
        value=original(*args,**kwargs)
        if db.writes:value=deepcopy(value);value['source']['version']=str(int(value['source']['version'])+1)
        return value
    monkeypatch.setattr(service.shared_sources,'verify',changed)
    with pytest.raises(StateError):runtime.register(entry['request_id'])
    assert len(db.writes)==1
    with pytest.raises(StateError,match='unknown_no_retry'):runtime.owner.read()


@pytest.mark.parametrize('financial',[True,False])
def test_actual_source_routes_registered_posting_to_existing_projection(monkeypatch,tmp_path,financial):
    from unittest.mock import Mock
    from app import production_source as source,receipt_hosted,expense_view
    runtime,_,entry,_,db,_,ai,_=setup(monkeypatch)
    if not financial:
        value=deepcopy(runtime.owner.store.value);value[KEY]['financial_write_enabled']=False;runtime.owner.store.save(value)
    path=tmp_path/'existing-scan.json';path.write_text(json.dumps(dict(sources=[],multipage_sources=[],hosted_receipts=True)))
    monkeypatch.setenv('RECEIPT_SCAN_PLAN',str(path));monkeypatch.setenv('RECEIPT_CONFIRMATION_BINDING','existing')
    monkeypatch.setenv('RECEIPT_HOSTED_REVIEW_BINDING','existing')
    monkeypatch.setattr(source,'SheetsDB',Mock(return_value=db));monkeypatch.setattr(source,'make_receipt_pipeline',Mock(return_value=runtime.pipeline))
    monkeypatch.setattr(receipt_hosted,'open_pipeline',Mock(return_value=runtime));inbox=Mock();monkeypatch.setattr(source,'process_inbox',inbox)
    view=Mock();monkeypatch.setattr(expense_view,'ExpenseViewPipeline',Mock(return_value=view))
    settings=SimpleNamespace(spreadsheet_id=db.sid,receipt_drive_folder_id='synthetic-folder',processed_drive_folder_id='',validate=Mock())
    result=source.receipts(settings,apply=True)
    assert result['written']==int(financial) and view.refresh.call_count==int(financial)
    assert len(db.writes)==(3 if financial else 0)and ai.analyze_receipt.call_count==0
    row=runtime.review.read(entry['request_id'])['row']
    assert row[7]==('記帳済み'if financial else'検証済み・未記帳')
    inbox.assert_called_once()


def test_unknown_finish_never_emits_a_success_to_projection(monkeypatch):
    from unittest.mock import Mock
    runtime,_,_,_,db,_,ai,_=setup(monkeypatch);finish=runtime.review.finish
    def lost(*args):finish(*args);raise TimeoutError()
    monkeypatch.setattr(runtime.review,'finish',lost);progress=Mock()
    with pytest.raises(TimeoutError):runtime.process_pending(stage_sources=False,progress=progress)
    assert len(db.writes)==3 and ai.analyze_receipt.call_count==0
    progress.assert_not_called()
    with pytest.raises(StateError):runtime.process_pending(stage_sources=False,progress=progress)
    assert len(db.writes)==3;progress.assert_not_called()


def registered_purchase(monkeypatch,*,payment='au PAY',blank_quantities=False,native_unprinted_quantities=False):
    runtime,bridge,entry,service,db,accounting,ai,parent=setup(monkeypatch,shared=not native_unprinted_quantities,inputs=dict(payment=payment),blank_quantities=blank_quantities,native_unprinted_quantities=native_unprinted_quantities)
    expense=['existing-purchase',entry['draft']['date'],entry['draft']['merchant'],'Preserved product',entry['draft']['amount'],
        '食費','食料品','au PAY','au PAY','','aupay:existing-purchase','Preserved memo','active']
    imported=[expense[10],'old timestamp','au PAY','old-import-source',expense[1],expense[2],expense[4],'au PAY',
        'auto_expense',expense[0],'old hash','Purchase']
    db.data['支出明細'].append(expense);db.data['取込データ'].append(imported)
    db.get=lambda region:[] if region=="'店舗'!A2:C" else db.get_raw(region)
    def sheet_rows(region,**_):
        title=region.split("'")[1]
        if title in db.data:return db.get_raw(region)
        if title=='要確認':return []  # This fixture has no historical review inputs.
        rows=deepcopy(accounting.rows[title]);return rows if '!A1:' in region else rows[1:]
    runtime.writer.readers=SimpleNamespace(sheet_rows=sheet_rows)
    return runtime,bridge,entry,service,db,accounting,ai,parent


def test_registered_pdf_uses_actual_purchase_writer_without_second_expense(monkeypatch):
    runtime,bridge,entry,service,db,_,ai,_=registered_purchase(monkeypatch)
    old=deepcopy(db.data);registry=deepcopy(service.store.load())
    result=runtime.register(entry['request_id'])
    assert result['state']=='記帳済み' and result['financial_write_count']==2 and result['exact_readback']
    assert db.data['支出明細']==old['支出明細'] and len(db.writes)==2
    assert db.data['レシート'][:-1]==old['レシート'] and db.data['取込データ'][:-1]==old['取込データ']
    assert db.data['取込データ'][-1][8:10]==['matched_receipt','existing-purchase']
    key=next(k for k,r in registry['pages'].items() if entry['native_ref']['key'] in r['units'])
    unit=service.store.load()['pages'][key]['units'][entry['native_ref']['key']]
    assert unit['candidate']==registry['pages'][key]['units'][entry['native_ref']['key']]['candidate']
    assert unit['status']=='reconciled_existing' and unit['intent']['request_id']==entry['request_id']
    assert unit['intent']['status']=='complete' and unit['readback']['spending_delta']==0
    assert ai.analyze_receipt.call_count==0 and bridge.calls.count('finish')==1
    state=runtime.owner.store.transport.read();writes=deepcopy(db.writes)
    with pytest.raises(StateError):runtime.register(entry['request_id'])
    assert state==runtime.owner.store.transport.read() and writes==db.writes


@pytest.mark.parametrize('after',[1,2])
def test_registered_pdf_link_lost_append_retains_native_and_root_fences(monkeypatch,after):
    runtime,_,entry,service,db,_,ai,_=registered_purchase(monkeypatch);db.fail_after=after
    try:runtime.register(entry['request_id'])
    except StateError:pass
    assert len(db.writes)==after
    old=deepcopy(db.writes);root=runtime.owner.store.transport.read();native=service.store.load()
    with pytest.raises(StateError):runtime.register(entry['request_id'])
    assert old==db.writes and root==runtime.owner.store.transport.read() and native==service.store.load()
    assert db.data['支出明細'][0][0]=='existing-purchase' and ai.analyze_receipt.call_count==0


@pytest.mark.parametrize('change',['void','already_linked','ambiguous'])
def test_registered_pdf_purchase_uncertainty_cannot_fall_through_to_new_spending(monkeypatch,change):
    runtime,_,entry,_,db,_,_,_=registered_purchase(monkeypatch)
    if change=='void':db.data['支出明細'][0][12]='void'
    if change=='already_linked':
        row=deepcopy(db.data['取込データ'][0]);row[0]='receipt:another-source';row[2]='receipt';db.data['取込データ'].append(row)
    if change=='ambiguous':
        row=deepcopy(db.data['取込データ'][0]);row[0]='aupay:second';db.data['取込データ'].append(row)
    before=deepcopy(db.data)
    with pytest.raises(StateError):runtime.register(entry['request_id'])
    assert db.data==before and db.writes==[]


@pytest.mark.parametrize('change',['purchase','source','parent','UI_reply'])
def test_registered_link_checks_owner_source_and_UI_after_each_side_effect(monkeypatch,change):
    runtime,_,entry,service,db,_,_,parent=registered_purchase(monkeypatch)
    if change=='purchase':
        write=runtime.review.writing
        def changed(*args):
            result=write(*args);db.data['支出明細'][0][4]+=1;return result
        monkeypatch.setattr(runtime.review,'writing',changed)
    elif change=='source':
        verify=service.shared_sources.verify
        def changed(*args,**kw):
            result=verify(*args,**kw)
            if db.writes:result=deepcopy(result);result['source']['version']='999'
            return result
        monkeypatch.setattr(service.shared_sources,'verify',changed)
    elif change=='parent':
        write=runtime.review.writing
        def changed(*args):
            result=write(*args);parent.fail('receipts');return result
        monkeypatch.setattr(runtime.review,'writing',changed)
    else:
        finish=runtime.review.finish
        def changed(*args):finish(*args);raise TimeoutError()
        monkeypatch.setattr(runtime.review,'finish',changed)
    with pytest.raises((StateError,TimeoutError)):runtime.register(entry['request_id'])
    assert len(db.writes)==dict(purchase=0,source=1,parent=0,UI_reply=2)[change]
    before=deepcopy(db.data);writes=deepcopy(db.writes);root=runtime.owner.store.transport.read()
    with pytest.raises(StateError):runtime.register(entry['request_id'])
    assert db.data==before and db.writes==writes and root==runtime.owner.store.transport.read()


def test_native_unprinted_quantities_are_retained_in_zero_expense_registered_link(monkeypatch):
    runtime,_,entry,service,db,_,_,_=registered_purchase(monkeypatch,native_unprinted_quantities=True)
    old=deepcopy(db.data['支出明細'])
    result=runtime.register(entry['request_id'])
    assert result['state']=='記帳済み' and result['financial_write_count']==2
    assert db.data['支出明細']==old and len(db.writes)==2
    intent=runtime.owner.read()['requests'][entry['request_id']]['posting']
    plan=intent['plan']['native_plan']['purchase_link']
    assert plan['native_pdf_purchase']is True and all(i['quantity']is None for i in plan['parsed']['items'])
    assert all(i.get('quantity')is None for i in intent['plan']['native_snapshot']['items'])


@pytest.mark.parametrize('change',['no_purchase','not_pdf','not_unit','not_page_uri'])
def test_native_quantity_model_cannot_grant_new_expense_fallback(monkeypatch,change):
    runtime,_,_,_,db,_,_,_=registered_purchase(monkeypatch)
    from app.receipt_plan.models import ReceiptResult
    parsed=ReceiptResult(date=db.data['支出明細'][0][1],merchant=db.data['支出明細'][0][2],total=400,payment_method='au PAY',
        items=[dict(name='Synthetic product',quantity=None,amount=400,major_category='食費',minor_category='食料品')])
    source=dict(source_id='pdf-receipt-'+'a'*64,version='1',sha256='b'*64,mime_type='application/pdf',classification='normal',transaction_kind='purchase')
    uri='https://drive.google.com/file/d/approved-pdf-source/view#page=1'
    if change=='no_purchase':db.data['支出明細']=[];db.data['取込データ']=[]
    if change=='not_pdf':source['mime_type']='image/png'
    if change=='not_unit':source['source_id']='ordinary-source-id'
    if change=='not_page_uri':uri='https://drive.google.com/file/d/approved-pdf-source/view'
    with pytest.raises(StateError):runtime.writer.prepare(parsed,source,uri,receipt_uri=uri,pdf_purchase_only=True)
    assert db.writes==[]


def test_clearing_known_quantities_is_still_a_normal_validation_hold(monkeypatch):
    runtime,_,entry,service,db,_,_,_=registered_purchase(monkeypatch,blank_quantities=True)
    registry=deepcopy(service.store.load());before=deepcopy(db.data)
    result=runtime.register(entry['request_id'])
    assert result['state']=='保留' and result['issues'] and result['financial_write_count']==0
    assert db.data==before and service.store.load()==registry and db.writes==[]


@pytest.mark.parametrize('payment',['','Smart Code','PayPay'])
def test_registered_pdf_optional_payment_preserves_existing_spending_and_result(monkeypatch,payment):
    runtime,_,entry,_,db,_,ai,_=registered_purchase(monkeypatch,payment=payment)
    old=deepcopy(db.data['支出明細'])
    result=runtime.register(entry['request_id'])
    assert result['state']=='記帳済み' and result['financial_write_count']==2
    assert db.data['支出明細']==old and len(db.writes)==2 and ai.analyze_receipt.call_count==0
    assert runtime.review.read(entry['request_id'])['row'][7]=='記帳済み'
