"""Existing payment cell -> actual Script freeze -> existing purchase writer."""
from copy import deepcopy
import json

import pytest

from app import receipt_review_cases as review,receipt_review_layout as layout
from app.drive_run_state import StateError
from test_receipt_column_layout import ordinary,ColumnScriptReview,warning_rule,warning_cells
from test_receipt_hosted_connection import script
from test_receipt_purchase_link import ready


def registered_row(entry):
    row=review.make_row(entry,capacity=layout.MAX_ITEMS)
    row[8]='register:'+entry['request_id']
    return row


def test_payment_is_optional_frozen_and_script_python_identical_without_changing_old_snapshots():
    entry=ordinary(1);old=deepcopy(entry);row=registered_row(entry)
    original=review.snapshot_from_row(row,entry);saved=json.dumps(original,sort_keys=True)
    row[103]='au PAY'
    snapshot=review.snapshot_from_row(row,entry)
    assert script([dict(action='snapshot',row=row,entry=entry)])['outputs']==[snapshot]
    assert snapshot['inputs']['payment_method']=='au PAY'
    assert snapshot['inputs']['items']==original['inputs']['items']
    assert review.validate_snapshot(snapshot,entry)['state']=='検証済み・未記帳'
    assert review.validate_snapshot(original,entry)['state']=='検証済み・未記帳'
    assert json.dumps(original,sort_keys=True)==saved and entry==old
    damaged=deepcopy(snapshot);damaged['inputs']['payment_method']='PayPay'
    with pytest.raises(ValueError,match='snapshot_input_version_mismatch'):review.validate_snapshot(damaged,entry)


@pytest.mark.parametrize('value',['=1',' =1',None,123,' ','au\nPAY','x'*201])
def test_invalid_payment_never_becomes_a_frozen_request(value):
    entry=ordinary(1);row=registered_row(entry);row[103]=value
    with pytest.raises(ValueError,match='payment_method_invalid'):review.snapshot_from_row(row,entry)
    assert script([dict(action='snapshot',row=row,entry=entry)])['errors']==['payment_method_invalid']


def test_other_general_purpose_fields_and_old_eight_slot_contract_stay_closed():
    entry=ordinary(1);row=registered_row(entry);row[103]='au PAY';row[99]='2026-01-03'
    with pytest.raises(StateError,match='general_fields_changed'):review.snapshot_from_row(row,entry)
    assert script([dict(action='snapshot',row=row,entry=entry)])['errors']==['review_purpose_general_fields_changed']
    old=review.make_row(entry);old[8]='register:'+entry['request_id']
    snapshot=review.snapshot_from_row(old,entry);wire=json.dumps(snapshot,sort_keys=True)
    assert 'payment_method'not in snapshot['inputs']
    assert review.validate_snapshot(snapshot,entry)['financial_write_count']==0
    assert json.dumps(snapshot,sort_keys=True)==wire


def test_real_normal_factory_links_owner_corrected_payment_once_and_keeps_original_analysis(monkeypatch):
    actual,ai,port,db,source,raw,expense,_=ready(monkeypatch,mismatch=True)
    ai.analyze_receipt.return_value.payment_method='Smart Code'
    assert actual.process_bytes(raw,source['mime_type'],source['source_id'])['status']=='needs_review'
    before=deepcopy(db.rows);original=deepcopy(actual.owner.read()['records'][source['source_id']]['parsed'])
    entry=port.lookup_source(source['source_id'],source['sha256'])
    port.register_case(entry,dict(payment='au PAY'),{0:['Synthetic item',1,100,'食費','食品','商品','指定なし','採用',False]})
    frozen=deepcopy(port.read(entry['request_id'])['row'])
    result=actual.register(entry['request_id'])
    assert result['state']=='記帳済み'and result['exact_readback']and db.calls==2
    record=actual.owner.read()['records'][source['source_id']]
    assert record['parsed']==original and record['native_plan']['parsed']['payment_method']=='au PAY'
    assert record['native_readback']['linked_expense_id']==expense[0]
    assert record['native_readback']['spending_delta']==record['native_readback']['additional_expense_rows']==0
    assert db.rows['支出明細']==before['支出明細']
    assert db.rows['レシート'][:-1]==before['レシート']and db.rows['取込データ'][:-1]==before['取込データ']
    assert port.read(entry['request_id'])['row'][:7]==frozen[:7]
    with pytest.raises(StateError,match='registration_replay'):actual.register(entry['request_id'])
    assert db.calls==2 and ai.analyze_receipt.call_count==1


@pytest.mark.parametrize('payment',['現金','PayPay','SmartCode'])
def test_user_payment_label_preserves_purchase_identity_and_existing_expense(monkeypatch,payment):
    actual,ai,port,db,source,raw,expense,_=ready(monkeypatch,mismatch=True)
    ai.analyze_receipt.return_value.payment_method='Smart Code'
    assert actual.process_bytes(raw,source['mime_type'],source['source_id'])['status']=='needs_review'
    before=deepcopy(db.rows);original=deepcopy(actual.owner.read()['records'][source['source_id']]['parsed'])
    entry=port.lookup_source(source['source_id'],source['sha256'])
    port.register_case(entry,dict(payment=payment),{0:['Synthetic item',1,100,'食費','食品','商品','指定なし','採用',False]})
    result=actual.register(entry['request_id'])
    assert result['state']=='記帳済み' and result['exact_readback'] and db.calls==2
    record=actual.owner.read()['records'][source['source_id']]
    assert record['parsed']==original and record['native_plan']['parsed']['payment_method']==payment
    assert record['native_readback']['linked_expense_id']==expense[0]
    assert record['native_readback']['spending_delta']==record['native_readback']['additional_expense_rows']==0
    assert db.rows['支出明細']==before['支出明細']
    assert db.rows['レシート'][:-1]==before['レシート'] and db.rows['取込データ'][:-1]==before['取込データ']


def test_existing_registration_maintenance_exposes_only_payment_warning_and_keeps_all_inputs():
    port=ColumnScriptReview();entry=ordinary(1)
    port.state['protections']=[warning_rule()];port.intake(entry,review.make_row(entry))
    grid=deepcopy(port.state['column_grid']);catalog=deepcopy(port.state['cases'])
    row=[key for _,key in layout.fields()].index(103)
    port.call(dict(action='registration_disable'));port.call(dict(action='registration_enable'))
    assert port.state['column_grid']==grid and port.state['cases']==catalog
    assert (row,1)in warning_cells(port.state['protections'][0])
    color=port.state['column_cells'][str(row+1)+':2']['userEnteredFormat']['backgroundColor']
    assert color==dict(red=1,green=.97,blue=.83)
