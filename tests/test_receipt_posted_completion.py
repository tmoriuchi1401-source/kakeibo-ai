"""Existing actual Script/owner protocol, registry and native writer; no Cloud."""
import base64,json
from copy import deepcopy
from hashlib import sha256
from unittest.mock import Mock
import pytest
from app import receipt_posted_completion as c,receipt_normal_pdf_posting as normal
from app.page_receipt_model import digest
from app.drive_run_state import StateBinding,StateError
from app.production_ledger import ProductionLedger,initial_ledger
from test_receipt_reimport_production import MemoryTransport
from test_receipt_normal_pdf_posting import setup

def fixture(monkeypatch):
    runtime,bridge,entry,service,db,accounting,ai,_=setup(monkeypatch)
    old_registry=deepcopy(service.store.load());original_observe=normal.observe_financial
    def fail_after_native(current):
        if db.writes:raise StopIteration('synthetic missing navigation dependency')
        return original_observe(current)
    monkeypatch.setattr(normal,'observe_financial',fail_after_native)
    with pytest.raises(StopIteration):runtime.register(entry['request_id'])
    monkeypatch.setattr(normal,'observe_financial',original_observe)
    native=runtime.owner.store;rid=entry['request_id'];plan=native.value['receipt_hosted_v1']['requests'][rid]['posting']['plan']
    binding=StateBinding('production_run',native.spreadsheet_id,'synthetic-folder','synthetic-parent')
    initial=initial_ledger(binding);parent=MemoryTransport(initial);ledger=ProductionLedger(parent,binding)
    ledger.begin('receipts','c'*32);ledger.fail('receipts')
    def observe():
        fin=original_observe(runtime);registry=service.store.load();row=runtime.review.read(rid)['row']
        displayed='記帳済み（読戻し確認済み）'if row[7]=='記帳済み'else '記帳照合中'
        cells=[{'values':[{},dict(userEnteredValue={'stringValue':entry['case_id']},effectiveValue={'stringValue':entry['case_id']})]}]+[{}]*7+[
            {'values':[{},dict(userEnteredValue={'formulaValue':'=synthetic_result()'},effectiveValue={'stringValue':displayed})]}]
        grid=[{'sheets':[dict(properties=dict(sheetId=1),data=[dict(rowData=cells)])]}]
        catalog={'valueRanges':[{},dict(values=[['Synthetic header'],row]),{}]};book={}
        return dict(financial=fin,registry=registry,book=book,grid=grid,catalog=catalog,financial_sha256=fin['financial_sha256'],
            financial_metadata_sha256=fin['financial_metadata_sha256'],registry_sha256=digest(registry),ui_sha256=digest(dict(book=book,grid=grid,catalog=catalog)),
            parent_sha256=sha256(parent.read()).hexdigest(),source_binding_digest=plan['source_binding_digest'])
    seen=observe();record=dict(schema=c.SCHEMA,failed_run=123,failed_sha='a'*40,parent_attempt='c'*32,initial_parent_exact_b64=base64.b64encode(initial).decode(),
        request_id=rid,before_unit=old_registry['pages'][plan['page_key']]['units'][plan['unit_id']],native_sha256=sha256(native.payload).hexdigest(),
        **{k:seen[k]for k in c.HASHES if k!='native_sha256'})
    record['evidence_reference']=digest(record)
    return dict(record=record,native=native,parent=parent,binding=binding,port=runtime.review,db=db,store=service.store,observe=observe,guard=Mock(),apply=True,
        operator=dict(run_id=456,sha='b'*40,attempt=1)),runtime,bridge,db,ai

def test_existing_effect_finishes_ui_and_parent_without_any_financial_replay(monkeypatch):
    k,runtime,bridge,db,ai=fixture(monkeypatch);writes=deepcopy(db.writes);registry=deepcopy(k['store'].load());raw=k['parent'].read();old=deepcopy(k['native'].value)
    assert c.reconcile(**dict(k,apply=False))['mode']=='preview'
    assert k['native'].value==old and k['parent'].read()==raw and db.writes==writes
    result=c.reconcile(**k);assert result['financial_write_requests']==0 and result['already_posted_rows']==6
    assert k['store'].load()==registry and db.writes==writes and ai.analyze_receipt.call_count==0
    rid=k['record']['request_id'];after=k['native'].value
    assert after['receipt_hosted_v1']['requests'][rid]['posting']['phase']=='complete'
    assert json.loads(k['port'].read(rid)['row'][8])['state']=='記帳済み'
    assert bridge.calls.count('claim')==bridge.calls.count('writing')==bridge.calls.count('finish')==1
    after=deepcopy(after);after.pop(c.HISTORY);after['receipt_hosted_v1']['requests'][rid]=old['receipt_hosted_v1']['requests'][rid];assert after==old
    parent=json.loads(raw);parent['generation']+=1;parent['sources']['receipts'].update(phase='ready',attempt='',error='')
    assert json.loads(k['parent'].read())==parent
    with pytest.raises(StateError):c.reconcile(**k)
    assert db.writes==writes

