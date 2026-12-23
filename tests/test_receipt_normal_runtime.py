"""Normal composition through real validators/writer/Script; memory IO only.

No production flag, credentials, Google workbook, AI service or deployment.
The existing materializer writes only synthetic ledgers under its real parent
authority contract, including post-write readback and same-column publication.
"""
from copy import deepcopy
import json
from types import SimpleNamespace
from hashlib import sha256
from unittest.mock import Mock

import pytest

from app import receipt_hosted as hosted
from app import receipt_normal_scope as scope
from app.drive_run_state import StateError
from test_receipt_normal_scope import rig, script_verify


def test_all_inbox_scan_isolates_stale_original_and_preserves_native_history(monkeypatch,tmp_path):
    from app import receipt_confirmation_production as preparation
    from app.receipt_work_window import PROGRESS
    runtime,_,_,port,db,_,_,_,_,source,raw=opened(monkeypatch,financial=True)
    settings=SimpleNamespace(spreadsheet_id=runtime.owner.store.spreadsheet_id,
        receipt_drive_folder_id=port.state['config']['folder_id'],processed_drive_folder_id='synthetic-processed-folder')
    good=dict(id=source['source_id'],name='Invented ordinary receipt',mimeType=source['mime_type'],version=source['version'])
    bad=dict(id='aaa-stale-original',mimeType='image/png',version='1')
    def metadata(s,*_):
        if s['source_id']==bad['id']:raise StateError('confirmation_source_changed')
        return deepcopy(good)
    monkeypatch.setattr(preparation,'open_context',lambda *_:(settings,runtime.owner.store,db,metadata))
    reader=Mock();reader.files().list().execute.return_value=dict(files=[bad,good])
    monkeypatch.setattr('app.google_clients.read_only_drive_service',lambda:reader)
    download=Mock(return_value=raw);monkeypatch.setattr('app.google_clients.download_drive_file',download)
    monkeypatch.setattr(preparation,'evaluate_receipt_privacy',lambda *_:SimpleNamespace(classification='normal',gemini_allowed=True))
    plan=tmp_path/'all-scan.json'
    before=deepcopy(runtime.owner.store.value)
    result=preparation.execute(dict(RECEIPT_INTAKE_LIMIT='all',RECEIPT_SCAN_PLAN=str(plan),
        RECEIPT_HOSTED_REVIEW_BINDING='existing-synthetic-binding',RECEIPT_PARENT_ATTEMPT=runtime.writer.authority.attempt),True)
    assert result['inbox_evaluated']==result['intake_candidates']==2
    assert result['blocked']==1 and result['written']==0 and db.calls==0
    assert download.call_count==1 and json.loads(plan.read_text())['sources'][0]['source_id']==good['id']
    after=deepcopy(runtime.owner.store.value)
    assert after.pop(PROGRESS)==dict(schema=1,scan=good['id'],pdf='',pages={})
    assert after==before
    runtime.owner.read()  # Existing normal/native readers still accept the Root.


