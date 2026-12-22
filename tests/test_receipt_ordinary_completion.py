"""Real ordinary registration/writer/Script, then completion-only memory IO."""
import base64,json
from copy import deepcopy
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import Mock
import pytest
from app import receipt_posted_completion as c
from app.page_receipt_model import digest
from app.drive_run_state import StateBinding,StateError
from app.production_ledger import ProductionLedger,_encode
from test_receipt_reimport_production import MemoryTransport
from test_receipt_purchase_link import ready
from test_receipt_pdf_posting import financial


def fixture(monkeypatch,registered=True,multiple_items=False,item_count=None):
    runtime,ai,port,db,source,raw,expense,payment=ready(monkeypatch,mismatch=registered)
    if multiple_items:
        assert registered is False
        from app.models import ReceiptItem
        parsed=ai.analyze_receipt.return_value
        ai.analyze_receipt.return_value=parsed.model_copy(update=dict(total=300,items=[
            ReceiptItem(name='Synthetic first item',amount=100,major_category='食費',minor_category='食品'),
            ReceiptItem(name='Synthetic second item',amount=200,major_category='食費',minor_category='食品')]))
    if item_count is not None:
        assert registered is False and multiple_items is False
        from app.models import ReceiptItem
        parsed=ai.analyze_receipt.return_value
        ai.analyze_receipt.return_value=parsed.model_copy(update=dict(total=100*item_count,items=[
            ReceiptItem(name='Synthetic product '+str(i+1),amount=100,major_category='食費',minor_category='食品')
            for i in range(item_count)]))
    authority=runtime.writer.authority;initial=deepcopy(authority.ledger.value)
    initial['generation']=0;initial['sources']['receipts'].update(phase='ready',attempt='',error='')
    binding=authority.ledger.binding;parent=MemoryTransport(_encode(initial));ledger=ProductionLedger(parent,binding)
    ledger.begin('receipts',authority.attempt);authority.ledger=ledger
    operations=[];append=db.append_raw
    def append_record(title,rows):
        answer=append(title,rows);operations.append((title,deepcopy(rows)));return answer
    db.append_raw=append_record
    def fin():
        value=financial(SimpleNamespace(data={},writes=operations),db)
        value['metadata']['sheets'].append(dict(properties=dict(title='Retained auxiliary',sheetId=99999,gridProperties=dict(rowCount=7,columnCount=3))))
        value['financial_metadata_sha256']=digest(value['metadata']);return value
    if registered:
        assert runtime.process_bytes(raw,source['mime_type'],source['source_id'])['status']=='needs_review'
        entry=port.lookup_source(source['source_id'],source['sha256'])
        port.register_case(entry,items={0:['Synthetic item',1,100,'食費','食品','商品','指定なし','採用',False]})
        before=fin();runtime.register(entry['request_id']);rid=entry['request_id']
    else:
        before=fin();runtime.process_bytes(raw,source['mime_type'],source['source_id']);rid=None
    ledger.fail('receipts');native=runtime.owner.store
    def observe():
        f=fin();ui=port.read(rid)if rid else dict(cases=port.state['cases'],requests=port.state['requests'])
        return dict(financial=f,financial_sha256=f['financial_sha256'],financial_metadata_sha256=f['financial_metadata_sha256'],
            registry_sha256='c'*64,ui_sha256=digest(ui),parent_sha256=sha256(parent.read()).hexdigest(),source_binding_digest='d'*64)
    seen=observe();record=dict(schema=c.ORDINARY,failed_run=123,failed_sha='a'*40,parent_attempt=authority.attempt,
        initial_parent_exact_b64=base64.b64encode(_encode(initial)).decode(),source_id=source['source_id'],request_id=rid,
        native_sha256=sha256(native.payload).hexdigest(),native_logical_sha256=digest(native.value),manifest_digest=digest(native.value['manifest']),
        review_binding_digest='b'*64,before_financial_sha256=before['financial_sha256'],before_financial_metadata_sha256=before['financial_metadata_sha256'],
        effect_evidence_sha256='e'*64,history_present=c.HISTORY in native.value,**{k:seen[k]for k in c.HASHES if k!='native_sha256'})
    record['evidence_reference']=digest(record)
    return dict(record=record,native=native,parent=parent,binding=binding,port=port,db=db,readers=db,observe=observe,guard=Mock(),apply=True,
        operator=dict(run_id=456,sha='b'*40,attempt=1)),runtime,ai,db,operations


