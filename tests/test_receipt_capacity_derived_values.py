"""Lossless bounded value pooling, cross-language bytes and stale-data refusal."""
from copy import deepcopy
import json
import pytest
from app import receipt_capacity_derived_values as v,receipt_capacity_derived_steps as s
from app.receipt_review_capacity_restore import snapshot_digest
from app.drive_run_state import StateError
from test_receipt_hosted_connection import script


def example():
    text='='+ '+'.join('INDEX(v,'+str(i)+')'for i in range(1200))
    rule=dict(condition=dict(type='ONE_OF_LIST',values=[dict(userEnteredValue='商品'+str(i))for i in range(100)]),strict=True)
    return dict(text=text,again=text,dataValidation=rule,nested=[dict(dataValidation=deepcopy(rule))],numbers=[-0.0,0.0,1e-7,1.0,True,None,'1'])


def test_pooled_packets_expand_to_exact_values_in_both_languages_and_keep_numeric_bits():
    value=example();before=deepcopy(value);pool={};packet=s.pack_proposal(value,pool)
    assert len(pool)==2 and value==before
    assert s.unpack_proposal(packet,pool)==value
    reply=script([dict(action='capacity_derived_unpack_digest',value=packet,values=pool)])
    assert reply['errors']==[]and reply['writes']==0 and reply['outputs']==[snapshot_digest(value)]
    assert v.references(s.unpack_proposal(packet,raw=True))==set(pool)


def test_new_packet_is_fresh_while_the_first_packet_and_pool_values_stay_unchanged():
    value=example();pool={};first=s.pack_proposal(value,pool);old=deepcopy(pool)
    value['text']+=' + different generated field';second=s.pack_proposal(value,pool)
    assert all(pool[k]==item for k,item in old.items())and len(pool)==3
    assert s.unpack_proposal(first,pool)['text']!=s.unpack_proposal(second,pool)['text']


@pytest.mark.parametrize('fault',['missing','key','archive','value_type'])
def test_missing_or_changed_pool_data_never_silently_substitutes_a_value(fault):
    value=example();pool={};packet=s.pack_proposal(value,pool);key=next(iter(pool))
    if fault=='missing':pool.pop(key)
    elif fault=='key':pool['0'*64]=pool.pop(key)
    elif fault=='archive':pool[key]['sha256']='0'*64
    else:pool[key]=s.pack_proposal(dict(derived_value=123))
    with pytest.raises(StateError):s.unpack_proposal(packet,pool)
    reply=script([dict(action='capacity_derived_unpack_digest',value=packet,values=pool)])
    assert reply['errors']and reply['writes']==0


def test_repeated_generated_formulas_are_stored_once_across_distinct_step_packets():
    value=example();pool={};packets=[s.pack_proposal(dict(value,index=i),pool)for i in range(12)]
    raw=[s.pack_proposal(dict(value,index=i))for i in range(12)]
    size=lambda item:len(json.dumps(item,ensure_ascii=False,separators=(',',':')).encode())
    assert size(dict(values=pool,packets=packets))<size(raw)/2
    assert all(s.unpack_proposal(p,pool)['index']==i for i,p in enumerate(packets))


def test_empty_validation_object_is_preserved_without_inventing_a_rule_or_reference():
    pool={};value=dict(dataValidation={},untouched=None);packet=s.pack_proposal(value,pool)
    assert pool=={}and s.unpack_proposal(packet,pool)==value


@pytest.mark.parametrize('value',[None,[],False,'repair'])
def test_malformed_repair_selector_cannot_fall_through_to_ordinary_structural_cutover(value):
    env=dict(GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps({s.KEY:value}))
    with pytest.raises(StateError):s.selection(env,dict(receiver_lifecycle='pause_and_resume'))