@pytest.mark.parametrize('change',['partial','registry','source','ui','parent','native','record'])
def test_unexplained_or_partial_effect_never_finishes_or_releases(monkeypatch,change):
    k,_,bridge,db,_=fixture(monkeypatch);original=k['observe']
    if change=='partial':db.data['支出明細'].pop()
    elif change in {'registry','source','ui'}:
        key={'registry':'registry_sha256','source':'source_binding_digest','ui':'ui_sha256'}[change]
        def observed():
            x=original();x[key]='f'*64;return x
        k['observe']=observed
    elif change=='parent':k['parent'].payload+=b' '
    elif change=='native':k['native'].payload+=b' '
    else:k['record']['failed_run']+=1
    raw=k['parent'].read();root=k['native'].payload;writes=deepcopy(db.writes)
    with pytest.raises((StateError,AssertionError)):c.reconcile(**k)
    assert k['parent'].read()==raw and k['native'].payload==root and db.writes==writes and 'finish'not in bridge.calls

def test_lost_finish_reply_never_repeats_native_write_or_releases_parent(monkeypatch):
    k,_,bridge,db,_=fixture(monkeypatch);finish=k['port'].finish
    def lost(*args):finish(*args);raise TimeoutError()
    monkeypatch.setattr(k['port'],'finish',lost);raw=k['parent'].read();writes=deepcopy(db.writes)
    with pytest.raises(TimeoutError):c.reconcile(**k)
    assert k['parent'].read()==raw and db.writes==writes and bridge.calls.count('finish')==1
    with pytest.raises(StateError):c.reconcile(**k)
    assert bridge.calls.count('finish')==1 and db.writes==writes

def test_route_reuses_existing_parent_reconciliation_entry(monkeypatch):
    from app import receipt_parent_recovery as route
    called=Mock(return_value=dict(success=True));monkeypatch.setattr(c,'run_from_environment',called)
    env=dict(GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(dict(receipt_parent_reconciliation=dict(schema=c.SCHEMA))))
    assert route._run_from_environment(env,apply=False)==dict(success=True)
    called.assert_called_once_with(env,apply=False)

def test_receiver_processing_count_is_only_the_exact_already_written_target(monkeypatch):
    k,_,_,_,_=fixture(monkeypatch);status=k['port'].status();binding=k['port'].binding
    normal=dict(registration_enabled=True,backend_enabled=True,stopped=False,binding=status['binding'])
    catalog=k['observe']()['catalog'];assert status['processing_count']==1
    c.receiver_ready(k['record'],catalog,status,normal,dict(source_verified=True),binding,[])
    other=deepcopy(catalog);other['valueRanges'][1]['values'].append(['another']+['']*6+['検証中'])
    with pytest.raises(StateError):c.receiver_ready(k['record'],other,status,normal,dict(source_verified=True),binding,[])
    with pytest.raises(StateError):c.receiver_ready(k['record'],catalog,status,normal,dict(source_verified=False),binding,[])

def test_environment_entry_uses_the_existing_initialized_owner_port(monkeypatch):
    from types import SimpleNamespace
    from app import receipt_parent_recovery as route,receipt_confirmation_production as context
    from app import receipt_hosted_review as review,receipt_pdf_review,google_clients,drive_run_state,aupay_card_window_preview
    k,runtime,_,db,_=fixture(monkeypatch);native=k['native'];config=deepcopy(runtime.review.binding)
    unbound=review.OwnerReviewPort(runtime.review.session,config['script_id'],config['deployment_id'])
    assert not hasattr(unbound,'binding')
    monkeypatch.setattr(review,'_open_port',Mock(return_value=(unbound,config)))
    monkeypatch.setattr(review,'open_registration_observer',Mock(return_value=Mock()))
    settings=SimpleNamespace(spreadsheet_id=native.spreadsheet_id,receipt_drive_folder_id=config['folder_id'])
    monkeypatch.setattr(context,'open_context',Mock(return_value=(settings,native,db,Mock())))
    monkeypatch.setattr(receipt_pdf_review,'open_reviews',Mock(return_value=runtime.purpose_services._get('pdf')))
    monkeypatch.setattr(google_clients,'read_only_drive_service',Mock());monkeypatch.setattr(google_clients,'read_only_sheets_service',Mock())
    forbidden=Mock(side_effect=AssertionError('Preview cannot construct a writable client'))
    monkeypatch.setattr(google_clients,'drive_service',forbidden)
    monkeypatch.setattr(drive_run_state,'DriveStateTransport',Mock(return_value=k['parent']))
    monkeypatch.setattr(aupay_card_window_preview,'GitHub',Mock());monkeypatch.setattr(route,'execution_guard',Mock())
    def reconcile(**kwargs):
        assert kwargs['port']is unbound and unbound.binding==config and kwargs['db']is db and kwargs['apply']is False
        return dict(success=True,mode='preview',financial_write_requests=0)
    monkeypatch.setattr(c,'reconcile',reconcile)
    env=dict(MANUAL_SCOPE='receipt_confirmation',MANUAL_MODE='preview',GITHUB_RUN_ID='456',GITHUB_SHA='b'*40,
        KAKEIBO_STATE_FOLDER_ID='synthetic-folder',KAKEIBO_RUN_LEDGER_FILE_ID='synthetic-parent',PDF_INTAKE_CONFIG_FILE_ID='synthetic-config',
        GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(dict(receipt_parent_reconciliation=k['record'])))
    root=native.payload;parent=k['parent'].read();writes=deepcopy(db.writes)
    assert c.run_from_environment(env,apply=False)==dict(success=True,mode='preview',financial_write_requests=0)
    assert native.payload==root and k['parent'].read()==parent and db.writes==writes
    forbidden.assert_not_called()
