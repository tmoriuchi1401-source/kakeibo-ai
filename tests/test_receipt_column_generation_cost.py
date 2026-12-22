"""Derived controls must not perform a remote settings read per item/field."""
from test_receipt_capacity_migration import fixture
from test_receipt_capacity_decoration import active
from test_receipt_hosted_connection import script


def test_hundred_item_decoration_has_bounded_property_reads_and_keeps_all_controls():
    before,entries,_,_=fixture(42)
    reply=script([dict(action='column_property_get_count'),
        dict(action='capacity_decoration_plan',before=before,entries=entries),
        dict(action='column_property_get_count')],properties=active())
    assert reply['errors']==[]and reply['writes']==0
    start,plan,end=reply['outputs']
    assert 0<end-start<100
    assert len(plan['formulaData'])==1
    assert sum(row[0]is not None for row in plan['formulaData'][0]['values'])==4
