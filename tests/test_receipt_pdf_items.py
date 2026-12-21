"""Native Unit -> 40 cells -> existing item validator, without granting proof."""
from copy import deepcopy
import json
import pytest
from app import receipt_pdf_items as codec
from app.drive_run_state import StateError
from test_pdf_intake_runner import rig


@pytest.mark.parametrize('proof_change',['none','untyped','candidate','input','identity','matching'])
def test_legacy_structure_gate_requires_exact_existing_typed_confirmation(proof_change):
    from dataclasses import replace,asdict
    from app import receipt_item_review as review
    from app.receipt_item_confirmation import ConfirmedItems
    from app.page_receipt_model import digest
    runner,key,uid,db=rig(item_count=1)
    legacy=deepcopy(runner.store.load()['pages'][key]['units'][uid]['candidate']['record']['legacy'])
    legacy['hard_issues']=['reread_item_structure_changed','replay_item_structure_changed','reread_total_changed']
    legacy.pop('candidate_digest');legacy['candidate_digest']=digest(legacy)
    record=review.prepare(legacy,db.categories());before=deepcopy(record)
    current=review.fields(record);current.update(action='記帳する',amount=100)
    current['items'][0]['category']='食費｜食料品'
    proof=ConfirmedItems('synthetic-request',record['digest'],'synthetic-snapshot',digest(current),
        digest(record['legacy']['identity']),'synthetic-owner',1,'synthetic-authority')
    if proof_change=='none':proof=None
    elif proof_change=='untyped':proof=asdict(proof)
    elif proof_change in {'candidate','input','identity'}:proof=replace(proof,**{proof_change+'_digest':'0'*64})
    result=review.evaluate(record,current,db.categories(),confirmation=proof)
    from app.receipt_plan.items import evaluate as evaluate_plan
    assert evaluate_plan(record,current,db.categories(),confirmation=proof)==result
    assert result['status']=='needs_review' and 'reread_total_changed' in result['issues']
    for issue in ('reread_item_structure_changed','replay_item_structure_changed'):
        assert (issue in result['issues'])==(proof_change!='matching')
    assert record==before and not db.writes


@pytest.mark.parametrize('count',[1,8,9,38,40,41])
def test_all_native_item_ids_and_values_round_trip_or_capacity_hold_without_writes(count):
    runner,key,uid,db=rig(item_count=count);before=deepcopy(runner.store.load());unit=before['pages'][key]['units'][uid]
    if count>40:
        with pytest.raises(ValueError,match='capacity'):codec.project(uid,unit)
    else:
        view=codec.project(uid,unit)
        assert len(view['cells'])==360 and len(view['item_ids'])==count
        assert view['item_ids']==[i['item_id'] for i in unit['candidate']['record']['items']]
        assert len(json.dumps(view,ensure_ascii=True))<40000
        inputs=dict(items=deepcopy(view['cells']),date='2026-10-07',merchant='Synthetic shop',amount=count*100,
            payment='現金',note='',action='原本と全商品を確認')
        result=codec.to_native_snapshot(uid,unit,view['digest'],inputs,db.categories())
        assert len(result['snapshot']['items'])==count and result['unit_binding']['item_identities']==view['item_ids']
        assert result['validation']['item_sum']==count*100
        assert result['financial_write_count']==0 and result['posting_authority'] is result['ai_authority'] is False
    assert runner.store.load()==before and not db.writes


def test_zero_items_is_not_replaced_with_a_total_line():
    with pytest.raises(ValueError,match='items_required'):codec.project('original-native-unit',dict(candidate=None))


def test_legacy_eight_slot_payload_cannot_silently_truncate_a_large_unit():
    runner,key,uid,db=rig(item_count=38);unit=runner.store.load()['pages'][key]['units'][uid];view=codec.project(uid,unit)
    inputs=dict(items=view['cells'][:72],date='2026-10-07',merchant='',amount=3800,payment='',note='',action='原本と全商品を確認')
    with pytest.raises(ValueError,match='input_required'):codec.to_native_snapshot(uid,unit,view['digest'],inputs,db.categories())
    assert not db.writes


def test_sensitive_page_keeps_native_history_without_prefilling_parser_products(monkeypatch):
    from test_receipt_pdf_review import setup_pdf
    from app.receipt_purpose_owner import make_pdf_case
    from app import receipt_review_purposes as p
    runtime,_,ai,_,accounting,_,_,service,_,db,_=setup_pdf(monkeypatch,'pdf_accounting')
    data=service.store.load();key=next(k for k,r in data['pages'].items() if r['units']);uid=next(iter(data['pages'][key]['units']))
    data['pages'][key]['page']['clearly_sensitive']=True
    monkeypatch.setattr(service.store,'load',lambda:deepcopy(data))
    service.read_categories=db.categories;entry=make_pdf_case(service,'pdf_accounting',uid)
    assert entry['hold_reason']=='native_pdf_sensitive_manual_connection_required'
    assert json.loads(entry['native_snapshot_json'])['items_view'] is None
    assert p.make_row(entry)[9:81]==['']*72
    assert service.store.load()==data and ai.analyze_receipt.call_count==accounting.calls==0


