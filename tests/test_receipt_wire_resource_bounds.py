"""Reject oversize returned fields locally without dropping receipt details."""
import json
from copy import deepcopy
import pytest
from pydantic import ValidationError
from app.page_receipt_ai import parse_wire_response,response_wire_schema
from test_receipt_wire_quantity import wire


@pytest.mark.parametrize('count',[42,51,100])
def test_long_single_receipt_keeps_every_product_without_optional_item_geometry(count):
    from app.page_receipt_readonly import standalone_page_readings
    from app.page_receipt_model import build_receipt_units,PageUnit
    from test_pdf_intake_authority import page
    value=wire();one=value['receipts'][0];template=one['receipt']['items'][0]
    one['receipt'].update(total=count*10,items=[dict(template,name=f'Product {n}',amount=10,quantity=None) for n in range(count)])
    one['bbox']=[0,0,1000,1000];one['item_boxes']=[]
    before=deepcopy(value)
    parsed=parse_wire_response(json.dumps(value))
    categories=[(template['major_category'],template['minor_category'])]
    readings=standalone_page_readings([parsed,deepcopy(parsed)],categories)
    result=build_receipt_units(PageUnit.model_validate(page()),*readings,categories)
    assert result['status']=='receipts_observed' and len(result['units'])==1
    items=result['units'][0]['parsed']['items']
    assert len(items)==count and sum(i['amount'] for i in items)==count*10
    assert [i['name'] for i in items]==[f'Product {n}' for n in range(count)]
    assert all(i['quantity'] is None for i in items) and value==before
    assert result['units'][0]['accounting_status']=='not_written'


@pytest.mark.parametrize('count',[1,2])
@pytest.mark.parametrize('box',[[1000,68,102],[1000,107,101,893],[0,0,1001,1000],
                               [True,0,10,10],[0,0,10.0,10],[1,2,3,4,5]])
def test_malformed_item_coordinates_are_still_rejected_without_repair(count,box):
    value=wire();value['receipts']=[deepcopy(value['receipts'][0]) for _ in range(count)]
    value['receipts'][0]['item_boxes']=[box];before=deepcopy(value)
    with pytest.raises(ValidationError):parse_wire_response(json.dumps(value))
    assert value==before


@pytest.mark.parametrize('target,field,limit',[
    ('receipt','merchant',100),('receipt','date',32),('receipt','payment_method',50),
    ('receipt','note',300),('item','name',200),('item','major_category',100),
    ('item','minor_category',100),('item','note',300),
])
def test_string_bound_is_local_precise_and_never_truncates(target,field,limit):
    value=wire();receipt=value['receipts'][0]['receipt']
    at=receipt if target=='receipt' else receipt['items'][0]
    at[field]='x'*limit
    parsed=parse_wire_response(json.dumps(value)).receipts[0].receipt
    assert getattr(parsed if target=='receipt' else parsed.items[0],field)==at[field]
    at[field]+='x'
    with pytest.raises(ValidationError) as failed:parse_wire_response(json.dumps(value))
    errors=failed.value.errors(include_input=False,include_context=False,include_url=False)
    assert len(errors)==1 and errors[0]['type']=='string_too_long'
    assert errors[0]['loc']==('receipts',0,'receipt',*((field,) if target=='receipt' else ('items',0,field)))
    assert len(at[field])==limit+1 and receipt['total']==730 and receipt['items'][0]['amount']==730


def test_generation_grammar_omits_unsupported_bounds_but_keeps_field_types():
    schema=response_wire_schema()
    def visit(value):
        if isinstance(value,dict):
            assert not set(value)&{'maxLength','minLength','maxItems','minItems','$ref','$defs'}
            for child in value.values():visit(child)
        elif isinstance(value,list):
            for child in value:visit(child)
    visit(schema)
    item=schema['properties']['receipts']['items']['properties']['receipt']['properties']['items']['items']['properties']
    assert item['name']['type']=='string' and item['amount']['type']=='integer'
    assert any(child.get('type')=='null' for child in item['quantity']['anyOf'])