@pytest.mark.parametrize('registered',[True,False])
def test_completed_ordinary_effect_only_archives_and_releases_parent(monkeypatch,registered):
    k,runtime,ai,db,operations=fixture(monkeypatch,registered);old=deepcopy(k['native'].value);writes=deepcopy(operations)
    calls=list(runtime.review.calls);raw=k['parent'].read();root=k['native'].payload
    assert c.reconcile_ordinary(**dict(k,apply=False))['mode']=='preview_completed_ordinary'
    assert k['native'].payload==root and k['parent'].read()==raw
    answer=c.reconcile_ordinary(**k)
    assert answer['financial_write_requests']==answer['owner_finish_requests']==0 and answer['already_posted_rows']==2
    assert operations==writes and runtime.review.calls.count('finish')==calls.count('finish')
    changed=deepcopy(k['native'].value);changed.pop(c.HISTORY);assert changed==old
    assert json.loads(k['parent'].read())['sources']['receipts']['phase']=='ready'
    root=k['native'].payload;raw=k['parent'].read()
    answer=c.reconcile_ordinary(**k)
    assert answer['parent_write_requests']==answer['native_archive_write_requests']==0
    assert k['native'].payload==root and k['parent'].read()==raw and operations==writes
    from app.receipt_storage import encode_root
    from app.receipt_reimport_production import ReimportStore,encoded
    retained=k['native'];key=k['record']['evidence_reference']
    for change in ('unknown_attribute','boolean_instead_of_integer'):
        changed=deepcopy(retained.value)
        if change=='unknown_attribute':changed[c.HISTORY][key]['unexpected']=True
        else:changed[c.HISTORY][key]['financial_write_requests']=False
        transport=MemoryTransport(encoded(encode_root(changed)));transport.binding=retained.transport.binding
        k['native']=ReimportStore(transport,retained.expected_digest,retained.spreadsheet_id)
        with pytest.raises(StateError):c.reconcile_ordinary(**k)
        assert transport.writes==0 and k['parent'].read()==raw and operations==writes


@pytest.mark.parametrize('item_count',[41,42,100])
def test_large_already_posted_receipt_can_complete_parent_without_reposting_any_item(monkeypatch,item_count):
    k,runtime,ai,db,operations=fixture(monkeypatch,registered=False,item_count=item_count)
    rows=deepcopy(db.rows);writes=deepcopy(operations);calls=deepcopy(runtime.review.calls)
    before_ai=ai.analyze_receipt.call_count
    preview=c.reconcile_ordinary(**dict(k,apply=False))
    assert preview['already_posted_rows']==item_count+2 and preview['financial_write_requests']==0
    done=c.reconcile_ordinary(**k)
    assert done['already_posted_rows']==item_count+2 and done['financial_write_requests']==done['owner_finish_requests']==0
    assert done['parent_write_requests']==1
    again=c.reconcile_ordinary(**k)
    assert again['parent_write_requests']==again['native_archive_write_requests']==0
    assert db.rows==rows and operations==writes and runtime.review.calls==calls
    assert ai.analyze_receipt.call_count==before_ai


@pytest.mark.parametrize('fault',['missing_item','changed_amount'])
def test_large_receipt_incomplete_or_changed_financial_effect_keeps_parent_and_original_journal(monkeypatch,fault):
    k,runtime,ai,db,operations=fixture(monkeypatch,registered=False,item_count=100)
    if fault=='missing_item':db.rows['支出明細'].pop()
    else:db.rows['支出明細'][-1][4]+=1
    before=deepcopy((db.rows,operations,runtime.review.calls));native=k['native'].payload;parent=k['parent'].read()
    with pytest.raises(StateError):c.reconcile_ordinary(**k)
    assert (db.rows,operations,runtime.review.calls)==before
    assert k['native'].payload==native and k['parent'].read()==parent


