"""Archived evidence and native manual-route compatibility after write retirement."""
from copy import deepcopy
from hashlib import sha256
import json
from types import SimpleNamespace

import pytest

from app import receipt_draft_reconciliation as d,receipt_review_purposes as p
from app.drive_run_state import StateError
from app.receipt_hosted import KEY
from app.receipt_reimport_production import target_snapshot,digest as manifest_digest
from app.receipt_legacy_posting import planner,ConfirmationView,manual_plan
from app.receipt_review_migration import prepare_manual
from test_receipt_purpose_owner import manual_rig,review_only_plan


def rig(monkeypatch):
    runtime,transport,ai,port,db,args,parent,first,_,case=manual_rig(monkeypatch)
    manifest=deepcopy(runtime.owner.store.value['manifest'])
    manifest.update(folder_id='synthetic-folder-b',owner_email='owner@synthetic.invalid')
    runtime.owner.store.expected_digest=manifest_digest(manifest)
    value=deepcopy(runtime.owner.store.value);value['manifest']=manifest;runtime.owner.store.save(value)
    second=deepcopy(case);sid='synthetic-second-draft';iid='receipt:'+sid;other_raw=b'synthetic second original'
    e=second['evidence'];e['current_source'].update(source_id=sid,sha256=sha256(other_raw).hexdigest())
    e['review_row'][0]=iid;e['import_rows'][0][0]=iid;e['import_rows'][0][3]=sid
    second.update(legacy_id=iid,evidence_digest=p.digest(e))
    imported=e['import_rows'][0]
    db.rows['レシート'].append(['R-'+sid,imported[4],imported[5],imported[6],imported[7],
        'https://drive.google.com/file/d/'+sid+'/view','要確認','old-time',imported[11]])
    db.rows['取込データ'].append(deepcopy(imported));db.rows['要確認'].append(deepcopy(e['review_row'])+['']*5)
    before=target_snapshot(planner(ConfirmationView(db,db)).tables(),sid)
    second_entry=prepare_manual(second,before,db.categories(),ownership=[])
    entries=[first,second_entry];plan=review_only_plan(runtime,first);plan['entries']=deepcopy(entries);plan['digest']=p.digest(entries)
    value=deepcopy(runtime.owner.store.value);value[KEY]['review_only_plan']=plan;runtime.owner.store.save(value)
    assert runtime.process_pending()==0 and runtime.last_staged_count==2
    from app.production_ledger import ProductionLedger,initial_ledger
    from test_receipt_reimport_production import MemoryTransport
    parent=ProductionLedger(MemoryTransport(initial_ledger(parent.binding)),parent.binding)
    for row in port.state['ui']:
        row[9:18]=['Synthetic A',1,500,'食費','食品','商品','指定なし','採用',False]
        row[18:27]=['Synthetic B',1,868,'食費','食品','商品','指定なし','採用',False]
        row[110]='一般（非医療）';row[7]='Retained owner memo'
    for row in db.rows['要確認'][1:]:
        for n in (7,9):row[n]='Synthetic regenerated display '+str(n)
        row[16]=d.OLD_RECEIPT_BLOCK
    tables=planner(ConfirmationView(db,db)).tables();changes=[];sources=[]
    for entry in entries:
        current=deepcopy(entry['source']);current['version']=str(int(current['version'])+1)
        new=d.replacement(entry,current,target_snapshot(tables,current['source_id']))
        changes.append(dict(before_entry=entry,after_entry=new,before_ui=deepcopy(next(r for r in port.state['ui'] if r[0]==entry['case_id'])),
            validation=dict(state='validated_unposted',duplicate_expense_ids=[])))
        sources.append(dict(id=current['source_id'],version=current['version'],sha256Checksum=current['sha256'],mimeType=current['mime_type'],
            size='100',parents=['synthetic-folder-b'],owners=[dict(emailAddress='owner@synthetic.invalid')],trashed=False))
    native=runtime.owner.store;native.transport.binding=SimpleNamespace(file_id='synthetic-native-state')
    record=dict(schema=d.SCHEMA,native_sha256=sha256(native.payload).hexdigest(),parent_sha256=sha256(parent.payload).hexdigest(),
        financial_sha256='a'*64,financial_metadata_sha256='b'*64,ui_sha256='c'*64,sources=sources,changes=changes,
        confirmed_no_original_edits=True,evidence_reference='synthetic owner no-edit witness and independently preserved raw proof')
    config=json.loads(port.state['properties']['RECEIPT_REVIEW_CONFIG_JSON']);config['enabled']=False
    port.state['config']=config
    port.state['properties']['RECEIPT_REVIEW_CONFIG_JSON']=json.dumps(config)
    port.state['properties']['RECEIPT_REVIEW_REGISTER_ENABLED']='false'
    calls=[];fault={}
    args={}
    return native,record,args,port,db,parent,ai,calls,fault