@pytest.mark.parametrize('previous_known',[False,True])
def test_regular_scan_plans_cached_pdfs_without_resetting_cold_successor(monkeypatch,tmp_path,previous_known):
    from app import receipt_confirmation_production as preparation
    from app import pdf_intake_production as production
    from app import pdf_intake_runner as intake
    from app.pdf_intake_registry import RegistryStore
    from test_pdf_intake_registry import Memory
    from test_pdf_intake_authority import page,RAW
    from app.receipt_work_window import PROGRESS,START_ENV,PREPARATION_QUEUE
    runtime,_,_,port,db,_,_,_,_,_,_=opened(monkeypatch,financial=True)
    folder=port.state['config']['folder_id'];known='bbb-known-pdf-source';cold='aaa-cold-pdf-source'
    now=[0];store=RegistryStore(Memory(),'anchor')
    for number in (1,2,3):store.register(page(number,classification='normal',source_id=known))
    cold_ids=[cold,'ccc-cold-pdf-source','ddd-cold-pdf-source']
    payloads={known:RAW,**{sid:('synthetic distinct '+sid).encode() for sid in cold_ids}}
    if previous_known:
        value=deepcopy(runtime.owner.store.value)
        value[PROGRESS]=dict(schema=1,scan=known,pdf='',pages={})
        runtime.owner.store.save(value)
    files=[dict(id=sid,mimeType='application/pdf',version='1',sha256Checksum=sha256(raw).hexdigest())
           for sid,raw in payloads.items()]
    settings=SimpleNamespace(spreadsheet_id=runtime.owner.store.spreadsheet_id,
        receipt_drive_folder_id=folder,processed_drive_folder_id='synthetic-processed-folder')
    metadata_calls=[];downloads=[]
    def metadata(source,_folder):
        metadata_calls.append(source['source_id'])
        return deepcopy(next(f for f in files if f['id']==source['source_id']))
    monkeypatch.setattr(preparation,'open_context',lambda *_:(settings,runtime.owner.store,db,metadata))
    reader=Mock();reader.files().list().execute.return_value=dict(files=files)
    monkeypatch.setattr('app.google_clients.read_only_drive_service',lambda:reader)
    def download(sid,_reader):downloads.append(sid);return payloads[sid]
    monkeypatch.setattr('app.google_clients.download_drive_file',download)
    monkeypatch.setattr(production,'open_ownership_registry',lambda *_:store)
    monkeypatch.setattr(production,'Context',lambda *_a,**_kw:SimpleNamespace(store=store))
    monkeypatch.setattr(production,'page_count',lambda _:3)
    monkeypatch.setattr('app.receipt_work_window.monotonic',lambda:now[0])
    actual_observe=intake.observe_source;observed=[]
    def observe(raw,sid,*args,**kwargs):
        observed.append(sid)
        if sid in cold_ids:
            now[0]=130
            return []  # The cold read exhausted preparation before a safe OCR start.
        return actual_observe(raw,sid,*args,**kwargs)
    monkeypatch.setattr(intake,'observe_source',observe)
    path=tmp_path/'prepared-cached.json';before=deepcopy(runtime.owner.store.value)
    env=dict(RECEIPT_INTAKE_LIMIT='all',**{START_ENV:'0'},
        PDF_INTAKE_AUTOMATION_ENABLED='true',PDF_INTAKE_CONFIG_FILE_ID='synthetic-config',
        RECEIPT_SCAN_PLAN=str(path),RECEIPT_HOSTED_REVIEW_BINDING='synthetic',
        RECEIPT_PARENT_ATTEMPT=runtime.writer.authority.attempt)
    expected=([cold_ids[1],cold_ids[2],cold_ids[0],cold_ids[1]] if previous_known
              else [cold_ids[0],cold_ids[1],cold_ids[2],cold_ids[0]])
    for next_cold in expected:
        # A cached-analysis turn must leave the cold successor untouched.
        # The next observation turn still rotates the original scan cursor.
        now[0]=0
        old_progress=deepcopy(runtime.owner.store.value.get(PROGRESS))
        prior_observed=deepcopy(observed)
        prioritized=preparation.execute(env,True)
        assert observed==prior_observed
        assert runtime.owner.store.value.get(PROGRESS)==old_progress
        assert runtime.owner.store.value[PREPARATION_QUEUE]==dict(schema=1,turn='observe')
        assert prioritized['receipt_budget_deferred']==3
        assert [p['source_id']for p in json.loads(path.read_text())['multipage_sources']]==[known]
        now[0]=0
        result=preparation.execute(env,True)
        assert observed[-1]==next_cold
        assert [p['source_id']for p in json.loads(path.read_text())['multipage_sources']]==[known]
        assert result['inbox_evaluated']==4 and result['intake_candidates']==4
        assert result['receipt_budget_deferred']==3  # Partial original plus two not started.
    assert observed==expected and downloads==expected
    assert known not in metadata_calls  # Planning alone grants no original/effect authority.
    after=deepcopy(runtime.owner.store.value);after.pop(PROGRESS);before.pop(PROGRESS,None)
    assert after.pop(PREPARATION_QUEUE)==dict(schema=1,turn='analysis')
    assert after==before and db.calls==0


