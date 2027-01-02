"""Existing materializer planning and typed intent, all synthetic/isolated."""
from copy import deepcopy
from hashlib import sha256
import json,time
from types import SimpleNamespace

import pytest

from app import receipt_pdf_posting as posting
from app.drive_run_state import StateError
from app.page_receipt_model import digest
from app.receipt_hosted_review import OwnerReviewPort
from app.receipt_purpose_owner import make_pdf_case
from test_shared_original_script_boundary import rig as shared_rig
from test_receipt_column_layout import ColumnScriptReview
from test_receipt_hosted_connection import hosted
from test_receipt_pdf_review import PDF_RAW


def prepared(monkeypatch,count=38,*,edits=None,recovery=False,numeric=False,validate_registration=None):
    runtime,transport,ai,old,accounting,args,parent,service,_,db,meta,flags=shared_rig(monkeypatch,'pdf_accounting',item_count=count,classification='normal')
    service.read_categories=db.categories
    uid=next(uid for r in service.store.load()['pages'].values() for uid in r['units'])
    entry=make_pdf_case(service,'pdf_accounting',uid)
    bridge=ColumnScriptReview();bridge.state['config']=old.state['config'];bridge.bootstrap_transport=transport;bridge.flags=flags
    config=json.loads(bridge.state['properties']['RECEIPT_REVIEW_CONFIG_JSON']);config.update(old.state['config'])
    bridge.state['properties']['RECEIPT_REVIEW_CONFIG_JSON']=json.dumps(config)
    bridge.state['properties']['RECEIPT_REVIEW_SHARED_SOURCES_JSON']=old.state['properties']['RECEIPT_REVIEW_SHARED_SOURCES_JSON']
    monkeypatch.setattr('test_receipt_column_layout.RAW',PDF_RAW)
    runtime.review=bridge
    if recovery=='storage':
        from app import receipt_storage as storage
        from app.receipt_hosted import ReceiptOwner
        from app.receipt_reimport_production import ReimportStore,encoded
        old=runtime.owner.store;root=deepcopy(old.value);root[storage.MARKER]=dict(schema=storage.SCHEMA)
        old.transport.payload=encoded(storage.encode_root(root))
        runtime.owner=ReceiptOwner(ReimportStore(old.transport,old.expected_digest,old.spreadsheet_id))
    runtime.stage_native(entry)
    values,items=edits(entry) if edits else ({},{})
    requested=dict(action='原本と全商品を確認',amount=count*100);requested.update(values)
    if recovery:
        from test_receipt_source_restoration import recover_fixture
        def recover():
            return recover_fixture(runtime,bridge,entry,service,metadata=meta,flags=flags,
                register=lambda:bridge.register_case(entry,requested,items),separate=recovery=='separate',numeric=numeric,
                fault='lost' if recovery=='delivered' else None)
        if recovery=='delivered':
            from test_receipt_source_delivered_completion import completion_for,historical_completed
            with pytest.raises(TimeoutError):recover()
            record=bridge.restoration_record;c=completion_for(runtime.owner.store,bridge,record)
            historical_completed(runtime.owner.store,record,c)
        else:recover()
    else:bridge.register_case(entry,requested,items)
    # Synthetic Sheets has no calculation engine. Retain actual formula cells;
    # supply their deterministic values, never claim a live Google result.
    from app import receipt_review_layout as layout
    col=bridge.state['column_grid'][0].index(entry['case_id'])
    for logical,value in ((4,requested['amount']),(5,0)):
        index=next(i for i,(_,key) in enumerate(layout.fields()) if key==logical)
        bridge.state['column_grid'][index][col]=value
    class Session:
        def post(self,url,**kwargs):
            function=kwargs['json']['function'];assert kwargs['allow_redirects'] is False
            command=kwargs['json']['parameters'][0]
            if function=='receiptHostedBackend':answer=bridge.call(hosted(**command))
            else:
                assert function=='receiptHostedPostValidated'
                answer=bridge.call(dict(action='manual_post',command=command))
            return SimpleNamespace(status_code=200,json=lambda:dict(done=True,response={
                '@type':'type.googleapis.com/google.apps.script.v1.ExecutionResponse','result':answer}))
    binding=bridge.status()['binding'];port=OwnerReviewPort(Session(),binding['script_id'],'synthetic-deployment-id')
    port.binding=dict(binding,deployment_id=port.deployment_id);runtime.review=port
    if validate_registration is None:
        runtime.register(entry['request_id'])
    else:
        validate_registration(runtime, entry, parent)
    service.store.io.config=dict(file_id='synthetic-native-pdf-registry',folder_id='synthetic-private-folder',
        inbox_id='historical-pdf-inbox',processed_id='historical-pdf-processed',owner_digest=digest(runtime.review.binding['owner_email']))
    bundle=posting.prepare(runtime,entry,db=db,observe_financial=lambda:financial(db,accounting))
    native=runtime.owner.store;rid=entry['request_id'];row=runtime.review.read(rid)['row']
    scope=dict(schema=posting.SCHEMA,native_file_id=native.transport.binding.file_id,spreadsheet_id=native.spreadsheet_id,
        entry=entry,request=deepcopy(native.value['receipt_hosted_v1']['requests'][rid]),row=row,effect=posting.effect(bundle['native_plan']),
        registry_binding_digest=digest(service.store.io.config),source_binding_digest=service.shared_sources.expected_digest,
        review_binding_digest=digest(runtime.review.binding),
        approval_reference='Synthetic one-Unit financial approval',
        not_before=int(time.time())-10,expires_at=int(time.time())+3600)
    return runtime,bridge,entry,service,db,accounting,ai,parent,bundle,scope


def financial(db,accounting):
    from app.sheets import HEADERS
    from app.receipt_parent_recovery import TABLES
    # Model the existing INSERT_ROWS writer, including API range partition
    # changes at the 49,000-cell boundary; never assume fixed grid metadata.
    counts={title:1884+sum(len(rows) for table,rows in db.writes if table==title) for title in TABLES}
    meta=dict(spreadsheetId='synthetic-sheet',sheets=[dict(properties=dict(title=title,sheetId=i,
        gridProperties=dict(rowCount=counts[title],columnCount=26))) for i,title in enumerate(sorted(TABLES))])
    values={}
    for render in ('FORMULA','UNFORMATTED_VALUE'):
        values[render]=[]
        for title in sorted(TABLES):
            rows=deepcopy([HEADERS.get(title,['Synthetic retained header'])]+
                (db.data.get(title,[]) if title in db.data else accounting.rows.get(title,[])[1:]))
            for start in range(1,counts[title]+1,1884):
                end=min(start+1883,counts[title]);part=dict(range=f"'{title}'!A{start}:Z{end}",majorDimension='ROWS')
                if rows[start-1:end]:part['values']=rows[start-1:end]
                values[render].append(part)
    return dict(values=values,metadata=meta,financial_sha256=digest(values),financial_metadata_sha256=digest(meta))