@pytest.mark.parametrize('field',['version','hash','source_id','classification','judgment','old_note','import','expense'])
def test_replacement_rejects_real_identity_judgment_and_accounting_changes(monkeypatch,field):
    _,record,_,_,_,_,_,_,_=rig(monkeypatch);old=record['changes'][0]['before_entry']
    source=deepcopy(record['changes'][0]['after_entry']['source']);before=json.loads(record['changes'][0]['after_entry']['native_snapshot_json'])['before']
    if field=='version':source['version']=old['source']['version']
    elif field in {'hash','source_id','classification'}:source[{'hash':'sha256'}.get(field,field)]='changed'
    elif field=='judgment':before['review_rows'][0][11]='Changed owner judgment'
    elif field=='old_note':before['review_rows'][0][15]='Changed owner note'
    elif field=='import':before['import_rows'][0][10]='d'*64
    else:before['expense_rows']=[['existing expense']]
    with pytest.raises(StateError):d.replacement(old,source,before)


@pytest.mark.parametrize('field',['request_id','draft','categories','source_hash'])
def test_record_cannot_change_nonce_drafts_categories_or_original_hash(monkeypatch,field):
    native,record,args,port,db,parent,ai,calls,fault=rig(monkeypatch)
    new=record['changes'][0]['after_entry']
    if field=='request_id':new['request_id']='11111111-1111-4111-8111-111111111111'
    elif field=='draft':new['draft']['note']='Replacement draft'
    elif field=='categories':new['categories'].append('その他｜未分類')
    else:new['source']['sha256']='f'*64
    with pytest.raises(StateError):d.validate_record(record)
    assert calls==[] and d.HISTORY not in native.value and db.calls==ai.analyze_receipt.call_count==0


@pytest.mark.parametrize('apply',[False,True])
def test_retired_packet_is_rejected_before_constructing_IO(monkeypatch,tmp_path,apply):
    from app import production_source as source
    from unittest.mock import Mock
    path=tmp_path/'existing-scan-plan.json';path.write_text(json.dumps(dict(sources=[],multipage_sources=[],hosted_receipts=True,review_only=True)))
    env=dict(RECEIPT_CONFIRMATION_BINDING='existing',RECEIPT_SCAN_PLAN=str(path),
        GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(dict(review_draft_reconciliation=dict(synthetic='fixed approved record'))))
    for k,v in env.items():monkeypatch.setenv(k,v)
    monkeypatch.setattr(source,'SheetsDB',Mock())
    monkeypatch.setattr(source,'read_only_sheets_service',Mock())
    monkeypatch.setattr(source,'make_receipt_pipeline',Mock(side_effect=AssertionError('AI factory forbidden')))
    settings=SimpleNamespace(validate=Mock(),spreadsheet_id='synthetic-financial-sheet')
    with pytest.raises(ValueError,match='receipt_draft_reconciliation_retired'):
        source.receipts(settings,apply=apply)
    source.SheetsDB.assert_not_called()
    source.make_receipt_pipeline.assert_not_called()


def reviewed_payment(record,port,db):
    change=record['changes'][0];old=change['before_entry'];proof=json.loads(change['after_entry']['native_snapshot_json'])
    imported=proof['before']['import_rows'][0]
    expense=deepcopy(db.rows['支出明細'][1]);expense[0]='synthetic-reviewed-payment'
    expense[1]=imported[4];expense[2]=imported[5];expense[4]=imported[6];expense[7]='PayPay';expense[8]='PayPay'
    expense[9]='';expense[10]='paypay:synthetic-reviewed';expense[12]='active'
    payment=deepcopy(imported);payment[0]=expense[10];payment[2]='PayPay';payment[3]='synthetic-reviewed';payment[7]='PayPay';payment[8]='auto_expense';payment[9]=expense[0]
    db.rows['支出明細'].append(expense);db.rows['取込データ'].append(payment)
    witness=dict(owner_same_payment=True,expense_row=deepcopy(expense),import_row=deepcopy(payment),decision_reference='Synthetic owner same-purchase decision; no additional expense')
    change['after_entry']=d.replacement(old,change['after_entry']['source'],proof['before'],existing_payment=witness)
    change['before_ui'][103]='PayPay';port.state['ui'][0][103]='PayPay'
    change['validation']=dict(state='validated_unposted',duplicate_expense_ids=[])
    # The unreviewed other case still must hold on this candidate.
    record['changes'][1]['validation']=dict(state='existing_duplicate_hold',duplicate_expense_ids=[expense[0]])
    return expense,payment


def test_explicit_same_payment_uses_existing_link_planner_without_new_expense(monkeypatch):
    native,record,args,port,db,parent,ai,calls,fault=rig(monkeypatch)
    expense,payment=reviewed_payment(record,port,db);before=deepcopy(db.rows)
    assert d.validate_record(record)==record
    entry=record['changes'][0]['after_entry'];row=deepcopy(port.state['ui'][0]);row[81:96]=p.machine(entry);row[8]='register:'+entry['request_id']
    result=manual_plan(entry,p.validate_snapshot(p.snapshot_from_row(row,entry),entry),db,db)
    assert result['state']=='検証済み・未記帳' and not any(t=='支出明細' for t,r in result['native_plan'])
    assert next(r for t,r in result['native_plan'] if t=='取込データ')[9]==expense[0]
    assert db.rows==before and db.calls==ai.analyze_receipt.call_count==0