@pytest.mark.parametrize('change',['exclude','added','kind','target','bound_unit','view'])
def test_unsupported_structure_or_changed_binding_is_held_without_dropping_items(change):
    runner,key,uid,db=rig(item_count=9);unit=runner.store.load()['pages'][key]['units'][uid];view=codec.project(uid,unit)
    inputs=dict(items=deepcopy(view['cells']),date='2026-10-07',merchant='Synthetic shop',amount=900,payment='',note='',action='原本と全商品を確認')
    if change=='exclude':inputs['items'][7]='除外'
    if change=='added':inputs['items'][9*9]='Added product'
    if change=='kind':inputs['items'][5]='値引き'
    if change=='target':inputs['items'][6]='商品2'
    if change=='bound_unit':uid='another-native-unit'
    if change=='view':view['digest']='0'*64
    before=deepcopy(runner.store.load())
    with pytest.raises((StateError,ValueError)):codec.to_native_snapshot(uid,unit,view['digest'],inputs,db.categories())
    assert runner.store.load()==before and not db.writes


@pytest.mark.parametrize('quantity',[2,0.125])
def test_quantity_edit_retains_identity_and_amount_but_requires_bound_confirmation(quantity):
    runner,key,uid,db=rig(item_count=9);unit=runner.store.load()['pages'][key]['units'][uid];view=codec.project(uid,unit)
    inputs=dict(items=deepcopy(view['cells']),date='2026-10-07',merchant='Synthetic shop',amount=900,
        payment='',note='',action='原本と全商品を確認')
    inputs['items'][1]=quantity;before=deepcopy(unit)
    result=codec.to_native_snapshot(uid,unit,view['digest'],inputs,db.categories())
    assert result['snapshot']['items'][0]['quantity']==quantity
    assert result['validation']['parsed']['items'][0]['quantity']==quantity
    assert result['validation']['item_sum']==900
    assert 'human_structure_confirmation_required' in result['validation']['issues']
    from app import receipt_item_review as native
    from app.receipt_plan import items as plan
    current=native.check_snapshot(result['snapshot'],native.card(unit['candidate']['record'],categories=db.categories()))
    assert plan.evaluate(unit['candidate']['record'],current,db.categories())==result['validation']
    assert result['unit_binding']['item_identities']==view['item_ids'] and unit==before and not db.writes


@pytest.mark.parametrize('quantity',[True,0,-1,1.0001,'2',None,float('nan'),float('inf')])
def test_invalid_quantity_cannot_reach_native_validation(quantity):
    runner,key,uid,db=rig(item_count=1);unit=runner.store.load()['pages'][key]['units'][uid];view=codec.project(uid,unit)
    inputs=dict(items=deepcopy(view['cells']),date='2026-10-07',merchant='',amount=100,
        payment='',note='',action='原本と全商品を確認')
    inputs['items'][1]=quantity
    with pytest.raises((StateError,ValueError)):codec.to_native_snapshot(uid,unit,view['digest'],inputs,db.categories())
    assert not db.writes


@pytest.mark.parametrize('count',[1,9,39,40])
def test_explicit_tax_obeys_existing_forty_item_capacity_without_mutating_unit(count):
    runner,key,uid,db=rig(item_count=count);unit=runner.store.load()['pages'][key]['units'][uid];view=codec.project(uid,unit)
    net=count*100;tax=net*8//100
    inputs=dict(items=deepcopy(view['cells']),date='2026-10-07',merchant='',amount=net+tax,
        payment='',note=f'原本の外税：税抜{net}円／税率8%／税額{tax}円／税込{net+tax}円',action='原本と全商品を確認')
    before=deepcopy(unit)
    if count==40:
        with pytest.raises(ValueError,match='capacity'):codec.to_native_snapshot(uid,unit,view['digest'],inputs,db.categories())
    else:
        result=codec.to_native_snapshot(uid,unit,view['digest'],inputs,db.categories())
        assert len(result['snapshot']['items'])==count and len(result['validation']['parsed']['items'])==count+1
        assert result['validation']['item_sum']==net+tax
        assert 'human_structure_confirmation_required' in result['validation']['issues']
    assert unit==before and not db.writes


