"""Synthetic actual stores/fences; no credentials, network or financial writer."""
import base64,json
from copy import deepcopy
from hashlib import sha256
from unittest.mock import Mock
import pytest

from app import receipt_analyzed_recovery as recovery
from app.receipt_storage import MARKER,SCHEMA as STORAGE,encode_root
from app.receipt_reimport_production import ReimportStore,encoded
from app.receipt_review_cases import make_case
from app.receipt_review_snapshot import candidate_rows
from app.receipt_source_identity import initial_capture
from app.utils import canonical_hash
from app.drive_run_state import StateBinding,StateError
from app.production_ledger import initial_ledger,ProductionLedger
from app.page_receipt_model import digest
from test_receipt_purchase_link import ready
from test_receipt_reimport_production import MemoryTransport


def fixture(monkeypatch):
    actual,ai,port,db,source,raw,_,_=ready(monkeypatch)
    ai.analyze_receipt.return_value.payment_method='au PAY支払'
    native=actual.owner.store;root=deepcopy(native.value);root[MARKER]=dict(schema=STORAGE)
    source=dict(source,classification='normal',transaction_kind='purchase')
    parsed=ai.analyze_receipt.return_value.model_dump();iid='receipt:'+source['source_id']
    row=[iid,'synthetic stamp','receipt',source['source_id'],parsed['date'],parsed['merchant'],parsed['total'],parsed['payment_method'],
         '要確認','',canonical_hash(parsed),'existing_receipt_duplicate']
    from app.models import ReceiptResult
    entry=make_case(source,row,candidate_rows(iid,row[10],ReceiptResult.model_validate(parsed)),db.categories())
    metadata=port.flags['drive_metadata_by_id'][source['source_id']]
    identity=initial_capture(source,[metadata,metadata],[metadata,metadata])
    old=dict(source=source,state='review_started',entry=entry,parsed=parsed,source_identity=identity)
    root['receipt_hosted_v1']['records'][source['source_id']]=old
    transport=MemoryTransport(encoded(encode_root(root)));transport.binding=native.transport.binding
    fresh=ReimportStore(transport,native.expected_digest,native.spreadsheet_id)
    native.__dict__.update(fresh.__dict__)
    native.test_runtime=actual;native.test_raw=raw
    binding=StateBinding('production_run','synthetic-sheet','synthetic-folder','synthetic-parent')
    initial=initial_ledger(binding);parent=MemoryTransport(initial);ledger=ProductionLedger(parent,binding)
    ledger.begin('receipts','d'*32);ledger.fail('receipts')
    record=dict(schema=recovery.SCHEMA,failed_run=123,failed_sha='a'*40,parent_sha256=sha256(parent.read()).hexdigest(),parent_attempt='d'*32,
        native_sha256=sha256(native.payload).hexdigest(),storage_marker_sha256=digest(json.loads(native.payload)[MARKER]),source_id=source['source_id'],record_digest=digest(old),
        initial_parent_exact_b64=base64.b64encode(initial).decode(),registration_enabled=False,
        **{k:str(i+1)*64 for i,k in enumerate(recovery.OBS)})
    record['evidence_reference']=digest(record)
    return dict(native=native,parent=parent,binding=binding,record=record,
        observe=Mock(return_value={k:record[k]for k in recovery.OBS}),guard=Mock(),apply=True,
        operator=dict(run_id=456,sha='b'*40,attempt=1)),ai,db


def test_restore_only_analyzed_stage_preserves_analysis_entry_uuid_and_old_parent(monkeypatch):
    k,ai,db=fixture(monkeypatch);native=k['native'];before=deepcopy(native.value);old_parent=k['parent'].read();writes=native.transport.writes
    assert recovery.reconcile(**dict(k,apply=False))['mode']=='preview'
    assert native.transport.writes==writes
    result=recovery.reconcile(**k);assert result['native_writes']==result['parent_writes']==1
    assert result['financial_write_requests']==result['AI_requests']==0
    after=deepcopy(native.value);archive=after.pop(recovery.HISTORY)[digest(k['record'])]
    assert archive['before_record']==before['receipt_hosted_v1']['records'][k['record']['source_id']]
    assert base64.b64decode(archive['original_parent_exact_b64'])==old_parent
    after['receipt_hosted_v1']['records'][k['record']['source_id']]['state']='review_started';assert after==before
    parent=json.loads(old_parent);parent['generation']+=1;parent['sources']['receipts'].update(phase='ready',attempt='',error='')
    assert json.loads(k['parent'].read())==parent and ai.analyze_receipt.call_count==db.calls==0
    recovery.guard_history(native.value)


