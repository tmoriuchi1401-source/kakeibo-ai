"""External omitted quantity must not become a fabricated count of one."""
from copy import deepcopy
import json
import pytest
from app.page_receipt_ai import parse_wire_response,response_wire_schema,wire_value
from app.receipt_plan.models import ReceiptItem
from test_standalone_receipt_page import readings,candidate,CATEGORIES
from app.page_receipt_readonly import standalone_page_readings
from app.receipt_item_review import fields,evaluate


def wire():return wire_value(readings()[0])


@pytest.mark.parametrize('quantity',[None,1,2,0.2])
def test_wire_preserves_explicit_quantity_and_line_amount(quantity):
    value=wire();item=value['receipts'][0]['receipt']['items'][0]
    item['quantity']=quantity
    parsed=parse_wire_response(json.dumps(value)).receipts[0].receipt.items[0]
    assert parsed.quantity==quantity and parsed.amount==730


def test_omitted_wire_quantity_is_unknown_and_historical_model_default_stays_one():
    value=wire();item=value['receipts'][0]['receipt']['items'][0];item.pop('quantity')
    assert parse_wire_response(json.dumps(value)).receipts[0].receipt.items[0].quantity is None
    assert ReceiptItem.model_validate(item).quantity==1
    schema=response_wire_schema()
    qty=schema['properties']['receipts']['items']['properties']['receipt']['properties']['items']['items']['properties']['quantity']
    assert 'default' not in qty and any(c.get('type')=='null' for c in qty['anyOf'])


def test_two_omissions_do_not_create_false_structure_disagreement_or_multiply_amount():
    value=wire();value['receipts'][0]['receipt']['items'][0].pop('quantity')
    first=parse_wire_response(json.dumps(value));second=parse_wire_response(json.dumps(value))
    pair=standalone_page_readings([first,second],CATEGORIES)
    _,record=candidate(pair)
    result=evaluate(record,fields(record),CATEGORIES)
    assert result['status']=='ready_to_confirm' and result['parsed']['items'][0]['quantity'] is None
    assert result['item_sum']==730 and result['parsed']['total']==730


def test_missing_and_explicit_quantity_still_disagree_even_when_totals_match():
    missing=wire();missing['receipts'][0]['receipt']['items'][0].pop('quantity')
    explicit=deepcopy(missing);explicit['receipts'][0]['receipt']['items'][0]['quantity']=1
    pair=standalone_page_readings([parse_wire_response(json.dumps(v)) for v in (missing,explicit)],CATEGORIES)
    _,record=candidate(pair)
    result=evaluate(record,fields(record),CATEGORIES)
    assert 'reread_item_structure_changed' in result['issues']
    assert result['status']!='ready_to_confirm'