def test_current_native_plan_uses_unit_ledger_identity_all38_rows_and_never_writes(monkeypatch):
    runtime,bridge,entry,service,db,accounting,ai,parent,bundle,scope=prepared(monkeypatch)
    before=deepcopy((runtime.owner.store.value,service.store.load(),db.data,parent.value,bridge.state))
    again=posting.prepare(runtime,entry,db=db,observe_financial=lambda:financial(db,accounting))
    assert again==bundle and scope['effect']['receipt_count']==scope['effect']['import_count']==1
    assert scope['effect']['expense_rows']==38 and scope['effect']['total']==3800
    assert posting.validate_plan(scope)==scope
    assert posting.configuration(dict(GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(dict(review_pdf_posting=posting.pack_plan(scope)))))==scope
    posting.preflight(runtime.owner.store,scope)
    assert (runtime.owner.store.value,service.store.load(),db.data,parent.value,bridge.state)==before
    assert bridge.calls.count('claim')==1 and not db.writes and accounting.calls==ai.analyze_receipt.call_count==0


@pytest.mark.parametrize('change',['uuid','native_ref','row','budget','kind','expiry'])
def test_changed_scope_never_becomes_a_financial_plan(monkeypatch,change):
    runtime,bridge,entry,service,db,accounting,ai,parent,bundle,scope=prepared(monkeypatch,1)
    candidate=deepcopy(scope)
    if change=='uuid':candidate['entry']['request_id']='00000000-0000-4000-8000-000000000000'
    elif change=='native_ref':candidate['request']['native_ref']['snapshot_digest']='0'*64
    elif change=='row':candidate['row'][6]='0'*64
    elif change=='budget':
        from app.receipt_review_layout import MAX_ITEMS
        candidate['effect']['expense_rows']=MAX_ITEMS+1
    elif change=='kind':candidate['entry']['kind']='pdf_metadata'
    else:candidate['expires_at']=candidate['not_before']+86401
    with pytest.raises((StateError,KeyError)):posting.validate_plan(candidate)
    assert not db.writes


def financial_args(monkeypatch,count=38,*,edits=None,recovery=False,numeric=False,validate_registration=None):
    from app.receipt_hosted_writer import ProductionReceiptAuthority
    from app.pdf_intake_runner import PageIntake
    values=prepared(monkeypatch,count,edits=edits,recovery=recovery,numeric=numeric,
                    validate_registration=validate_registration);runtime,bridge,entry,service,db,accounting,ai,parent,bundle,scope=values
    env=dict(runtime.writer.authority.env,GITHUB_EVENT_NAME='workflow_dispatch',GITHUB_RUN_ATTEMPT='1',
        GITHUB_ACTOR='tmoriuchi1401-source',GITHUB_TRIGGERING_ACTOR='tmoriuchi1401-source',
        MANUAL_SCOPE='drive_receipts',MANUAL_MODE='apply')
    authority=ProductionReceiptAuthority(env,parent)
    def forbidden(*_):pytest.fail('no source bytes, AI or legacy proof issuer')
    runner=PageIntake(service.store,forbidden,db,None,forbidden,unit_limit=1)
    args=dict(db=db,authority=authority,runner=runner,observe_financial=lambda:financial(db,accounting),apply=True)
    return values,args


