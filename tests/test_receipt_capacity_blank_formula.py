"""Google can omit effectiveValue for a formula whose displayed value is blank."""
from copy import deepcopy
import pytest
from app import receipt_capacity_derived_steps as steps,receipt_review_capacity_cutover as cutover
from app import receipt_review_layout as layout
from test_receipt_capacity_derived_steps import retained_fixture
from test_receipt_hosted_connection import script


def test_blank_formula_value_does_not_block_repair_of_derived_controls(retained_fixture):
    native,config,approval,args,_,port,_,_,db,parent,ai=retained_fixture()
    port.flags['omit_empty_effective_values']=True
    before=deepcopy((db.rows,parent.value,port.state['cases'],port.state['requests']))
    old=deepcopy(native.value[cutover.HISTORY][cutover.digest(config)])
    assert steps.run(native,config,approval,**args)['written']==0
    operation=native.value[cutover.HISTORY][cutover.digest(config)]
    assert steps.guard_record(operation,complete=True)['before_operation']==old
    assert before==(db.rows,parent.value,port.state['cases'],port.state['requests'])
    assert db.calls==ai.analyze_receipt.call_count==0


@pytest.mark.parametrize('fault',[None,'formula_error','editable_formula','owner_memo','quantity_boolean','extra_product'])
def test_only_blank_derived_formula_values_are_accepted(retained_fixture,fault):
    _,_,_,args,_,_,_,plan,_,_,_=retained_fixture()
    before,_,_=args['capture']()
    def row(key):return next(i for i,(_,field)in enumerate(layout.fields())if field==key)
    cell=before['cells'][row(5)][1]
    assert 'formulaValue'in cell['userEnteredValue']
    cell.pop('effectiveValue',None)
    if fault=='formula_error':cell['effectiveValue']={'errorValue':{'type':'REF','message':'Synthetic private error'}}
    elif fault=='editable_formula':before['cells'][row(7)][1]={'userEnteredValue':{'formulaValue':'=""'}}
    elif fault=='owner_memo':before['cells'][row(7)][1]={'userEnteredValue':{'stringValue':'Keep my new memo'}}
    elif fault=='quantity_boolean':before['cells'][row(layout.item_offset(0)+1)][1]={'userEnteredValue':{'boolValue':True}}
    elif fault=='extra_product':before['cells'][row(layout.item_offset(80))][1]={'userEnteredValue':{'stringValue':'Keep my new product'}}
    reply=script([dict(action='capacity_check_captured_inputs',before=before,plan=plan)])
    assert reply['writes']==0
    if fault is None:assert not reply['errors'] and reply['outputs']==[True]
    else:assert reply['errors'] and reply['outputs']==[None]