@pytest.mark.parametrize('change',['financial_sha256','financial_metadata_sha256','ui_sha256','source_identity_sha256','intent','other_busy','parent','entry'])
def test_any_unresolved_effect_or_changed_observation_stops_before_writes(monkeypatch,change):
    k,_,_=fixture(monkeypatch);native=k['native'];sid=k['record']['source_id']
    if change in recovery.OBS:k['observe'].return_value[change]='f'*64
    elif change=='parent':k['parent'].payload+=b' '
    else:
        value=deepcopy(native.value)
        if change=='intent':value['receipt_hosted_v1']['records'][sid]['native_plan']={}
        elif change=='entry':value['receipt_hosted_v1']['records'][sid]['entry']['request_id']='e'*36
        else:
            item=deepcopy(value['receipt_hosted_v1']['records'][sid]);item['source'].update(source_id='synthetic-other-source',sha256='f'*64);item['state']='ai_started'
            value['receipt_hosted_v1']['records']['synthetic-other-source']=item
        native.save(value)
        k['record']['native_sha256']=sha256(native.payload).hexdigest()
        k['record']['record_digest']=digest(native.value['receipt_hosted_v1']['records'][sid])
        k['record']['evidence_reference']=digest({key:v for key,v in k['record'].items()if key!='evidence_reference'})
    nw=native.transport.writes;pw=k['parent'].writes
    with pytest.raises((StateError,ValueError)):recovery.reconcile(**k)
    assert native.transport.writes==nw and k['parent'].writes==pw


@pytest.mark.parametrize('fault',['native_after','parent_after'])
def test_unknown_saved_effect_is_completed_by_readback_without_rewriting_it(monkeypatch,fault):
    k,_,_=fixture(monkeypatch);native=k['native'];parent=k['parent'];n=native.transport.writes;p=parent.writes
    setattr(native.transport if fault=='native_after'else parent,'fail_after',True)
    if fault=='parent_after':
        with pytest.raises(OSError):recovery.reconcile(**k)
    else:
        # Existing native.save resolves this exact lost acknowledgement by
        # reading the saved payload; it does not send the write again.
        assert recovery.reconcile(**k)['native_writes']==1
    transport=native.transport;transport.fail_after=False;parent.fail_after=False
    k['native']=ReimportStore(transport,native.expected_digest,native.spreadsheet_id)
    result=recovery.reconcile(**k)
    assert result['native_writes']==0 and transport.writes==n+1 and parent.writes==p+1
    assert ai_free(k['native'])


def test_reconciled_analysis_reaches_real_purchase_writer_without_second_AI(monkeypatch):
    k,ai,db=fixture(monkeypatch);native=k['native'];entry=deepcopy(native.value['receipt_hosted_v1']['records'][k['record']['source_id']]['entry'])
    expenses=deepcopy(db.rows['支出明細']);recovery.reconcile(**k)
    answer=native.test_runtime.process_bytes(native.test_raw,'image/png',k['record']['source_id'])
    assert answer['status']=='imported'and answer['spending_delta']==answer['additional_expense_rows']==0
    assert db.calls==2 and db.rows['支出明細']==expenses and ai.analyze_receipt.call_count==0
    record=native.value['receipt_hosted_v1']['records'][k['record']['source_id']]
    assert record['entry']==entry and record['state']=='posted'
    assert native.test_runtime.process_bytes(native.test_raw,'image/png',k['record']['source_id'])['reason']=='durable_receipt_exists'
    assert db.calls==2 and ai.analyze_receipt.call_count==0


def test_original_compressed_bytes_survive_different_producer_header(monkeypatch):
    k,_,_=fixture(monkeypatch);native=k['native'];wire=json.loads(native.payload)
    for archive in wire[MARKER]['archives']:
        data=bytearray(base64.b64decode(archive['data_b64']));data[9]=3
        archive['data_b64']=base64.b64encode(data).decode()
    native.transport.payload=encoded(wire)
    k['native']=ReimportStore(native.transport,native.expected_digest,native.spreadsheet_id)
    k['record']['native_sha256']=sha256(k['native'].payload).hexdigest()
    k['record']['storage_marker_sha256']=digest(wire[MARKER])
    k['record']['evidence_reference']=digest({key:v for key,v in k['record'].items()if key!='evidence_reference'})
    recovery.reconcile(**k)
    assert recovery.reconcile(**k)['native_writes']==0
    recovery.guard_history(k['native'].value)


@pytest.mark.parametrize('ghost',['catalog','request','header','metadata'])
def test_intake_ghosts_are_not_treated_as_no_effect(monkeypatch,ghost):
    k,_,_=fixture(monkeypatch);entry=k['native'].value['receipt_hosted_v1']['records'][k['record']['source_id']]['entry']
    catalog={'valueRanges':[{'values':[['header'],['other-case','other-source','','','{"source":"purpose-specific"}','','other-request']]},{'values':[['header']]}]};data={};grid=[{},[{'sheets':[{'data':[data]}]}]]
    recovery.intake_absent(catalog,grid,entry)
    if ghost=='catalog':catalog['valueRanges'][0]['values'].append([entry['case_id'],entry['source']['source_id'],'','',json.dumps(entry),'',entry['request_id']])
    if ghost=='request':catalog['valueRanges'][1]['values'].append([entry['request_id']])
    if ghost=='header':data.update(startRow=0,rowData=[{'values':[{'userEnteredValue':{'stringValue':entry['case_id']}}]}])
    if ghost=='metadata':data['columnMetadata']=[{'developerMetadata':[{'metadataKey':'receipt_review_case_column_v1','metadataValue':entry['case_id']}]}]
    with pytest.raises(StateError,match='intake_exists'):recovery.intake_absent(catalog,grid,entry)


def ai_free(native):
    archive=next(iter(native.value[recovery.HISTORY].values()))
    return archive['AI_replayed']is False and archive['financial_effects']is False