@pytest.mark.parametrize('outcome',['financial-drift','complete','before-append',1,2,3])
def test_targeted_validation_preview_and_writer_keep_same_uuid_and_1096_plan(monkeypatch,capsys,outcome):
    from app import receipt_pending_only as only
    from app.pdf_intake_registry import RegistryStore
    from app.pdf_intake_runner import exact_readback
    from app.receipt_hosted_writer import ProductionReceiptAuthority, ReviewOnlyReceiptAuthority
    from app.receipt_reimport_production import ReimportStore
    from unittest.mock import Mock
    from test_receipt_pending_only import env
    from test_receipt_pdf_review import pdf_rig

    monkeypatch.setattr('test_receipt_pdf_review.pdf_rig',
                        lambda kind, **_: pdf_rig(kind, amounts=(469, 546)))
    monkeypatch.setattr(ReviewOnlyReceiptAuthority, '_execution_boundary', lambda _: None)
    monkeypatch.setattr('socket.socket.connect',Mock(side_effect=AssertionError('offline PDF posting fixture')))
    writer_env={}

    def edits(entry):
        cells = json.loads(entry['native_snapshot_json'])['items_view']['cells']
        items = {i: cells[i*9:i*9+9] for i in range(2)}
        for item in items.values():
            item[3:5] = ['食費', '食料品']
        return dict(amount=1096, memo='原本の外税：税抜1015円／税率8%／税額81円／税込1096円'), items

    def validate_registration(runtime, entry, parent):
        writer_env.update(runtime.writer.authority.env)
        parent.complete('receipts', dict(written=0), 0)
        rid = entry['request_id']
        store = runtime.owner.store
        target = dict(request_id=rid, entry_digest=digest(entry), native_before_sha256=sha256(store.payload).hexdigest(),
                      snapshot_digest=runtime.review.read(rid)['row'][6])
        request = dict(env(), GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps({only.PDF_TARGET:target}),
                       RECEIPT_REVIEW_ONLY_PARENT_SHA256=sha256(parent.payload).hexdigest())
        runtime.writer.authority = ReviewOnlyReceiptAuthority(request, parent)
        runtime.legacy_migration = False
        result = only.validate_target(runtime, runtime.owner.read(), target)
        assert result['review'] == 1 and result['needs_review'] == result['written'] == 0, runtime.owner.read()['requests'][rid]['result']['issues']

    values, args = financial_args(monkeypatch, 2, edits=edits, validate_registration=validate_registration)
    runtime, bridge, entry, service, db, accounting, ai, parent, bundle, scope = values
    request = dict(env(), MANUAL_MODE='preview', GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(
        dict(review_pdf_posting=posting.pack_plan(scope))),
        RECEIPT_REVIEW_ONLY_PARENT_SHA256=sha256(parent.payload).hexdigest())
    before = deepcopy((runtime.owner.store.payload, bridge.state, service.store.load(), db.data, parent.payload))
    options = dict(args, authority=ReviewOnlyReceiptAuthority(request, parent), apply=False)
    if outcome=='financial-drift':
        inspected = False
        inspect = runtime.review.post_validated
        observe = options['observe_financial']

        def observe_inspect(*args):
            nonlocal inspected
            result = inspect(*args)
            inspected = True
            return result

        def changed_financial():
            value = observe()
            if inspected:
                value['metadata']['properties'] = {'title':'synthetic concurrent ledger change'}
                value['financial_metadata_sha256'] = digest(value['metadata'])
            return value

        monkeypatch.setattr(runtime.review,'post_validated',observe_inspect)
        options['observe_financial'] = changed_financial
        with pytest.raises(StateError,match='receipt_pdf_posting_changed'):
            posting.post(runtime,scope,**options)
        assert inspected and posting.PREVIEW_TRACE not in capsys.readouterr().err
    else:
        preview = posting.post(runtime,scope,**options)
        assert preview['written'] == 0
        trace, = [line.removeprefix(posting.PREVIEW_TRACE) for line in capsys.readouterr().err.splitlines()
                  if line.startswith(posting.PREVIEW_TRACE)]
        assert json.loads(trace) == dict(scope_digest=digest(scope),financial_write_count=0,**scope['effect'])
    assert scope['row'][0] == entry['request_id']
    assert {key:scope['effect'][key] for key in ('receipt_count','expense_rows','import_count','total')} == dict(
        receipt_count=1, expense_rows=3, import_count=1, total=1096)
    assert [row[4] for row in bundle['native_plan']['operations'][1]['rows']] == [469, 546, 81]
    assert (runtime.owner.store.payload, bridge.state, service.store.load(), db.data, parent.payload) == before
    assert bridge.calls.count('claim') == bridge.calls.count('finish') == 1
    assert accounting.calls == ai.analyze_receipt.call_count == len(db.writes) == 0
    if outcome=='financial-drift':
        return

    # Preview and the later, separately scoped write use the same frozen entry and effect.
    attempt='e'*32
    parent.begin('receipts',attempt)
    apply_env=dict(writer_env,GITHUB_EVENT_NAME='workflow_dispatch',GITHUB_RUN_ATTEMPT='1',
                   GITHUB_ACTOR='tmoriuchi1401-source',GITHUB_TRIGGERING_ACTOR='tmoriuchi1401-source',
                   MANUAL_SCOPE='drive_receipts',MANUAL_MODE='apply',RECEIPT_PARENT_ATTEMPT=attempt,
                   GOOGLE_RECEIPT_OWNER_TOKEN_JSON=request['GOOGLE_RECEIPT_OWNER_TOKEN_JSON'])
    apply_env.pop('RECEIPT_REVIEW_ONLY_PARENT_SHA256',None)
    write=dict(args,authority=ProductionReceiptAuthority(apply_env,parent),apply=True)
    rid=entry['request_id']
    key,uid=bundle['page_key'],bundle['unit_id']

    def hosted_readback():
        store=runtime.owner.store
        return ReimportStore(store.transport,store.expected_digest,store.spreadsheet_id).value['receipt_hosted_v1']

    def registry_readback():
        return RegistryStore(service.store.io,service.store.anchor).load()

    if outcome=='complete':
        assert posting.post(runtime,scope,**write)['written']==1
        request_record=hosted_readback()['requests'][rid]
        assert request_record['posting']['phase']=='complete' and request_record['posting']['readback']['exact_readback'] is True
        assert request_record['posting']['result']['financial_write_count']==5
        assert request_record['result']==scope['request']['result']
        assert bridge.read(rid)['row'][7]=='記帳済み'
        delivered_ops=3
    else:
        if outcome=='before-append':
            monkeypatch.setattr(db,'append_raw',Mock(side_effect=TimeoutError('synthetic before delivery')))
            delivered_ops=0
        else:
            db.fail_after=outcome
            delivered_ops=outcome
        with pytest.raises(StateError):
            posting.post(runtime,scope,**write)
        with pytest.raises(StateError,match='receipt_hosted_unknown_no_retry'):
            runtime.owner.read()
        request_record=hosted_readback()['requests'][rid]
        assert request_record['posting']['phase']=='writer_started' and 'readback' not in request_record['posting']
        assert request_record['result']==scope['request']['result']
        page=registry_readback()['pages'][key]
        unit=page['units'][uid]
        assert unit['intent']['status']=='claimed' and unit['intent']['request_id']==rid and unit['readback'] is None
        assert bridge.read(rid)['row'][7]=='記帳照合中'
        with pytest.raises(StateError,match='registered_reconciliation_required'):
            args['runner'].recover(key,uid,page,apply=True)

    expected=bundle['native_plan']
    check=exact_readback(db,expected,bundle['before_ledger_digest'])
    assert check==({0:'not_written',3:'complete'}.get(delivered_ops,'partial_or_unknown'))
    assert db.writes==[(op['table'],op['rows']) for op in expected['operations'][:delivered_ops]]
    if delivered_ops==3:
        posting.verify_financial(bundle,financial(db,accounting))
    assert not hosted_readback()['financial_write_enabled']
    assert parent.value['sources']['receipts']['phase']=='pending'
    stopped=deepcopy((runtime.owner.store.payload,bridge.state,service.store.load(),db.data,db.writes,parent.payload))
    with pytest.raises(StateError):
        posting.post(runtime,scope,**write)
    assert (runtime.owner.store.payload,bridge.state,service.store.load(),db.data,db.writes,parent.payload)==stopped
    if outcome=='before-append':db.append_raw.assert_called_once()
    assert bridge.calls.count('claim')==bridge.calls.count('finish')==1
    assert accounting.calls==ai.analyze_receipt.call_count==0


