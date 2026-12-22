"""Reject oversize returned fields locally without dropping receipt details."""
import json
import pytest
from pydantic import ValidationError
from app.page_receipt_ai import parse_wire_response,response_wire_schema
from test_receipt_wire_quantity import wire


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