def test_unknown_or_partial_ordinary_effect_never_releases_or_replays(monkeypatch):
    k,runtime,ai,db,operations=fixture(monkeypatch);original=k['observe'];record=deepcopy(k['record'])
    native=k['native'];transport=native.transport;root_value=deepcopy(native.value);root_payload=native.payload
    parent_payload=k['parent'].read();rows=deepcopy(db.rows)
    for change in ('partial','ui','source','registry','parent','unresolved','record','metadata'):
        native.transport=transport;transport.payload=native.payload=root_payload;native.value=deepcopy(root_value)
        k['parent'].payload=parent_payload;db.rows=deepcopy(rows);k['record']=deepcopy(record);k['observe']=original
        if change=='partial':db.rows['レシート'].pop()
        elif change in {'ui','source','registry'}:
            field={'ui':'ui_sha256','source':'source_binding_digest','registry':'registry_sha256'}[change]
            def observe():
                value=original();value[field]='f'*64;return value
            k['observe']=observe
        elif change=='parent':k['parent'].payload+=b' '
        elif change=='unresolved':
            value=deepcopy(native.value);other=next(rid for rid in value['receipt_hosted_v1']['requests']if rid!=record['request_id']);value['receipt_hosted_v1']['requests'][other]['state']='started'
            native.save(value);k['record'].update(native_sha256=sha256(native.payload).hexdigest(),native_logical_sha256=digest(native.value))
            k['record']['evidence_reference']=digest({a:b for a,b in k['record'].items()if a!='evidence_reference'})
        elif change=='metadata':
            def observe():
                value=original();value['financial']['metadata']['sheets'][-1]['properties']['gridProperties']['rowCount']+=1
                value['financial_metadata_sha256']=value['financial']['financial_metadata_sha256']=digest(value['financial']['metadata']);return value
            k['observe']=observe;k['record']['financial_metadata_sha256']=observe()['financial_metadata_sha256']
            k['record']['evidence_reference']=digest({a:b for a,b in k['record'].items()if a!='evidence_reference'})
        else:k['record']['failed_run']+=1
        root=native.payload;raw=k['parent'].read();writes=deepcopy(operations);finishes=runtime.review.calls.count('finish')
        counts=(transport.writes,k['parent'].writes)
        with pytest.raises((StateError,AssertionError,ValueError)):c.reconcile_ordinary(**k)
        assert native.payload==root and k['parent'].read()==raw and operations==writes and runtime.review.calls.count('finish')==finishes,change
        assert counts==(transport.writes,k['parent'].writes),change


@pytest.mark.parametrize('tamper',[None,'first_expense','second_expense'])
def test_multi_item_ordinary_completion_checks_every_expense_without_replaying(monkeypatch,tamper):
    k,runtime,ai,db,operations=fixture(monkeypatch,registered=False,multiple_items=True)
    item=k['native'].value['receipt_hosted_v1']['records'][k['record']['source_id']]
    expenses=[row for title,row in item['native_plan']['rows']if title=='支出明細']
    assert len(expenses)==2 and len(item['native_plan']['rows'])==4
    if tamper:
        wanted=expenses[0 if tamper=='first_expense'else 1][0]
        row,=[row for row in db.rows['支出明細']if row[0]==wanted];row[4]+=1
        seen=k['observe']();k['record'].update({key:seen[key]for key in c.HASHES if key!='native_sha256'})
        k['record']['evidence_reference']=digest({key:value for key,value in k['record'].items()if key!='evidence_reference'})
    root=k['native'].payload;parent=k['parent'].read();writes=deepcopy(operations);calls=list(runtime.review.calls);ai_calls=ai.analyze_receipt.call_count
    if tamper:
        with pytest.raises(StateError):c.reconcile_ordinary(**k)
        assert k['native'].payload==root and k['parent'].read()==parent
    else:
        assert c.reconcile_ordinary(**dict(k,apply=False))['already_posted_rows']==4
        assert k['native'].payload==root and k['parent'].read()==parent
        answer=c.reconcile_ordinary(**k)
        assert answer['already_posted_rows']==4 and answer['financial_write_requests']==answer['owner_finish_requests']==0
        assert json.loads(k['parent'].read())['sources']['receipts']['phase']=='ready'
    assert operations==writes and runtime.review.calls==calls and ai.analyze_receipt.call_count==ai_calls


@pytest.mark.parametrize('after',[False,True])
def test_unknown_parent_response_reuses_archive_without_any_financial_replay(monkeypatch,after):
    k,runtime,ai,db,operations=fixture(monkeypatch);writes=deepcopy(operations);write=k['parent'].write
    def lose(raw):
        if after:write(raw)
        raise TimeoutError('Synthetic parent delivery unknown')
    k['parent'].write=lose
    with pytest.raises(TimeoutError):c.reconcile_ordinary(**k)
    root=k['native'].payload;k['parent'].write=write
    answer=c.reconcile_ordinary(**k)
    assert answer['native_archive_write_requests']==0 and answer['parent_write_requests']==(0 if after else 1)
    assert k['native'].payload==root and operations==writes