@pytest.mark.parametrize('issue',['reread_item_structure_changed','replay_item_structure_changed'])
def test_registered_legacy_candidate_without_reading_annotations_posts_once_with_same_ids(monkeypatch,issue):
    import test_pdf_intake_runner as intake_fixture
    original=intake_fixture.prepare
    def legacy_candidate(draft,categories,**kwargs):
        draft=deepcopy(draft);draft['hard_issues']=[issue]
        draft.pop('candidate_digest');draft['candidate_digest']=digest(draft)
        return original(draft,categories,**kwargs)
    monkeypatch.setattr(intake_fixture,'prepare',legacy_candidate)
    def categories(entry):
        cells=json.loads(entry['native_snapshot_json'])['items_view']['cells']
        items={i:cells[i*9:i*9+9] for i in range(2)}
        for item in items.values():item[3:5]=['食費','食料品']
        return {},items
    values,args=financial_args(monkeypatch,2,edits=categories)
    runtime,bridge,entry,service,db,accounting,ai,parent,bundle,scope=values
    unit=next(u for page in service.store.load()['pages'].values() for u in page['units'].values())
    record=deepcopy(unit['candidate']['record']);uid=entry['request_id']
    assert 'review_evidence' not in record and record['legacy']['hard_issues']==[issue]
    ids=[i['item_id'] for i in record['items']]
    assert {k:scope['effect'][k] for k in ('receipt_count','expense_rows','import_count','total')}==dict(receipt_count=1,expense_rows=2,import_count=1,total=200)
    assert posting.post(runtime,scope,**args)['written']==1
    after=next(u for page in service.store.load()['pages'].values() for u in page['units'].values())
    assert after['candidate']['record']==record
    assert [i['item_id'] for i in bundle['native_snapshot']['items']]==ids
    assert runtime.review.read(uid)['entry']==entry
    assert runtime.owner.read()['requests'][uid]['posting']['readback']['exact_readback'] is True
    assert bridge.calls.count('claim')==1 and len(db.writes)==3
    assert len(db.data['支出明細'])==2 and sum(r[4] for r in db.data['支出明細'])==200
    assert accounting.calls==ai.analyze_receipt.call_count==0
    with pytest.raises(StateError):posting.post(runtime,scope,**args)
    assert len(db.writes)==3


def test_delivered_registration_completion_uses_existing_validator_writer_and_exact_readback(monkeypatch):
    values,args=financial_args(monkeypatch,2,recovery='delivered')
    runtime,bridge,entry,service,db,accounting,ai,parent,bundle,scope=values
    before=deepcopy(runtime.owner.store.value['receipt_source_restoration_history'])
    assert bridge.calls.count('historical_registration_fixture')==1 and bridge.calls.count('claim')==1
    assert posting.post(runtime,scope,**args)['written']==1
    request=runtime.owner.read()['requests'][entry['request_id']]
    assert request['posting']['phase']=='complete' and request['posting']['readback']['exact_readback'] is True
    assert runtime.owner.store.value['receipt_source_restoration_history']==before
    assert [len(db.data[t]) for t in ('レシート','支出明細','取込データ')]==[1,2,1]
    assert len(db.writes)==3 and accounting.calls==ai.analyze_receipt.call_count==0
    assert bridge.read(entry['request_id'])['row'][7]=='記帳済み'
    with pytest.raises(StateError):posting.post(runtime,scope,**args)
    assert len(db.writes)==3 and bridge.calls.count('historical_registration_fixture')==1


def closed_intake(runtime,entry,db):
    from app.receipt_confirmation import ReceiptConfirmation,review_id
    source={k:entry['source'][k] for k in ['source_id','version','sha256','mime_type']}
    source['version']='1' if source['version']!='1' else '2'
    old=ReceiptConfirmation(runtime.owner.store,db,lambda *_:pytest.fail('no original or source action'))
    gate=SimpleNamespace(classification='sensitive_unknown',reason_code='ocr_or_text_extraction_failed',extraction_status='pdf_page_limit_exceeded')
    old.observe_intake_hold(source,'synthetic-old-intake-folder',gate)
    old.finish_intake_scan([])
    key=review_id('intake',source)
    assert old.items[key]['status']=='closed_machine'
    return key,deepcopy(old.items[key])


def test_registered_pdf_preserves_closed_kind_history_and_uses_only_existing_unit_writer(monkeypatch):
    values,args=financial_args(monkeypatch,1)
    runtime,bridge,entry,service,db,accounting,ai,parent,bundle,scope=values
    key,before=closed_intake(runtime,entry,db)
    assert before['source']['version']!=entry['source']['version']
    assert posting.post(runtime,scope,**args)['written']==1
    assert runtime.owner.store.value['confirmation_items'][key]==before
    assert before['gate']['classification']=='sensitive_unknown'
    assert len(db.data['支出明細'])==1 and len(db.writes)==3
    assert not runtime.owner.read()['financial_write_enabled'] and bridge.calls.count('claim')==1
    assert accounting.calls==ai.analyze_receipt.call_count==0
    with pytest.raises(StateError):posting.post(runtime,scope,**args)
    assert len(db.writes)==3


def test_closed_metadata_does_not_admit_pending_unknown_medical_or_financial_history(monkeypatch):
    from app.receipt_confirmation import review_id
    values,args=financial_args(monkeypatch,1)
    runtime,bridge,entry,service,db,accounting,ai,parent,bundle,scope=values
    key,closed=closed_intake(runtime,entry,db);native=runtime.owner.store
    for change in ['waiting','pending','applied','superseded','medical','input','intent','error','different_reason','wrong_key','other_source_same_bytes','medical_gate','payroll_gate']:
        item=deepcopy(closed);target_key=key
        if change in {'waiting','pending','applied','superseded'}:item['status']=change
        elif change=='medical':item['kind']='medical'
        elif change=='input':item['inputs'][7]='一般の買物'
        elif change in {'intent','error'}:item[change]='synthetic-started-or-unknown-evidence'
        elif change=='different_reason':item['reason']='Synthetic different closure'
        elif change=='wrong_key':target_key='synthetic-unbound-key'
        elif change=='other_source_same_bytes':
            item['source']['source_id']='synthetic-different-original';target_key=review_id('intake',item['source'])
        else:item['gate']['classification']='medical' if change=='medical_gate' else 'payroll'
        value=deepcopy(native.value);value['confirmation_items'].pop(key,None);value['confirmation_items']={target_key:item}
        native.save(value);before=native.payload
        with pytest.raises(StateError):posting.preflight(native,scope)
        assert native.payload==before and not db.writes
    assert bridge.calls.count('manual_post')==0


def test_closed_intake_cannot_replace_legacy_or_hosted_financial_ownership(monkeypatch):
    from app.receipt_reimport_production import digest as manifest_digest
    values,args=financial_args(monkeypatch,1)
    runtime,bridge,entry,service,db,accounting,ai,parent,bundle,scope=values
    key,closed=closed_intake(runtime,entry,db);native=runtime.owner.store;baseline=deepcopy(native.value)
    for mode in ['legacy_failed_same_id','legacy_requested_alias_same_hash','hosted_analyzed_same_hash']:
        value=deepcopy(baseline)
        if mode.startswith('legacy'):
            source=value['manifest']['sources'][0];old=source['source_id']
            source['sha256']=entry['source']['sha256']
            if mode=='legacy_failed_same_id':
                source['source_id']=entry['source']['source_id']
                value['records'][source['source_id']]=value['records'].pop(old)
            value['records'][source['source_id']]['phase']='failed' if mode=='legacy_failed_same_id' else 'requested'
        else:
            source=dict(entry['source'],classification='normal',transaction_kind='purchase')
            value['receipt_hosted_v1']['records'][source['source_id']]=dict(source=source,state='analyzed')
        native.expected_digest=manifest_digest(value['manifest']);native.save(value);before=native.payload
        with pytest.raises(StateError):posting.preflight(native,scope)
        assert native.payload==before and native.value['confirmation_items'][key]==closed and not db.writes


