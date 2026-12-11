"""Reuse actual native stores/plan/outcome; no live credentials or effects."""
import json
from copy import deepcopy
from hashlib import sha256
from unittest.mock import Mock
from types import SimpleNamespace
import pytest
from test_receipt_analyzed_recovery import fixture
from app import receipt_analyzed_recovery as recovery
from app.receipt_storage import MARKER
from app.page_receipt_model import digest
from app.drive_run_state import StateError


def unwritten_fixture(monkeypatch):
    from app.models import ReceiptResult
    k,ai,db=fixture(monkeypatch);native=k['native'];sid=k['record']['source_id']
    value=deepcopy(native.value);item=value['receipt_hosted_v1']['records'][sid]
    actual=native.test_runtime
    item.update(state='writer_started',native_plan=actual.writer.prepare(ReceiptResult.model_validate(item['parsed']),item['source'],''))
    native.save(value)
    record=k['record'];record.update(schema=recovery.UNWRITTEN,before_root_digest=digest(native.value),
        native_sha256=sha256(native.payload).hexdigest(),storage_marker_sha256=digest(json.loads(native.payload)[MARKER]),record_digest=digest(item))
    record['evidence_reference']=digest({key:v for key,v in record.items()if key!='evidence_reference'})
    return k,ai,db


def test_unwritten_plan_archived_before_new_normal_execution_without_AI(monkeypatch):
    k,ai,db=unwritten_fixture(monkeypatch);native=k['native'];before=deepcopy(native.value)
    assert recovery.reconcile(**dict(k,apply=False))['mode']=='preview'
    result=recovery.reconcile(**k);assert result['native_writes']==result['parent_writes']==1
    assert result['financial_write_requests']==0 and db.calls==ai.analyze_receipt.call_count==0
    sid=k['record']['source_id'];archive=native.value[recovery.HISTORY][digest(k['record'])]
    assert archive['before_record']==before['receipt_hosted_v1']['records'][sid]
    assert archive['before_root_digest']==digest(before) and 'original_storage_marker'not in archive
    after=deepcopy(native.value);del after[recovery.HISTORY];after['receipt_hosted_v1']['records'][sid]=deepcopy(archive['before_record'])
    assert after==before
    assert recovery.reconcile(**k)['native_writes']==0
    answer=native.test_runtime.process_bytes(native.test_raw,'image/png',sid)
    assert answer['status']=='imported'and answer['spending_delta']==answer['additional_expense_rows']==0
    assert db.calls==2 and ai.analyze_receipt.call_count==0


@pytest.mark.parametrize('fault',['extra_intent','plan_change','root_change','observation_change'])
def test_unwritten_recovery_keeps_all_fences(monkeypatch,fault):
    k,_,_=unwritten_fixture(monkeypatch);native=k['native'];sid=k['record']['source_id']
    if fault=='observation_change':k['observe'].return_value['financial_sha256']='f'*64
    else:
        value=deepcopy(native.value)
        if fault=='extra_intent':value['receipt_hosted_v1']['records'][sid]['active_request']='e'*36
        elif fault=='plan_change':value['receipt_hosted_v1']['records'][sid]['native_plan']['parsed']['total']+=1
        else:value['other_changed']=True
        native.save(value)
    counts=native.transport.writes,k['parent'].writes
    with pytest.raises(StateError):recovery.reconcile(**k)
    assert (native.transport.writes,k['parent'].writes)==counts


@pytest.mark.parametrize('effect',['none','partial','written','unexpected'])
def test_real_unwritten_observer_refuses_any_ledger_effect(monkeypatch,effect):
    k,_,db=unwritten_fixture(monkeypatch);native=k['native'];sid=k['record']['source_id'];item=native.value['receipt_hosted_v1']['records'][sid]
    plan=item['native_plan'];metadata=item['source_identity']['owner']
    if effect in {'partial','written'}:
        for step in plan['steps'][:1 if effect=='partial'else 2]:db.rows[step['title']].append(deepcopy(step['row']))
    if effect=='unexpected':db.rows['支出明細'][-1][4]+=1
    monkeypatch.setattr('app.sheets.SheetsDB',lambda *a,**kw:db)
    monkeypatch.setattr('app.receipt_hosted_writer.LedgerReader',lambda db:db)
    catalog={'valueRanges':[{'values':[['header']]},{'values':[['header']]}]}
    grid=[{},[]];monkeypatch.setattr('app.receipt_review_column_cutover.read_grid',lambda owner:grid)
    owner=SimpleNamespace(catalog=lambda:catalog,book_metadata=lambda:{})
    port=SimpleNamespace(normal_scope_status=lambda:dict(registration_enabled=False,backend_enabled=True,stopped=False),pending=lambda:[],
        session=SimpleNamespace(get=lambda *a,**kw:SimpleNamespace(status_code=200,json=lambda:deepcopy(metadata))))
    reader=Mock();reader.files().get().execute.return_value=metadata
    monkeypatch.setattr(recovery,'financial_observation',lambda *a,**kw:{key:k['record'][key]for key in recovery.OBS[:2]})
    if effect=='none':assert recovery.observe_context(SimpleNamespace(spreadsheet_id=native.spreadsheet_id),native,port,owner,reader,object(),k['record'])
    else:
        with pytest.raises(StateError):recovery.observe_context(SimpleNamespace(spreadsheet_id=native.spreadsheet_id),native,port,owner,reader,object(),k['record'])


def test_writer_wrapper_retains_only_allowlisted_cause_class_and_site():
    from app.receipt_execution_diagnostics import failure
    try:
        try:raise TimeoutError('PRIVATE patient or credential')
        except TimeoutError as cause:raise StateError('PRIVATE wrapper')from cause
    except StateError as error:diagnostic=failure(error,phase='owner')
    assert diagnostic==dict(phase='owner',exception_class='TimeoutError')
    assert 'PRIVATE'not in json.dumps(diagnostic)


@pytest.mark.parametrize('lost',['native','parent'])
def test_lost_recovery_response_reads_existing_effect_without_resending(monkeypatch,lost):
    from app.receipt_reimport_production import ReimportStore
    k,_,_=unwritten_fixture(monkeypatch);native=k['native'];parent=k['parent']
    nw,pw=native.transport.writes,parent.writes
    target=native.transport if lost=='native'else parent;target.fail_after=True
    if lost=='parent':
        with pytest.raises(OSError):recovery.reconcile(**k)
    else:assert recovery.reconcile(**k)['native_writes']==1
    target.fail_after=False;k['native']=ReimportStore(native.transport,native.expected_digest,native.spreadsheet_id)
    assert recovery.reconcile(**k)['native_writes']==0
    assert native.transport.writes==nw+1 and parent.writes==pw+1


def test_actual_guard_failure_keeps_no_write_and_safe_cause(monkeypatch):
    from test_receipt_purchase_link import ready
    from app.receipt_execution_diagnostics import failure
    actual,_,_,db,source,raw,*_=ready(monkeypatch)
    old=actual.writer.authority.check;calls=[]
    def check():
        calls.append(True)
        if len(calls)==3:raise TimeoutError('PRIVATE SOURCE')
        return old()
    actual.writer.authority.check=check
    with pytest.raises(StateError,match='receipt_legacy_guard_failed')as raised:actual.process_bytes(raw,source['mime_type'],source['source_id'])
    assert db.calls==0 and actual.owner.store.value['receipt_hosted_v1']['records'][source['source_id']]['state']=='writer_started'
    diagnostic=failure(raised.value,phase='owner')
    assert diagnostic['exception_class']=='TimeoutError'and 'PRIVATE'not in json.dumps(diagnostic)