def test_pdf_total_formula_uses_shared_input_clause_with_current_column_identity(monkeypatch):
    import re
    from app import receipt_review_layout as layout
    from app import receipt_review_purposes as purposes
    from app.receipt_purpose_owner import make_pdf_case
    from test_receipt_pdf_review import setup_pdf
    from test_receipt_column_layout import script
    *_,service,_,db,_=setup_pdf(monkeypatch,'pdf_accounting')
    service.read_categories=db.categories
    uid=next(uid for page in service.store.load()['pages'].values() for uid in page['units'])
    entry=make_pdf_case(service,'pdf_accounting',uid)
    row=layout.expand(purposes.make_row(entry),entry)
    column=layout.to_column(row,entry)
    outputs=script([dict(action='column_to',row=row,entry=entry),
        dict(action='column_from',column=column,entry=entry),
        dict(action='column_formulas',entry=entry)])['outputs']
    assert outputs[:2]==[column,row]
    formula,difference,_=outputs[2]
    assert len(formula)<50000 and 'COLUMN()' in formula and '原本の外税' in formula
    # Evaluate the generated purpose predicate, rather than assuming its right
    # operand has the same representation as the human-readable Sheet cell.
    guards=re.findall(r'SWITCH\(INDEX\(\$(\d+):\$\1,1,COLUMN\(\)\),(.*?)\)="([^"]+)"',formula)
    assert len(guards)==1
    sheet_row,arguments,right=guards[0]
    pairs=json.loads('['+arguments+']')
    mapping=dict(zip(pairs[:-1:2],pairs[1:-1:2]));default=pairs[-1]
    assert mapping=={label:code for code,label in layout.PURPOSE_LABELS.items()} and default==''
    assert column[int(sheet_row)-1]==layout.PURPOSE_LABELS[entry['purpose']]
    assert mapping.get(column[int(sheet_row)-1],default)==right
    for code,label in layout.PURPOSE_LABELS.items():
        assert (mapping.get(label,default)==right)==(code=='ACCOUNTING_POST')
    assert mapping.get('unrecognized purpose',default)!=right
    assert 'COLUMN()' in difference


def test_claimed_unit_stays_fenced_and_hold_does_not_mint_confirmation_proof():
    runner,key,uid,db=rig(item_count=1);unit=runner.store.load()['pages'][key]['units'][uid];view=codec.project(uid,unit)
    inputs=dict(items=deepcopy(view['cells']),date='2026-10-07',merchant='',amount=100,payment='',note='retained',action='保留する')
    result=codec.to_native_snapshot(uid,unit,view['digest'],inputs,db.categories())
    assert result['validation']['status']=='held' and result['native_apply'] is False
    unit['intent']={'status':'claimed'}
    with pytest.raises(StateError,match='unknown_no_retry'):codec.project(uid,unit)


def test_preparation_without_claim_is_not_reported_as_unknown_or_silently_replaced():
    runner,key,uid,db=rig(item_count=3);unit=runner.store.load()['pages'][key]['units'][uid]
    unit['candidate']['posting']={'snapshot':{'old':'retained'},'parsed':{},'plan_digest':'a'*64,'unit_binding':{}}
    before=deepcopy(unit)
    with pytest.raises(StateError,match='existing_confirmation'):codec.project(uid,unit)
    assert unit==before and unit['intent'] is None and unit['posting_authority'] is None


@pytest.mark.parametrize('count',[1,8,9,38,40,41,42,100])
def test_actual_column_script_registration_uses_complete_native_unit_and_same_result(monkeypatch,count):
    from app.receipt_purpose_owner import make_pdf_case
    from test_receipt_pdf_review import setup_pdf,PDF_RAW
    from test_receipt_column_layout import ColumnScriptReview
    from test_receipt_hosted import restored
    from app import receipt_review_layout as layout
    from app import receipt_review_purposes as p
    from test_receipt_column_layout import script
    runtime,transport,ai,old,accounting,args,parent,service,_,db,meta=setup_pdf(monkeypatch,'pdf_accounting',item_count=count)
    service.read_categories=db.categories;service.item_capacity=layout.MAX_ITEMS
    uid=next(uid for r in service.store.load()['pages'].values() for uid in r['units'])
    entry=make_pdf_case(service,'pdf_accounting',uid)
    port=ColumnScriptReview();port.state['config']=old.state['config'];runtime.review=port;args['review']=port
    receiver=json.loads(port.state['properties']['RECEIPT_REVIEW_CONFIG_JSON']);receiver.update(old.state['config'])
    port.state['properties']['RECEIPT_REVIEW_CONFIG_JSON']=json.dumps(receiver)
    monkeypatch.setattr('test_receipt_column_layout.RAW',PDF_RAW)
    before=deepcopy((service.store.load(),db.data,parent.value));runtime.stage_native(entry)
    if count>layout.MAX_ITEMS:
        assert entry['hold_reason']=='native_pdf_unit_item_capacity'
        with pytest.raises(StateError,match='display_only_hold'):port.register_case(entry,dict(action='原本と全商品を確認'))
    else:
        assert not entry['hold_reason']
        view=json.loads(entry['native_snapshot_json'])['items_view']
        assert layout.item_keys(entry)[:count]==view['item_ids']
        # Both codecs independently round-trip the exact full item projection.
        row=layout.expand(p.make_row(entry),entry)
        assert script([dict(action='column_to',row=row,entry=entry)])['outputs'][0]==layout.to_column(row,entry)
        port.register_case(entry,dict(action='原本と全商品を確認'))
        frozen=deepcopy(port.read(entry['request_id'])['row'][:7])
        result=restored(runtime,transport,args).register(entry['request_id'])
        assert result['state']=='検証済み・未記帳' and result['financial_write_count']==0
        assert port.read(entry['request_id'])['row'][:7]==frozen
        assert len(json.loads(frozen[5])['inputs']['items'])==layout.MAX_ITEMS*layout.ITEM_WIDTH
    assert (service.store.load(),db.data,parent.value)==before
    assert not db.writes and ai.analyze_receipt.call_count==accounting.calls==0