def test_completed_history_readers_do_not_issue_current_financial_authority(monkeypatch):
    runtime, _, ai, port, db, _, entry, settings, _ = rig(monkeypatch)
    whole = deepcopy(runtime.owner.store.value)
    history = deepcopy(whole[scope.HISTORY])
    whole[hosted.KEY]['financial_write_enabled'] = True
    runtime.owner.store.save(whole)
    with pytest.raises(StateError, match='state_missing_or_invalid'):
        hosted.ReceiptOwner(runtime.owner.store)
    assert scope.completed(whole) == next(iter(history.values()))
    assert scope.folder(settings, runtime.owner.store, entry['source'])
    assert script_verify(port, entry['request_id'])['source_verified'] is True
    assert runtime.owner.store.value[scope.HISTORY] == history
    assert db.calls == ai.analyze_receipt.call_count == 0


def opened(monkeypatch, *, mismatch=False, financial=True):
    runtime, transport, ai, port, db, parent, old_entry, settings, _ = rig(monkeypatch, columns=True)
    # All persisted history and identities are synthetic; preserve them verbatim.
    old_history = deepcopy(runtime.owner.store.value[scope.HISTORY])
    old_request = deepcopy(runtime.owner.store.value[hosted.KEY]['requests'][old_entry['request_id']])
    whole = deepcopy(runtime.owner.store.value)
    whole[hosted.KEY]['financial_write_enabled'] = financial
    runtime.owner.store.save(whole)
    raw = b'synthetic normal runtime source, distinct from historical bytes'
    sid = 'synthetic-normal-runtime-source'
    source = dict(source_id=sid, version='1', sha256=sha256(raw).hexdigest(), mime_type='image/png')
    # The production reader includes headers for A1 and excludes them for A2.
    db.get_raw = db.sheet_rows
    categories = [tuple(pair) for pair in db.categories()]
    db.categories = lambda: deepcopy(categories)
    port.flags['drive_bytes_by_id'] = {**port.state.pop('drive_bytes_by_id', {}), sid: list(raw)}
    port.flags['drive_metadata_by_id'] = port.state.pop('drive_metadata_by_id', {})
    owner=runtime.owner.store.value['manifest']['owner_email']
    metadata=dict(id=sid,version='1',sha256Checksum=source['sha256'],mimeType=source['mime_type'],
        size=str(len(raw)),headRevisionId='synthetic-normal-initial-revision',trashed=False,parents=[settings.receipt_drive_folder_id],
        owners=[dict(emailAddress=owner)],permissions=[dict(id='synthetic-owner-id',type='user',emailAddress=owner,role='owner'),
            dict(id='synthetic-sa-id',type='user',emailAddress='sa@synthetic.invalid',role='writer')])
    port.flags['drive_metadata_by_id'][sid]=metadata
    def owner_get(url,**kw):
        from app.receipt_source_identity import FIELDS
        assert url.endswith('/'+sid) and kw==dict(params=dict(fields=FIELDS),timeout=30,allow_redirects=False)
        return SimpleNamespace(status_code=200,json=lambda:deepcopy(metadata))
    port.session=SimpleNamespace(get=owner_get)
    reader=Mock();reader.files().get().execute.side_effect=lambda **kw:deepcopy(metadata)
    monkeypatch.setattr('app.google_clients.read_only_drive_service',lambda:reader)
    if mismatch:
        ai.analyze_receipt.return_value.items[0].amount = 80
    verify = Mock(side_effect=lambda *_a:deepcopy(metadata))
    monkeypatch.setattr('app.production_flow.verify_execution_boundary', Mock())
    monkeypatch.setattr('app.receipt_confirmation_production.open_context',
        lambda *_a, **_kw: (settings, runtime.owner.store, db, verify))
    monkeypatch.setattr('app.receipt_hosted_review.open_review', lambda *_a: port)
    monkeypatch.setattr(hosted, 'production_authority', lambda *_a: runtime.writer.authority)
    def services(*_a, **kwargs):
        assert kwargs == (dict(financial_db=db) if financial else {})
        return runtime.purpose_services
    monkeypatch.setattr('app.receipt_purpose_owner.open_services', services)
    env = dict(RUNNER_ENVIRONMENT='github-hosted', RUNNER_OS='Linux')
    actual = hosted.open_pipeline(settings, runtime.pipeline, [source], env, native_apply=True)
    # Inject only the memory ledger read transport, not a replacement writer.
    actual.writer.readers = db
    return actual, transport, ai, port, db, parent, old_entry, old_request, old_history, source, raw