def explicit_tax_edits(entry):
    cells=json.loads(entry['native_snapshot_json'])['items_view']['cells'][:9]
    cells[1]=2
    return dict(amount=4104,memo='原本の外税：税抜3800円／税率8%／税額304円／税込4104円'),{0:cells}


def test_external_tax_posts_existing_normalized_rows_and_retains_original_item_identity(monkeypatch):
    values,args=financial_args(monkeypatch,edits=explicit_tax_edits)
    runtime,bridge,entry,service,db,accounting,ai,parent,bundle,scope=values
    ids=json.loads(entry['native_snapshot_json'])['items_view']['item_ids']
    assert len(ids)==38 and len(bundle['native_snapshot']['items'])==38
    assert bundle['native_snapshot']['items'][0]['quantity']==2
    assert scope['effect']['expense_rows']==39 and scope['effect']['total']==4104
    assert posting.validate_plan(scope)==scope
    assert posting.post(runtime,scope,**args)['written']==1
    expenses=db.data['支出明細']
    assert len(expenses)==39 and sum(r[4] for r in expenses[:38])==3800 and expenses[-1][4]==304
    request=runtime.owner.read()['requests'][entry['request_id']]
    assert request['posting']['result']['financial_write_count']==41
    assert [i['item_id'] for i in request['posting']['plan']['native_snapshot']['items']]==ids
    assert request['result']['state']=='検証済み・未記帳' and request['result']['financial_write_count']==0
    assert not runtime.owner.read()['financial_write_enabled']
    assert accounting.calls==ai.analyze_receipt.call_count==0 and bridge.calls.count('claim')==1
    with pytest.raises(StateError):posting.post(runtime,scope,**args)
    assert len(db.writes)==3


def test_only_exact_inserted_rows_and_grid_growth_can_recover_the_frozen_seven_table_hash(monkeypatch):
    values,args=financial_args(monkeypatch,edits=explicit_tax_edits)
    runtime,bridge,entry,service,db,accounting,ai,parent,bundle,scope=values
    assert posting.post(runtime,scope,**args)['written']==1
    observed=financial(db,accounting)
    posting.verify_financial(bundle,observed)
    for change in ['extra_growth','wrong_growth','other_metadata','old_value','old_formula','duplicate_id','missing_tail','new_extra_cell','new_amount']:
        bad=deepcopy(observed)
        if change in {'extra_growth','wrong_growth','other_metadata'}:
            title='収入明細' if change=='other_metadata' else '支出明細'
            props=next(s['properties'] for s in bad['metadata']['sheets'] if s['properties']['title']==title)
            props['gridProperties']['rowCount']+=-1 if change=='wrong_growth' else 1
        elif change=='missing_tail':bad['values']['FORMULA'].pop()
        else:
            render='FORMULA' if change=='old_formula' else 'UNFORMATTED_VALUE'
            region=next(r for r in bad['values'][render] if r['range'].startswith("'支出明細'!A1:"))
            if change=='duplicate_id':region['values'].append(deepcopy(region['values'][-1]))
            elif change=='new_extra_cell':region['values'][-1]+=['','Unapproved extra cell']
            elif change=='new_amount':region['values'][-1][4]+=1
            else:region['values'][0][0]='=1+1' if change=='old_formula' else 'Changed retained header'
        bad['financial_sha256']=digest(bad['values'])
        bad['financial_metadata_sha256']=digest(bad['metadata'])
        with pytest.raises(StateError):posting.verify_financial(bundle,bad)


def test_inserted_expenses_cross_observer_partitions_without_losing_retained_rows(monkeypatch):
    values,args=financial_args(monkeypatch,edits=explicit_tax_edits)
    runtime,bridge,entry,service,db,accounting,ai,parent,bundle,scope=values
    template=deepcopy(bundle['native_plan']['operations'][1]['rows'][0])
    for i in range(1870):
        row=deepcopy(template);row[0]=f'retained-synthetic-expense-{i}';row[9]='retained-synthetic-receipt';row[10]='retained-synthetic-source'
        db.data['支出明細'].append(row)
    retained=deepcopy(db.data['支出明細'])
    assert posting.post(runtime,scope,**args)['written']==1
    assert db.data['支出明細'][:1870]==retained and len(db.data['支出明細'])==1909
    observation=financial(db,accounting)
    parts=[r for r in observation['values']['FORMULA'] if r['range'].startswith("'支出明細'!")]
    assert len(parts)==2 and len(parts[1]['values'])==26


def test_existing_pdf_discount_empty_quantity_is_not_imputed_or_rejected_by_duplicate_check(monkeypatch):
    from test_receipt_pdf_review import pdf_rig
    from app.receipt_item_review import prepare as prepare_items,card
    def discounted(*args,**kwargs):
        runner,key,uid,db=pdf_rig(*args,**kwargs)
        current=runner.store.load();candidate=current['pages'][key]['units'][uid]['candidate']
        legacy=deepcopy(candidate['record']['legacy'])
        legacy['parsed']['items'][-1].update(name='Synthetic discount',quantity=None,amount=-2)
        legacy['parsed']['total']=3698
        legacy.pop('candidate_digest');legacy['candidate_digest']=digest(legacy)
        candidate['record']=prepare_items(legacy,db.categories())
        candidate['view']=card(candidate['record'],categories=db.categories())
        current['generation']+=1
        runner.store.save(current)
        return runner,key,uid,db
    monkeypatch.setattr('test_receipt_pdf_review.pdf_rig',discounted)
    def edits(entry):
        values,items=explicit_tax_edits(entry)
        values.update(amount=3993,memo='原本の外税：税抜3698円／税率8%／税額295円／税込3993円')
        return values,items
    values,args=financial_args(monkeypatch,edits=edits)
    runtime,bridge,entry,service,db,accounting,ai,parent,bundle,scope=values
    assert 'quantity' not in bundle['native_snapshot']['items'][37]
    assert scope['effect']['expense_rows']==39 and scope['effect']['total']==3993
    assert posting.post(runtime,scope,**args)['written']==1
    rows=db.data['支出明細'];assert len(rows)==39
    assert rows[37][4]==-2 and rows[38][4]==295 and sum(r[4] for r in rows)==3993
    record=service.store.load()['pages'][bundle['page_key']]['units'][bundle['unit_id']]['candidate']['record']
    assert record['legacy']['parsed']['items'][37]['quantity'] is None
    intent=runtime.owner.read()['requests'][entry['request_id']]['posting']
    assert 'quantity' not in intent['plan']['native_snapshot']['items'][37]
    assert accounting.calls==ai.analyze_receipt.call_count==0