@pytest.mark.parametrize('field',['owner','expense_amount','expense_id','receipt_owner','payment_import','payment_date','current_expense','input_date','input_merchant'])
def test_same_payment_witness_never_bypasses_existing_payment_or_input_binding(monkeypatch,field):
    native,record,args,port,db,parent,ai,calls,fault=rig(monkeypatch)
    expense,payment=reviewed_payment(record,port,db);change=record['changes'][0]
    entry=deepcopy(change['after_entry']);proof=json.loads(entry['native_snapshot_json']);w=proof['evidence']['verified_existing_payment']
    if field=='owner':w['owner_same_payment']=False
    elif field=='expense_amount':w['expense_row'][4]+=1
    elif field=='expense_id':w['expense_row'][0]='another-expense'
    elif field=='receipt_owner':w['expense_row'][9]='R-already-owned'
    elif field=='payment_import':w['import_row'][0]='paypay:another'
    elif field=='payment_date':w['import_row'][4]='2025-01-01'
    elif field=='current_expense':db.rows['支出明細'][-1][5]='Changed category'
    proof['evidence_digest']=p.digest(proof['evidence']);entry['native_snapshot_json']=json.dumps(proof,ensure_ascii=True,sort_keys=True,separators=(',',':'))
    entry['native_ref']['snapshot_digest']=p.digest(proof);entry['baseline_digest']=p.digest({k:v for k,v in entry.items() if k not in {'request_id','baseline_digest'}})
    row=deepcopy(change['before_ui']);row[81:96]=p.machine(entry);row[8]='register:'+entry['request_id']
    if field=='input_date':row[99]='2025-01-01'
    elif field=='input_merchant':row[100]='Another merchant'
    before=deepcopy(db.rows)
    with pytest.raises((StateError,ValueError)):manual_plan(entry,p.validate_snapshot(p.snapshot_from_row(row,entry),entry),db,db)
    assert db.rows==before and db.calls==ai.analyze_receipt.call_count==0


@pytest.mark.parametrize('payment_label',['現金','Smart Code','不明'])
def test_same_payment_witness_does_not_require_matching_receipt_payment_label(monkeypatch,payment_label):
    native,record,args,port,db,parent,ai,calls,fault=rig(monkeypatch)
    expense,payment=reviewed_payment(record,port,db);change=record['changes'][0]
    entry=change['after_entry'];row=deepcopy(change['before_ui'])
    row[81:96]=p.machine(entry);row[8]='register:'+entry['request_id'];row[103]=payment_label
    before=deepcopy(db.rows)
    result=manual_plan(entry,p.validate_snapshot(p.snapshot_from_row(row,entry),entry),db,db)
    assert result['state']=='検証済み・未記帳' and not any(t=='支出明細' for t,r in result['native_plan'])
    assert next(r for t,r in result['native_plan'] if t=='取込データ')[9]==expense[0]
    assert db.rows==before and db.calls==ai.analyze_receipt.call_count==0


@pytest.mark.parametrize('change',['none','digest','invalid_base64','trailing','oversize'])
def test_existing_secret_record_compression_is_bounded_and_hash_verified(monkeypatch,change):
    import base64,zlib
    _,record,_,_,_,_,_,_,_=rig(monkeypatch)
    packed=d.pack_record(record)
    if change=='digest':packed['record_digest']='e'*64
    elif change=='invalid_base64':packed['record_b64z']='!invalid!'
    elif change=='trailing':packed['record_b64z']=base64.b64encode(base64.b64decode(packed['record_b64z'])+b'trailing').decode()
    elif change=='oversize':packed['record_b64z']=base64.b64encode(zlib.compress(b' '*180001)).decode()
    env=dict(GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(dict(review_draft_reconciliation=packed)))
    if change=='none':assert d.configuration(env)==record
    else:
        with pytest.raises(StateError):d.configuration(env)


def test_retired_owner_RPC_cannot_make_any_transport_request():
    from unittest.mock import Mock
    from app.receipt_hosted_review import OwnerReviewPort
    port=OwnerReviewPort(Mock(),'synthetic-script-id','synthetic-deployment-id')
    with pytest.raises(StateError,match='receipt_review_command_forbidden'):
        port._execute('receiptHostedReconcileDrafts',[{}])
    port.session.post.assert_not_called()


def test_retired_Script_writer_is_absent_but_live_legacy_result_formula_remains():
    from pathlib import Path
    text=(Path(__file__).resolve().parents[1]/'apps-script/receipt-validation/Hosted.gs').read_text('utf8')
    assert 'function receiptHostedReconcileDrafts('not in text
    assert 'function receiptHostedDraftReplacement_('not in text
    assert 'function receiptHostedDraftResultFormula_('in text