@pytest.mark.parametrize('mismatch', [False, True])
def test_normal_factory_with_completed_archive_reaches_post_readback_and_same_column(monkeypatch, mismatch):
    actual, transport, ai, port, db, _, old_entry, old_request, history, source, raw = opened(monkeypatch, mismatch=mismatch)
    before = deepcopy(db.rows)
    result = actual.process_bytes(raw, source['mime_type'], source['source_id'])
    if mismatch:
        assert result['status'] == 'needs_review' and db.calls == 0
        entry = port.lookup_source(source['source_id'], source['sha256'])
        port.register_case(entry, items={0: ['Synthetic item', 1, 100, '食費', '食品', '商品', '指定なし', '採用', False]})
        result = actual.register(entry['request_id'])
        assert result['state'] == '記帳済み' and result['exact_readback'] is True
        assert port.read(entry['request_id'])['row'][7] == '記帳済み'
        case_column = port.state['column_grid'][0].index(entry['case_id'])
        # The fake Google transport stores formulas without recalculation.
        # Inspect the actual receiver's same-column result formula and its
        # independently read completed request, rather than treating a literal
        # cell value in this harness as native Google/device acceptance.
        formula = port.state['column_cells'][f'9:{case_column + 1}']['userEnteredValue']['formulaValue']
        assert "'_receipt_requests'!" in formula and 'COLUMN()' in formula
        assert port.calls.count('register') == 2  # One archived request, one new request.
    else:
        assert result['status'] == 'imported' and result['accounting_readback_complete'] is True
    assert db.calls == 3 and ai.analyze_receipt.call_count == 1
    assert all(db.rows[title][:len(rows)] == rows for title, rows in before.items())
    assert actual.owner.store.value[scope.HISTORY] == history
    assert actual.owner.read()['requests'][old_entry['request_id']] == old_request
    after = deepcopy(db.rows)
    assert actual.process_bytes(raw, source['mime_type'], source['source_id'])['reason'] == 'durable_receipt_exists'
    assert db.rows == after and db.calls == 3 and ai.analyze_receipt.call_count == 1


def test_explicit_composition_without_root_financial_permission_stays_prepare_only(monkeypatch):
    actual, _, ai, _, db, _, _, _, _, source, raw = opened(monkeypatch, financial=False)
    result = actual.process_bytes(raw, source['mime_type'], source['source_id'])
    assert result['reason'] == 'financial_write_off' and db.calls == 0
    assert ai.analyze_receipt.call_count == 1


def test_normal_native_posting_does_not_activate_the_old_inbox_archive_path(monkeypatch, tmp_path):
    from app import drive_receipts as drive
    actual, _, _, _, db, _, _, _, _, source, raw = opened(monkeypatch)
    path = tmp_path / 'synthetic-original'; path.write_bytes(raw)
    plan = dict(source, path=str(path))
    service = Mock()
    service.files().list().execute.return_value = dict(files=[dict(id=source['source_id'],name='Synthetic source',
        mimeType=source['mime_type'],version=source['version'],parents=['synthetic-inbox'])])
    monkeypatch.setattr(drive, 'drive_service', lambda: service)
    result, = drive.process_inbox('synthetic-inbox', actual, 'synthetic-processed', approved_sources=[plan])
    assert result[1]['accounting_readback_complete'] is True and result[1]['source_action_authority'] is False
    assert result[1]['status'] == 'imported' and db.calls == 3
    service.files().update.assert_not_called()


@pytest.mark.parametrize('failure', ['source', 'parent', 'lost_append'])
def test_normal_composition_does_not_stop_at_only_the_first_off_gate(monkeypatch, failure):
    actual, _, ai, _, db, parent, _, _, _, source, raw = opened(monkeypatch)
    if failure == 'source':
        actual.verify_source = lambda source: False
    elif failure == 'parent':
        parent.fail('receipts')
    else:
        db.fault = ('after', 1)
    with pytest.raises(StateError):
        actual.process_bytes(raw, source['mime_type'], source['source_id'])
    assert db.calls == (1 if failure == 'lost_append' else 0)
    calls = db.calls
    if failure == 'lost_append':
        with pytest.raises(StateError, match='unknown_no_retry'):
            actual.owner.read()
    assert db.calls == calls