@pytest.mark.parametrize('changed',['expense_rows','rows_digest','total'])
def test_changed_normalized_financial_effect_stops_before_intent_or_native_claim(monkeypatch,changed):
    values,args=financial_args(monkeypatch,edits=explicit_tax_edits)
    runtime,bridge,entry,service,db,accounting,ai,parent,bundle,scope=values
    scope['effect'][changed]={'expense_rows':38,'rows_digest':'0'*64,'total':3800}[changed]
    before=deepcopy((runtime.owner.store.payload,service.store.load(),db.data))
    with pytest.raises(StateError):posting.post(runtime,scope,**args)
    assert (runtime.owner.store.payload,service.store.load(),db.data)==before
    assert not db.writes and bridge.calls.count('manual_post')==0


@pytest.mark.parametrize('active',[False,True])
def test_existing_storage_preserves_capacity_boundary_and_large_retained_history(monkeypatch,active):
    from app import receipt_storage as storage
    from app.receipt_hosted import ReceiptOwner
    from app.receipt_reimport_production import ReimportStore,encoded
    values,args=financial_args(monkeypatch);runtime,bridge,entry,service,db,accounting,ai,parent,bundle,scope=values
    old=runtime.owner.store;root=deepcopy(old.value)
    if active:root[storage.MARKER]=dict(schema=storage.SCHEMA)
    root['retained_synthetic_history']='x'*((1500000 if active else 950000)-len(encoded(root)))
    old.transport.payload=encoded(storage.encode_root(root))
    current=ReimportStore(old.transport,old.expected_digest,old.spreadsheet_id)
    runtime.owner=ReceiptOwner(current)
    if not active:
        assert len(encoded(current.value))<1000000 and len(current.payload)<1000000
        before=current.payload
        with pytest.raises(StateError,match='receipt_pdf_posting_root_capacity'):posting.post(runtime,scope,**args)
        assert current.payload==before and current.value==root and not db.writes
        return
    assert posting.post(runtime,scope,**args)['written']==1
    assert len(encoded(current.value))>1000000 and len(current.payload)>1000000
    assert storage.text_units(current.payload)<=storage.MAX_TEXT_UNITS
    assert current.value['retained_synthetic_history']==root['retained_synthetic_history']
    assert encoded(storage.decode_root(json.loads(current.payload)))==encoded(current.value)
    assert runtime.owner.read()['requests'][entry['request_id']]['posting']['phase']=='complete'
    assert bridge.calls.count('claim')==1 and len(db.writes)==3
    assert accounting.calls==ai.analyze_receipt.call_count==0


def test_real_column_rpc_native_cas_and_materializer_preserve_zero_result_and_uuid(monkeypatch):
    values,args=financial_args(monkeypatch);runtime,bridge,entry,service,db,accounting,ai,parent,bundle,scope=values
    native=runtime.owner.store;rid=entry['request_id'];before=deepcopy(native.value)
    assert native.spreadsheet_id!=runtime.review.binding['spreadsheet_id']
    assert native.value['manifest']['folder_id']!=runtime.review.binding['folder_id']
    assert posting.post(runtime,scope,**args)['written']==1
    request=runtime.owner.read()['requests'][rid];intent=request['posting']
    assert {k:v for k,v in request.items() if k!='posting'}==before['receipt_hosted_v1']['requests'][rid]
    assert intent['phase']=='complete' and intent['result']['financial_write_count']==40
    unit=service.store.load()['pages'][bundle['page_key']]['units'][bundle['unit_id']]
    assert unit['status']=='imported' and unit['intent']['request_id']==rid and unit['intent']['status']=='complete'
    assert unit['posting_authority'] is None and not native.value['receipt_hosted_v1']['financial_write_enabled']
    assert len(db.data['支出明細'])==38 and len(db.writes)==3 and accounting.calls==ai.analyze_receipt.call_count==0
    assert bridge.calls.count('claim')==1
    with pytest.raises(StateError):posting.post(runtime,scope,**args)
    assert len(db.writes)==3


def test_healthy_unrelated_ledger_update_does_not_expire_the_fixed_target(monkeypatch):
    from app.receipt_pipeline import ReceiptPipeline
    from app.models import ReceiptResult
    values,args=financial_args(monkeypatch,1);runtime,bridge,entry,service,db,accounting,ai,parent,bundle,scope=values
    from app.receipt_plan.planning import PlanningDB
    result=ReceiptResult(date='2025-01-01',merchant='Unrelated routine shop',total=321,payment_method='現金',
        items=[dict(name='Unrelated routine product',quantity=1,amount=321,major_category='食費',minor_category='食料品')])
    planning=PlanningDB(db.categories())
    ReceiptPipeline(planning,None,clock=lambda:'2025-01-01 00:00:00')._materialize_result(result,'synthetic-unrelated-routine-source','',[])
    for title,row in planning.plan:db.data[title].append(row)
    before=deepcopy(db.data);db.writes.clear()
    assert posting.post(runtime,scope,**args)['written']==1
    for title,rows in before.items():assert db.data[title][:len(rows)]==rows
    assert len(db.writes)==3


def test_receiver_binding_is_part_of_the_fixed_approval_not_only_the_financial_book(monkeypatch):
    values,args=financial_args(monkeypatch,1);runtime,bridge,entry,service,db,accounting,ai,parent,bundle,scope=values
    scope['review_binding_digest']='f'*64
    before=runtime.owner.store.payload
    with pytest.raises(StateError):posting.post(runtime,scope,**args)
    assert runtime.owner.store.payload==before and not db.writes and bridge.calls.count('manual_post')==0


@pytest.mark.parametrize('field,value',[('human_page_kind','unknown'),('automatic_reason','Changed evidence')])
def test_native_page_evidence_cannot_change_under_an_unchanged_unit_or_source(monkeypatch,field,value):
    from app.pdf_intake_authority import review_identity
    values,args=financial_args(monkeypatch,1);runtime,bridge,entry,service,db,accounting,ai,parent,bundle,scope=values
    changed=deepcopy(bundle);changed['page'][field]=value
    changed['page']['review_identity']=review_identity(changed['page'])
    changed['digest']=digest({k:v for k,v in changed.items() if k!='digest'})
    with pytest.raises(StateError):posting.check_bundle(changed)
    assert not db.writes