@pytest.mark.parametrize('changed_field',['name','amount','both'])
def test_original_candidate_item_edits_require_same_frozen_confirmation(changed_field):
    from app import receipt_item_review as native
    from app.receipt_plan import items as plan
    from app.receipt_item_confirmation import ConfirmedItems
    from app.page_receipt_model import digest
    runner,key,uid,db=rig(item_count=1)
    unit=runner.store.load()['pages'][key]['units'][uid];before=deepcopy(unit)
    record=unit['candidate']['record'];assert 'review_evidence'not in record
    view=codec.project(uid,unit)
    inputs=dict(items=deepcopy(view['cells']),date='2026-10-07',merchant='Synthetic shop',amount=100,
                payment='不明',note='',action='原本と全商品を確認')
    inputs['items'][3:5]=['食費','食料品']
    if changed_field in {'name','both'}:inputs['items'][0]='Original-confirmed corrected product'
    if changed_field in {'amount','both'}:inputs['items'][2]=90;inputs['amount']=90
    first=codec.to_native_snapshot(uid,unit,view['digest'],inputs,db.categories())
    assert first['validation']['status']=='needs_review'
    assert 'human_structure_confirmation_required'in first['validation']['issues']
    current=native.check_snapshot(first['snapshot'],native.card(record,categories=db.categories()))
    proof=ConfirmedItems('synthetic-owner-request',record['digest'],digest(first['snapshot']),digest(current),
                         digest(record['legacy']['identity']),'synthetic-owner',1,'synthetic-authority')
    result=codec.to_native_snapshot(uid,unit,view['digest'],inputs,db.categories(),confirmation=proof)
    assert result['validation']['status']=='ready_to_confirm'
    assert result['validation']==plan.evaluate(record,current,db.categories(),confirmation=proof)
    assert result['validation']['parsed']['items'][0]['name']==inputs['items'][0]
    assert result['validation']['item_sum']==inputs['amount']
    assert result['unit_binding']['item_identities']==view['item_ids']
    assert result['posting_authority']is False and result['financial_write_count']==0
    assert unit==before and not db.writes


@pytest.mark.parametrize('changed_digest',['candidate','snapshot','input','identity'])
def test_edited_item_confirmation_cannot_be_reused_for_another_input(changed_digest):
    from dataclasses import replace
    from app import receipt_item_review as native
    from app.receipt_item_confirmation import ConfirmedItems
    from app.page_receipt_model import digest
    runner,key,uid,db=rig(item_count=1);unit=runner.store.load()['pages'][key]['units'][uid]
    record=unit['candidate']['record'];view=codec.project(uid,unit)
    inputs=dict(items=deepcopy(view['cells']),date='2026-10-07',merchant='',amount=90,
                payment='不明',note='',action='原本と全商品を確認')
    inputs['items'][2:5]=[90,'食費','食料品']
    first=codec.to_native_snapshot(uid,unit,view['digest'],inputs,db.categories())
    current=native.check_snapshot(first['snapshot'],native.card(record,categories=db.categories()))
    proof=ConfirmedItems('synthetic-owner-request',record['digest'],digest(first['snapshot']),digest(current),
                         digest(record['legacy']['identity']),'synthetic-owner',1,'synthetic-authority')
    proof=replace(proof,**{changed_digest+'_digest':'0'*64})
    with pytest.raises(StateError,match='registered_confirmation_changed'):
        codec.to_native_snapshot(uid,unit,view['digest'],inputs,db.categories(),confirmation=proof)
    assert not db.writes