def test_kind_answer_and_medical_handoff_stay_nonfinancial_in_normal_runtime(monkeypatch):
    from test_receipt_intake_application import rig as intake_rig
    runtime, _, ai, ui, port, ledger, _, parent, service, key, entry, _ = intake_rig(monkeypatch)
    value = deepcopy(runtime.owner.store.value); value[hosted.KEY]['financial_write_enabled'] = True
    runtime.owner.store.save(value); runtime.native_apply = runtime.owner.financial_apply = True
    before = deepcopy((ledger.rows, service.db.rows, parent.value))
    ui.register_case(entry, dict(action='種類を確認', kind='医療'))
    answer = runtime.register(entry['request_id'])
    assert answer['financial_write_count'] == 0 and service.items[key]['status'] == 'closed_user'
    medical = [r for r in runtime.owner.read()['requests'].values() if r['kind'] == 'medical']
    assert len(medical) == 1 and medical[0]['state'] == 'draft'
    assert (ledger.rows, service.db.rows, parent.value) == before
    assert ledger.calls == ai.analyze_receipt.call_count == 0 and not service.db.writes


def pdf_runtime(monkeypatch):
    from test_receipt_scan_pdf_reviews import rig as pdf_rig
    runtime, _, ai, port, accounting, _, parent, service, db, _, key, uid, runner, plans, context = pdf_rig(monkeypatch, 'normal')
    value = deepcopy(runtime.owner.store.value); value[hosted.KEY]['financial_write_enabled'] = True
    runtime.owner.store.save(value); runtime.native_apply = runtime.owner.financial_apply = True
    native = service.store.load()
    for k, record in native['pages'].items():
        if k != key: record['status'] = 'intentionally_skipped'
    native['generation'] += 1; service.store.save(native)
    runner.analyze = Mock(side_effect=lambda k,**_: dict(status='terminal' if k != key else 'units_observed'))
    from app.receipt_hosted_review import OwnerReviewPort
    def post(url,**kwargs):
        assert kwargs['json']['function']=='receiptHostedBackend'and kwargs['allow_redirects']is False
        result=port.call(dict(action='hosted',command=kwargs['json']['parameters'][0]))
        return SimpleNamespace(status_code=200,json=lambda:dict(done=True,response={
            '@type':'type.googleapis.com/google.apps.script.v1.ExecutionResponse','result':result}))
    binding=port.status()['binding']
    runtime.review=OwnerReviewPort(SimpleNamespace(post=post),binding['script_id'],'synthetic-deployment-id')
    runtime.writer.db.sid=runtime.owner.store.spreadsheet_id
    port.calls.clear()
    from app import pdf_intake_production as production
    monkeypatch.setattr(production, 'Context', Mock(return_value=context))
    return runtime, ai, port, accounting, parent, service, db, key, uid, runner, plans


def test_normal_PDF_uses_existing_unit_writer_and_readback_without_original_action(monkeypatch):
    runtime, ai, port, accounting, _, service, db, key, uid, _, plans = pdf_runtime(monkeypatch)
    before = deepcopy(service.store.load()['pages'][key]['units'][uid]['candidate'])
    answer = runtime.process_multipage(None, plans, {})
    assert answer['written'] == 1 and len(db.writes) == 3 and answer['unified_cases'] == 0
    unit = service.store.load()['pages'][key]['units'][uid]
    assert unit['status'] == 'imported' and unit['intent']['status'] == 'complete' and unit['candidate'] == before
    assert unit['readback']['plan_digest'] == unit['intent']['plan']['digest']
    assert sum(row[4] for row in db.data['支出明細']) == 3800
    assert not port.calls and accounting.calls == ai.analyze_receipt.call_count == 0
    from app import pdf_intake_production as production
    assert production.archive_terminal.call_count == 0
    # All retained terminal Units are excluded generically, including those
    # whose old UI was projected. No production UUID or PDF is a test fixture.
    saved = service.store.load()
    saved['pages'][key]['units'][uid]['candidate']['ui_projected'] = True
    saved['generation'] += 1; service.store.save(saved)
    native = deepcopy(service.store.load()); ledger = deepcopy(db.data)
    again = runtime.process_multipage(None, plans, {})
    assert again['written'] == again['unified_cases'] == 0 and again['unchanged'] >= 1
    assert service.store.load() == native and db.data == ledger and len(db.writes) == 3