@pytest.mark.parametrize('key',['review_source_binding_installation','review_column_restore'])
def test_conflicting_operator_is_not_combined_with_financial_target(monkeypatch,key):
    *_,scope=prepared(monkeypatch,1)
    env=dict(GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(dict(review_pdf_posting=posting.pack_plan(scope),**{key:{'synthetic':'conflict'}})))
    with pytest.raises(StateError):posting.configuration(env)


def test_an_existing_whole_original_receipt_is_not_a_new_native_unit_permission(monkeypatch):
    values,args=financial_args(monkeypatch,1);runtime,bridge,entry,service,db,accounting,ai,parent,bundle,scope=values
    db.data['レシート'].append(['R-'+entry['source']['source_id'],'2025-01-01','Previous whole original',100])
    before=runtime.owner.store.payload
    with pytest.raises(StateError):posting.post(runtime,scope,**args)
    assert runtime.owner.store.payload==before and not db.writes and bridge.calls.count('manual_post')==0


@pytest.mark.parametrize('after',[1,2,3])
def test_lost_append_response_preserves_claim_and_both_fences_without_retry(monkeypatch,after):
    values,args=financial_args(monkeypatch,1);runtime,bridge,entry,service,db,accounting,ai,parent,bundle,scope=values
    db.fail_after=after
    with pytest.raises(StateError):posting.post(runtime,scope,**args)
    rid=entry['request_id'];root=deepcopy(runtime.owner.store.value);registry=service.store.load();ledger=deepcopy(db.data)
    assert root['receipt_hosted_v1']['requests'][rid]['posting']['phase']=='writer_started'
    unit=registry['pages'][bundle['page_key']]['units'][bundle['unit_id']]
    assert unit['intent']['status']=='claimed' and unit['intent']['request_id']==rid
    assert bridge.read(rid)['row'][7]=='記帳照合中'
    with pytest.raises(StateError):posting.post(runtime,scope,**args)
    with pytest.raises(StateError,match='registered_reconciliation_required'):
        args['runner'].recover(bundle['page_key'],bundle['unit_id'],registry['pages'][bundle['page_key']],apply=True)
    assert runtime.owner.store.value==root and service.store.load()==registry and db.data==ledger and len(db.writes)==after


def test_lost_delivered_begin_response_never_claims_or_writes_native_unit(monkeypatch):
    values,args=financial_args(monkeypatch,1);runtime,bridge,entry,service,db,accounting,ai,parent,bundle,scope=values
    native=runtime.owner.store;old=service.store.load();real=runtime.review.post_validated
    def lose(action,*rest):
        answer=real(action,*rest)
        if action=='begin':raise TimeoutError('synthetic lost delivered begin')
        return answer
    monkeypatch.setattr(runtime.review,'post_validated',lose)
    with pytest.raises(TimeoutError):posting.post(runtime,scope,**args)
    assert service.store.load()==old and not db.writes
    assert 'writing_row' not in native.value['receipt_hosted_v1']['requests'][entry['request_id']]['posting']
    assert bridge.read(entry['request_id'])['row'][7]=='記帳照合中'
    with pytest.raises(StateError):posting.post(runtime,scope,**args)
    assert not db.writes


def test_readonly_preview_does_not_claim_rewrite_or_begin_financial_parent(monkeypatch):
    from app.receipt_hosted_writer import ReviewOnlyReceiptAuthority
    values,args=financial_args(monkeypatch,1);runtime,bridge,entry,service,db,accounting,ai,parent,bundle,scope=values
    parent.complete('receipts',dict(written=0),0)
    env=dict(args['authority'].env,MANUAL_MODE='preview',RECEIPT_REVIEW_ONLY_PARENT_SHA256=sha256(parent.payload).hexdigest())
    env['GOOGLE_RECEIPT_OWNER_TOKEN_JSON']=json.dumps(dict(review_pdf_posting=posting.pack_plan(scope)))
    env.pop('RECEIPT_PARENT_ATTEMPT');args.update(authority=ReviewOnlyReceiptAuthority(env,parent),apply=False)
    before=deepcopy((runtime.owner.store.value,service.store.load(),db.data,accounting.rows,parent.value,bridge.state))
    assert posting.post(runtime,scope,**args)['written']==0
    assert (runtime.owner.store.value,service.store.load(),db.data,accounting.rows,parent.value,bridge.state)==before
    assert not db.writes and bridge.calls.count('claim')==1