@pytest.mark.parametrize('registered',[True,False])
def test_actual_environment_port_and_source_readers_reach_readonly_completion(monkeypatch,registered):
    from app import receipt_parent_recovery as route,receipt_confirmation_production as context,receipt_purpose_owner as purpose
    from app import receipt_hosted_review as review,google_clients,drive_run_state,aupay_card_window_preview,receipt_source_identity as identity
    from app import receipt_review_column_cutover as columns
    from test_receipt_purchase_link import actual_open_review
    from test_receipt_hosted_connection import hosted
    k,runtime,ai,db,operations=fixture(monkeypatch,registered);native=k['native'];bridge=runtime.review;record=k['record']
    source=native.value['receipt_hosted_v1']['records'][record['source_id']]['source'];baseline=identity.lookup(native.value,source)
    binding=dict(bridge.status()['binding'],deployment_id='synthetic-deployment-id')
    def post(url,**kwargs):
        call=kwargs['json'];function=call['function'];parameters=call['parameters']
        if function=='receiptHostedBackend':answer=bridge.call(hosted(**parameters[0]))
        elif function=='receiptHostedNormalScopeStatus':answer=bridge.call(dict(action='normal_scope_status'))
        else:
            assert function=='receiptReviewRegistrationStatus';answer=bridge.call(dict(action='registration_status',request_id=parameters[0],verify_source=parameters[1]))
        return SimpleNamespace(status_code=200,json=lambda:dict(done=True,response={'@type':'type.googleapis.com/google.apps.script.v1.ExecutionResponse','result':answer}))
    session=SimpleNamespace(post=post,get=lambda *_a,**_kw:SimpleNamespace(status_code=200,json=lambda:deepcopy(baseline['owner'])))
    unbound=review.OwnerReviewPort(session,binding['script_id'],binding['deployment_id']);assert not hasattr(unbound,'binding')
    monkeypatch.setattr(review,'_open_port',lambda *_:(unbound,binding));monkeypatch.setattr(review,'open_review',actual_open_review)
    catalog=dict(valueRanges=[dict(values=deepcopy(bridge.state['cases'])),dict(values=deepcopy(bridge.state['requests'])),{}])
    monkeypatch.setattr(review,'open_registration_observer',lambda *_:SimpleNamespace(catalog=lambda:deepcopy(catalog)))
    monkeypatch.setattr(columns,'read_grid',lambda *_:({},[]))
    seen=k['observe']();registry={'synthetic':'retained'}
    monkeypatch.setattr(route,'financial_observation',lambda *_a,**_kw:deepcopy(seen['financial']))
    monkeypatch.setattr(purpose,'open_services',lambda *_a,**_kw:SimpleNamespace(_get=lambda name:SimpleNamespace(store=SimpleNamespace(load=lambda:deepcopy(registry)))))
    settings=SimpleNamespace(spreadsheet_id=native.spreadsheet_id,receipt_drive_folder_id=binding['folder_id'])
    monkeypatch.setattr(context,'open_context',lambda *_:(settings,native,db,Mock()))
    reader=Mock();reader.files().get().execute.side_effect=lambda **kw:deepcopy(baseline['service_account'])
    monkeypatch.setattr(google_clients,'read_only_drive_service',lambda:reader);monkeypatch.setattr(google_clients,'read_only_sheets_service',Mock())
    forbidden=Mock(side_effect=AssertionError('Preview cannot create a writable client'));monkeypatch.setattr(google_clients,'drive_service',forbidden)
    monkeypatch.setattr(drive_run_state,'DriveStateTransport',lambda *_:k['parent']);monkeypatch.setattr(aupay_card_window_preview,'GitHub',Mock());monkeypatch.setattr(route,'execution_guard',Mock())
    def get(**kwargs):return SimpleNamespace(execute=lambda **_kw:dict(values=db.sheet_rows(kwargs['range'],render=kwargs['valueRenderOption'])))
    db.sid=native.spreadsheet_id
    db.svc=SimpleNamespace(spreadsheets=lambda:SimpleNamespace(values=lambda:SimpleNamespace(get=get)))
    db._execute_sheet_read=lambda request:request().execute(num_retries=0)
    record.update(review_binding_digest=digest(binding),registry_sha256=digest(registry),ui_sha256=digest(dict(book={},grid=[],catalog=catalog)),
        source_binding_digest=digest(identity.verify(baseline,[baseline['owner']]*2,[baseline['service_account']]*2)))
    record['evidence_reference']=digest({a:b for a,b in record.items()if a!='evidence_reference'})
    env=dict(MANUAL_SCOPE='receipt_confirmation',MANUAL_MODE='preview',GITHUB_RUN_ID='456',GITHUB_SHA='b'*40,
        KAKEIBO_STATE_FOLDER_ID=k['binding'].folder_id,KAKEIBO_RUN_LEDGER_FILE_ID=k['binding'].file_id,
        GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(dict(receipt_parent_reconciliation=record)))
    root=native.payload;parent=k['parent'].read();writes=deepcopy(operations)
    answer=c.run_from_environment(env,apply=False)
    assert answer['mode']=='preview_completed_ordinary'and unbound.binding==binding
    assert native.payload==root and k['parent'].read()==parent and operations==writes
    forbidden.assert_not_called()