def test_normal_PDF_parent_change_between_appends_keeps_native_unknown_fence(monkeypatch):
    runtime, _, _, _, parent, service, db, key, uid, runner, plans = pdf_runtime(monkeypatch)
    append = db.append_raw
    def revoke(title, rows):
        append(title, rows); parent.fail('receipts')
    monkeypatch.setattr(db, 'append_raw', revoke)
    with pytest.raises(StateError):runtime.process_multipage(None, plans, {})
    assert len(db.writes) == 1
    unit = service.store.load()['pages'][key]['units'][uid]
    assert unit['intent']['status'] == 'claimed' and unit['status'] != 'imported'
    before = deepcopy(service.store.load())
    with pytest.raises(StateError, match='reconciliation_required'):
        runner.post_normal(key, uid, apply=True, execution_guard=lambda: None)
    assert len(db.writes) == 1 and service.store.load() == before


def test_existing_unregistered_pdf_case_keeps_its_native_ui_and_cannot_auto_post(monkeypatch):
    from app.receipt_purpose_owner import make_pdf_case,stage
    runtime,_,port,_,_,service,db,key,uid,_,plans=pdf_runtime(monkeypatch)
    entry=make_pdf_case(service,'pdf_accounting',uid);stage(runtime,entry,ordinary_question=True)
    old=deepcopy((runtime.owner.store.value,service.store.load(),port.state['column_grid']))
    answer=runtime.process_multipage(None,plans,{})
    assert answer['written']==0 and not db.writes
    assert (runtime.owner.store.value,service.store.load(),port.state['column_grid'])==old


@pytest.mark.parametrize('financial',[False,True])
@pytest.mark.parametrize('protected',[False,True])
def test_intake_preparation_then_normal_factory_writer_and_readback(monkeypatch,tmp_path,financial,protected):
    from app import receipt_confirmation_production as preparation
    runtime,_,ai,port,db,_,old,old_request,history,source,raw=opened(monkeypatch,financial=financial)
    settings=SimpleNamespace(spreadsheet_id=runtime.owner.store.spreadsheet_id,
        receipt_drive_folder_id=port.state['config']['folder_id'],processed_drive_folder_id='synthetic-processed-folder')
    observed=dict(id=source['source_id'],name='Synthetic normal receipt',mimeType=source['mime_type'],version=source['version'],parents=[settings.receipt_drive_folder_id],trashed=False)
    monkeypatch.setattr(preparation,'open_context',lambda *_:(settings,runtime.owner.store,db,lambda *_:deepcopy(observed)))
    files=[observed]
    if protected:
        from app.receipt_confirmation import medical_waiting_item,review_id
        held=dict(source_id='synthetic-frozen-medical',version='14',mime_type='image/png',sha256='a'*64)
        whole=deepcopy(runtime.owner.store.value)
        whole.setdefault('confirmation_items',{})[review_id('medical',held)]=medical_waiting_item(held,settings.receipt_drive_folder_id)
        runtime.owner.store.save(whole)
        files=[dict(id=held['source_id'],version='15',mimeType=held['mime_type']),
            dict(id='synthetic-closed-purchase',version='5',mimeType='application/pdf'),observed]
    reader=Mock();reader.files().list().execute.return_value=dict(files=files)
    reader.files().get().execute.side_effect=lambda **_kw:deepcopy(port.flags['drive_metadata_by_id'][source['source_id']])
    monkeypatch.setattr('app.google_clients.read_only_drive_service',lambda:reader)
    monkeypatch.setattr('app.google_clients.download_drive_file',lambda sid,*_:raw if sid==source['source_id'] else pytest.fail('Unexpected source'))
    monkeypatch.setattr(preparation,'evaluate_receipt_privacy',lambda *_:SimpleNamespace(classification='normal',gemini_allowed=True))
    monkeypatch.setattr('app.receipt_hosted.production_authority',lambda *_:runtime.writer.authority)
    plan=tmp_path/'scan.json';env=dict(RECEIPT_SCAN_PLAN=str(plan),RECEIPT_HOSTED_REVIEW_BINDING='synthetic-existing-binding',
        RECEIPT_PARENT_ATTEMPT=runtime.writer.authority.attempt)
    if protected:env['RECEIPT_INTAKE_EXCLUDED_SOURCE_IDS']='["synthetic-closed-purchase"]'
    before=runtime.owner.store.transport.read();result=preparation.execute(env,True)
    assert result['written']==0 and db.calls==0 and runtime.owner.store.transport.read()==before
    scan=json.loads(plan.read_text());assert scan['hosted_receipts'] and not scan['multipage_sources'] and len(scan['sources'])==1
    assert {k:scan['sources'][0][k] for k in source}==source
    from app import drive_receipts as drive
    monkeypatch.setattr(drive,'drive_service',lambda:reader)
    _,answer=drive.process_inbox(settings.receipt_drive_folder_id,runtime,settings.processed_drive_folder_id,approved_sources=scan['sources'])[0]
    if financial:assert answer['accounting_readback_complete'] is True and db.calls==3
    else:assert answer['reason']=='financial_write_off' and db.calls==0
    reader.files().update.assert_not_called()
    assert runtime.owner.read()['requests'][old['request_id']]==old_request and runtime.owner.store.value['receipt_normal_scope_history']==history
    native=runtime.owner.store.transport.read();rows=deepcopy(db.rows);calls=ai.analyze_receipt.call_count
    result=runtime.process_bytes(raw,source['mime_type'],source['source_id'])
    assert result['reason']=='durable_receipt_exists'
    assert runtime.owner.store.transport.read()==native and db.rows==rows and ai.analyze_receipt.call_count==calls
    if protected:
        assert runtime.owner.store.value['confirmation_items'][review_id('medical',held)]['source']==held