def test_actual_parent_child_launch_uses_same_fixed_config_and_excludes_unrelated_credentials(monkeypatch,tmp_path):
    from app import production_flow as flow,production_source as source,receipt_hosted as hosted
    from app import receipt_confirmation_production as context,receipt_purpose_owner as purposes,receipt_hosted_review as review
    from app import receipt_parent_recovery as recovery,google_clients as clients
    from app.receipt_hosted_writer import ProductionReceiptAuthority
    values,args=financial_args(monkeypatch,9);runtime,bridge,entry,service,db,accounting,ai,parent,bundle,scope=values
    native=runtime.owner.store;parent.complete('receipts',dict(written=0),0)
    env=dict(args['authority'].env,RECEIPT_CONFIRMATION_BINDING='synthetic-existing-confirmation',
        RECEIPT_HOSTED_REVIEW_BINDING='synthetic-existing-review',
        GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(dict(review_pdf_posting=posting.pack_plan(scope))),
        GEMINI_API_KEY='synthetic-never-ai',GOOGLE_GMAIL_TOKEN_JSON='synthetic-never-mail',
        BANK_AUDIT_KEY_JSON='synthetic-never-bank',AUPAY_CARD_RECURRING_AUTHORITY_JSON='synthetic-never-card')
    env.pop('RECEIPT_PARENT_ATTEMPT')
    settings=SimpleNamespace(spreadsheet_id=native.spreadsheet_id,receipt_drive_folder_id='distinct-normal-inbox',validate=lambda **_:None)
    monkeypatch.setattr(context,'open_context',lambda *_:(settings,native,db,lambda *_:pytest.fail('no historical inbox/bytes fallback')))
    monkeypatch.setattr(hosted,'production_authority',lambda _,e:ProductionReceiptAuthority(e,parent))
    monkeypatch.setattr(purposes,'open_services',lambda *_a,**_kw:runtime.purpose_services)
    monkeypatch.setattr(review,'open_review',lambda *_:runtime.review)
    monkeypatch.setattr(posting,'open_runner',lambda current,current_db,**_:args['runner'])
    monkeypatch.setattr(recovery,'financial_observation',lambda *_a,**_kw:financial(db,accounting))
    monkeypatch.setattr(clients,'read_only_sheets_service',lambda:object())
    monkeypatch.setattr(source,'SheetsDB',lambda *_a,**_kw:db)
    monkeypatch.setattr(source,'make_receipt_pipeline',lambda *_:pytest.fail('no ordinary intake/AI fallback'))
    actual_run=flow.subprocess.run;seen=[]
    def child(command,**kw):
        if command[0]=='node':return actual_run(command,**kw)
        assert command[-2:]==['receipts','apply'];e=kw['env'];seen.append(deepcopy(e))
        assert not {'GEMINI_API_KEY','GOOGLE_GMAIL_TOKEN_JSON','BANK_AUDIT_KEY_JSON','AUPAY_CARD_RECURRING_AUTHORITY_JSON'} & e.keys()
        assert e['GOOGLE_RECEIPT_OWNER_TOKEN_JSON']==env['GOOGLE_RECEIPT_OWNER_TOKEN_JSON']
        marker=json.loads(__import__('pathlib').Path(e['RECEIPT_SCAN_PLAN']).read_bytes())
        assert marker==dict(sources=[],multipage_sources=[],hosted_receipts=True,pdf_posting=True)
        with monkeypatch.context() as selected:
            for k,v in e.items():selected.setenv(k,str(v))
            try:result=source.receipts(settings,apply=True)
            except Exception as error:raise AssertionError(getattr(error,'receipt_diagnostics',{})) from error
        return SimpleNamespace(returncode=0,stdout=json.dumps(result),stderr='')
    monkeypatch.setattr(flow.subprocess,'run',child)
    result=flow.assemble(env,tmp_path,apply=True,bank_apply=False,ledger=parent)['receipts']()
    assert result['written']==1 and len(seen)==1 and len(db.writes)==3
    assert all(r['phase']=='ready' for r in parent.value['sources'].values())
    assert runtime.owner.read()['requests'][entry['request_id']]['posting']['phase']=='complete'
    assert accounting.calls==ai.analyze_receipt.call_count==0 and bridge.calls.count('claim')==1


@pytest.mark.parametrize('change',['wrong_parent','wrong_actor','missing_paid','changed_category','unknown_privacy','privacy_observation_changed'])
def test_bad_boundary_is_rejected_before_any_financial_intent_or_native_claim(monkeypatch,change):
    values,args=financial_args(monkeypatch,1);runtime,bridge,entry,service,db,accounting,ai,parent,bundle,scope=values
    native=runtime.owner.store;before=native.payload
    if change=='wrong_parent':parent.complete('receipts',dict(written=0),0)
    elif change=='wrong_actor':args['authority'].env['GITHUB_TRIGGERING_ACTOR']='another-owner'
    elif change=='missing_paid':scope['row'][5]=scope['row'][5].replace('"amount":100','"amount":""')
    elif change=='changed_category':monkeypatch.setattr(db,'categories',lambda:[('日用品','洗剤')])
    else:
        current=service.store.load();record=current['pages'][bundle['page_key']]
        if change=='unknown_privacy':
            record['page']['automatic_classification']='unknown'
            from app.pdf_intake_authority import review_identity
            record['page']['review_identity']=review_identity(record['page'])
        else:record['status']='privacy_observation_changed'
        current['generation']+=1;service.store.save(current)
    with pytest.raises((StateError,ValueError)):posting.post(runtime,scope,**args)
    assert native.payload==before and not db.writes and bridge.calls.count('manual_post')==0


def test_other_accounting_table_change_after_append_cannot_publish_success(monkeypatch):
    values,args=financial_args(monkeypatch,1);runtime,bridge,entry,service,db,accounting,ai,parent,bundle,scope=values
    original=args['observe_financial']
    def observe():
        value=original()
        if db.writes:
            for part in value['values'].values():
                target=next(r for r in part if r['range'].startswith("'収入明細'!"))
                target['values'].append(['Synthetic unrelated change'])
            value['financial_sha256']=digest(value['values'])
        return value
    args['observe_financial']=observe
    with pytest.raises(StateError):posting.post(runtime,scope,**args)
    assert runtime.owner.store.value['receipt_hosted_v1']['requests'][entry['request_id']]['posting']['phase']=='writer_started'
    assert bridge.read(entry['request_id'])['row'][7]=='記帳照合中' and len(db.writes)==3
    with pytest.raises(StateError):posting.post(runtime,scope,**args)
    assert len(db.writes)==3


@pytest.mark.parametrize('change',['no_binding','no_hosted','no_config','no_marker','extra_marker','inbox_sources'])
def test_bad_child_launch_never_falls_through_to_inbox_ai_or_any_google_constructor(monkeypatch,tmp_path,change):
    from app import production_source as source
    values,args=financial_args(monkeypatch,1);runtime,bridge,entry,service,db,accounting,ai,parent,bundle,scope=values
    marker=dict(sources=[],multipage_sources=[],hosted_receipts=True,pdf_posting=True)
    if change=='no_marker':marker.pop('pdf_posting')
    if change=='extra_marker':marker['review_only']=True
    if change=='inbox_sources':marker['sources']=[dict(synthetic='not permitted')]
    path=tmp_path/'scan.json';path.write_text(json.dumps(marker),encoding='utf-8')
    monkeypatch.setenv('RECEIPT_SCAN_PLAN',str(path))
    monkeypatch.setenv('RECEIPT_CONFIRMATION_BINDING','synthetic-existing-confirmation')
    monkeypatch.setenv('RECEIPT_HOSTED_REVIEW_BINDING','synthetic-existing-review')
    monkeypatch.setenv('GOOGLE_RECEIPT_OWNER_TOKEN_JSON',json.dumps({} if change=='no_config' else dict(review_pdf_posting=posting.pack_plan(scope))))
    if change=='no_binding':monkeypatch.delenv('RECEIPT_CONFIRMATION_BINDING')
    if change=='no_hosted':monkeypatch.delenv('RECEIPT_HOSTED_REVIEW_BINDING')
    monkeypatch.setattr(source,'SheetsDB',lambda *_a,**_kw:pytest.fail('bad boundary must stop before Google factory'))
    monkeypatch.setattr(source,'make_receipt_pipeline',lambda *_:pytest.fail('no fallback'))
    with pytest.raises(ValueError,match='receipt_pdf_posting_scan_invalid'):
        source.receipts(SimpleNamespace(validate=lambda **_:None),apply=True)
    assert not db.writes