def test_intake_preparation_rejects_revoked_parent_before_any_scan_or_native_mutation(monkeypatch,tmp_path):
    from app import receipt_confirmation_production as preparation
    runtime,_,ai,port,db,parent,*_=opened(monkeypatch);parent.fail('receipts')
    settings=SimpleNamespace(spreadsheet_id=runtime.owner.store.spreadsheet_id)
    monkeypatch.setattr(preparation,'open_context',lambda *_:(settings,runtime.owner.store,db,Mock()))
    monkeypatch.setattr('app.receipt_hosted.production_authority',lambda *_:runtime.writer.authority)
    def denied():pytest.fail('Revoked parent must stop before intake')
    monkeypatch.setattr('app.google_clients.read_only_drive_service',denied)
    before=runtime.owner.store.transport.read();plan=tmp_path/'scan.json'
    with pytest.raises(StateError):preparation.execute(dict(RECEIPT_SCAN_PLAN=str(plan),RECEIPT_HOSTED_REVIEW_BINDING='synthetic-existing-binding',
        RECEIPT_PARENT_ATTEMPT=runtime.writer.authority.attempt),True)
    assert runtime.owner.store.transport.read()==before and not plan.exists() and db.calls==ai.analyze_receipt.call_count==0


@pytest.mark.parametrize('mode',['metadata_parent','missing_binding'])
def test_financial_mode_is_not_admitted_by_metadata_parent_or_missing_receiver(monkeypatch,tmp_path,mode):
    from app import receipt_confirmation_production as preparation
    runtime,_,ai,_,db,*_=opened(monkeypatch)
    settings=SimpleNamespace(spreadsheet_id=runtime.owner.store.spreadsheet_id)
    monkeypatch.setattr(preparation,'open_context',lambda *_:(settings,runtime.owner.store,db,Mock()))
    def denied(*_):pytest.fail('This route must not acquire financial authority or scan')
    monkeypatch.setattr(hosted,'production_authority',denied)
    monkeypatch.setattr('app.google_clients.read_only_drive_service',denied)
    plan=tmp_path/'scan.json';env=dict(RECEIPT_SCAN_PLAN=str(plan))
    if mode=='metadata_parent':env.update(RECEIPT_HOSTED_REVIEW_BINDING='synthetic-existing-binding',RECEIPT_REVIEW_ONLY_PARENT_SHA256='a'*64)
    before=runtime.owner.store.transport.read()
    with pytest.raises(StateError):preparation.execute(env,True)
    assert runtime.owner.store.transport.read()==before and not plan.exists() and db.calls==ai.analyze_receipt.call_count==0
