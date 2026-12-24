"""Untouched-candidate inspection cannot register, approve, rearm or write."""
from copy import deepcopy
import json
import pytest
from app import receipt_normal_candidate as candidate,receipt_review_purposes as p,receipt_review_layout as layout
from app.page_receipt_model import digest
from app.drive_run_state import StateError
from app.receipt_purpose_owner import make_pdf_case
from test_receipt_pdf_review import setup_pdf,PDF_RAW
from test_receipt_column_layout import ColumnScriptReview


def rig(monkeypatch):
    runtime,_,ai,old,accounting,_,parent,service,_,db,_=setup_pdf(monkeypatch,'pdf_accounting',classification='normal')
    service.read_categories=db.categories
    page=next(r for r in service.store.load()['pages'].values() if r['units']);uid=next(iter(page['units']))
    entry=make_pdf_case(service,'pdf_accounting',uid)
    port=ColumnScriptReview();port.state['config']=old.state['config'];runtime.review=port
    config=json.loads(port.state['properties']['RECEIPT_REVIEW_CONFIG_JSON']);config.update(old.state['config'])
    port.state['properties']['RECEIPT_REVIEW_CONFIG_JSON']=json.dumps(config)
    monkeypatch.setattr('test_receipt_column_layout.RAW',PDF_RAW)
    runtime.stage_native(entry)
    request=runtime.owner.read()['requests'][entry['request_id']]
    return runtime,port,entry,request,page,db,ai,accounting,parent


def observation(port,entry):
    return port.call(dict(action='hosted',command=dict(action='observe_candidate',request_id=entry['request_id'])))


def test_actual_owner_script_inspects_default_input_without_fabricating_registration(monkeypatch):
    runtime,port,entry,request,page,db,ai,accounting,parent=rig(monkeypatch)
    before=deepcopy((port.state,runtime.owner.store.value,page,db.data,parent.value))
    observed=observation(port,entry)
    assert observed['untouched'] is True
    snapshot=candidate.automatic_snapshot(entry,observed)
    assert snapshot['schema']=='receipt-review-automatic-v1' and 'approval_method' not in snapshot['inputs']
    assert candidate.check_automatic_snapshot(snapshot,entry)==snapshot
    result=candidate.inspect_inputs(entry,request,observed,next(iter(page['units'].values())),page['page'],db.categories())
    assert result['posting_authority'] is False and result['financial_write_count']==0
    assert result['parsed']['total']==730 and len(result['parsed']['items'])==2
    assert (port.state,runtime.owner.store.value,page,db.data,parent.value)==before
    assert not db.writes and ai.analyze_receipt.call_count==accounting.calls==0
    assert len(port.state['requests'])==1


@pytest.mark.parametrize('field',[7,8,99,100,101,103,107,9,10,11])
def test_any_owner_input_is_preserved_and_excludes_automatic_adoption(monkeypatch,field):
    _,port,entry,request,page,db,_,_,_=rig(monkeypatch)
    col=port.state['column_grid'][0].index(entry['case_id'])
    at=next(i for i,(_,key) in enumerate(layout.fields()) if key==field or field==99 and key=='date'
        or field==100 and key=='merchant' or field==101 and key=='amount')
    port.state['column_grid'][at][col]='Owner draft'
    before=deepcopy(port.state)
    observed=observation(port,entry)
    assert observed['untouched'] is False
    with pytest.raises(StateError):candidate.inspect_inputs(entry,request,observed,next(iter(page['units'].values())),page['page'],db.categories())
    assert port.state==before and not db.writes


def test_same_effective_value_formula_is_not_untouched_input(monkeypatch):
    _,port,entry,_,_,db,_,_,_=rig(monkeypatch)
    col=port.state['column_grid'][0].index(entry['case_id'])
    at=next(i for i,(_,key) in enumerate(layout.fields()) if key==9)
    cell=port.state['column_cells'].setdefault(str(at+1)+':'+str(col+1),{})
    cell['userEnteredValue']=dict(formulaValue='="牛乳"')
    before=deepcopy(port.state);observed=observation(port,entry)
    assert observed['untouched'] is False and observed['formula_inputs']==1
    assert port.state==before and not db.writes


def test_registered_case_is_not_adopted_or_rearmed(monkeypatch):
    _,port,entry,_,_,db,_,_,_=rig(monkeypatch)
    port.register_case(entry,dict(action='原本と全商品を確認'));before=deepcopy(port.state)
    with pytest.raises(StateError,match='owned'):observation(port,entry)
    assert port.state==before and not db.writes


def test_automatic_intent_keeps_original_uuid_and_a_separate_nonhuman_phase(monkeypatch):
    from app.receipt_purpose_owner import check_request
    from app.pdf_intake_authority import page_key
    _,port,entry,request,page,db,_,_,_=rig(monkeypatch)
    before=deepcopy((port.state,request,page,db.data))
    intent=candidate.prepare_intent(entry,request,observation(port,entry),next(iter(page['units'].values())),
        page['page'],db.categories(),page_key=page_key(page['page']))
    reserved=candidate.automatic_request(intent);check_request(reserved,entry['request_id'])
    assert reserved['phase']=='automatic' and reserved['state']=='started' and 'result' not in reserved
    assert reserved['automatic']['before_request']==request and reserved['automatic']['entry']['request_id']==entry['request_id']
    assert intent['native_plan']['item_count']==2 and intent['native_plan']['total']==730
    assert (port.state,request,page,db.data)==before and not db.writes


@pytest.mark.parametrize('change',['phase','uuid','snapshot','amount','plan','fake_completion','human_phase'])
def test_malformed_automatic_intent_does_not_validate_as_a_request(monkeypatch,change):
    from app.receipt_purpose_owner import check_request
    from app.pdf_intake_authority import page_key
    _,port,entry,request,page,db,_,_,_=rig(monkeypatch)
    intent=candidate.prepare_intent(entry,request,observation(port,entry),next(iter(page['units'].values())),
        page['page'],db.categories(),page_key=page_key(page['page']))
    reserved=candidate.automatic_request(intent);bad=reserved['automatic']
    if change=='phase':bad['phase']='unknown-made-complete'
    elif change=='uuid':bad['entry']['request_id']='00000000-0000-4000-8000-000000000000'
    elif change=='snapshot':bad['snapshot']['inputs']['cells'][7]='Invented approval'
    elif change=='amount':bad['parsed']['total']+=1
    elif change=='plan':bad['native_plan']['operations'][1]['rows'][0][4]+=1
    elif change=='fake_completion':reserved.update(state='complete',result=dict(state='記帳済み'))
    else:reserved['phase']='registration'
    with pytest.raises(StateError):check_request(reserved,entry['request_id'])
    assert not db.writes


def claim_rig(monkeypatch):
    from hashlib import sha256
    from types import SimpleNamespace
    from app.receipt_reimport_production import digest as manifest_digest
    from app.pdf_intake_authority import page_key
    runtime,port,entry,request,page,db,ai,accounting,parent=rig(monkeypatch)
    intent=candidate.prepare_intent(entry,request,observation(port,entry),next(iter(page['units'].values())),
        page['page'],db.categories(),page_key=page_key(page['page']))
    intent['phase']='claim_started';native=runtime.owner.store;whole=deepcopy(native.value)
    config=json.loads(port.state['properties']['RECEIPT_REVIEW_CONFIG_JSON'])
    whole['manifest']['owner_email']=config['owner_email'];native.expected_digest=manifest_digest(whole['manifest'])
    whole['receipt_hosted_v1']['financial_write_enabled']=True
    whole['receipt_hosted_v1']['requests'][entry['request_id']]=candidate.automatic_request(intent)
    native.save(whole)
    native.transport.binding=SimpleNamespace(file_id='synthetic-native-state');port.bootstrap_transport=native.transport
    command=dict(action='hosted',command=dict(action='claim_candidate',request_id=entry['request_id'],
        file_id=native.transport.binding.file_id,payload_sha256=sha256(native.payload).hexdigest()))
    return runtime,port,entry,intent,command,db


def test_script_claim_uses_durable_automatic_intent_without_a_human_registration(monkeypatch):
    runtime,port,entry,intent,command,db=claim_rig(monkeypatch)
    before=deepcopy((runtime.owner.store.value,db.data));row=port.call(command)
    assert row[0]==entry['request_id'] and row[7]=='記帳照合中'
    assert json.loads(row[5])['schema']==candidate.SNAPSHOT
    assert len(port.state['requests'])==2 and port.read(entry['request_id'])['row']==row
    intent.update(phase='claimed',claimed_row=row)
    candidate.automatic_request(intent)
    with pytest.raises(StateError,match='owned'):port.call(command)
    assert (runtime.owner.store.value,db.data)==before and not db.writes


def test_draft_edit_between_inspection_and_claim_prevents_any_request_or_effect(monkeypatch):
    runtime,port,entry,_,command,db=claim_rig(monkeypatch)
    col=port.state['column_grid'][0].index(entry['case_id'])
    at=next(i for i,(_,key) in enumerate(layout.fields()) if key==7)
    port.state['column_grid'][at][col]='New draft after observation';before=deepcopy(port.state)
    with pytest.raises(StateError,match='input_changed'):port.call(command)
    assert port.state==before and not db.writes


def test_lost_claim_response_keeps_one_request_and_never_rearms_uuid(monkeypatch):
    runtime,port,entry,_,command,db=claim_rig(monkeypatch)
    port.lost_after_write=True
    with pytest.raises(StateError):port.call(command)
    port.lost_after_write=False
    # Independent captured table state proves the single delivered append.
    # The existing receiver STOP must still deny even a normal read RPC.
    assert len(port.state['requests'])==2 and port.state['requests'][1][7]=='記帳照合中'
    assert port.state['properties']['RECEIPT_REVIEW_STOPPED']=='outcome_unconfirmed'
    with pytest.raises(StateError):port.read(entry['request_id'])
    assert runtime.owner.store.value['receipt_hosted_v1']['requests'][entry['request_id']]['automatic']['phase']=='claim_started'
    with pytest.raises(StateError):port.call(command)
    assert len(port.state['requests'])==2 and not db.writes


def execution_rig(monkeypatch,capacity=None):
    from test_receipt_normal_pdf_posting import setup
    from app import receipt_pdf_posting as posting
    runtime,bridge,entry,service,db,accounting,ai,parent=setup(monkeypatch,register=False,capacity=capacity)
    from test_pdf_intake_authority import page as normal_page
    registry=service.store.load()
    for record in registry['pages'].values():
        if not record['units']:
            old=record['page'];record['page']=normal_page(old['page_number'],'normal',old['source']['source_file_id'])
    registry['generation']+=1;service.store.save(registry)
    return runtime,bridge,entry,service,db,accounting,ai,parent,posting.open_runner(service,db,apply=True)


def test_dryrun_checks_all_native_lines_without_changing_input_or_ledger(monkeypatch):
    runtime,bridge,entry,service,db,_,_,parent,runner=execution_rig(monkeypatch)
    before=deepcopy((runtime.owner.store.value,bridge.state,service.store.load(),db.data,parent.value))
    result=candidate.complete(runtime,runner,entry['request_id'],apply=False)
    assert result['status']=='ready_to_write' and result['financial_write_count']==0
    assert result['plan']['item_count']==4 and result['plan']['total']==400
    assert (runtime.owner.store.value,bridge.state,service.store.load(),db.data,parent.value)==before
    assert not db.writes


def test_readonly_runtime_can_plan_without_enabling_financial_writes(monkeypatch):
    runtime,bridge,entry,service,db,accounting,ai,parent,runner=execution_rig(monkeypatch)
    runtime.native_apply=runtime.owner.financial_apply=False
    value=deepcopy(runtime.owner.store.value)
    value['receipt_hosted_v1']['financial_write_enabled']=False
    runtime.owner.store.save(value)
    before=deepcopy((runtime.owner.store.value,bridge.state,service.store.load(),db.data,parent.value))
    result=candidate.complete(runtime,runner,entry['request_id'],apply=False)
    assert result['status']=='ready_to_write' and result['financial_write_count']==0
    assert result['plan']['item_count']==4 and result['plan']['total']==400
    assert result['posting_authority'] is False and result['mode']=='read_only_plan'
    with pytest.raises(StateError):candidate.complete(runtime,runner,entry['request_id'],apply=True)
    assert (runtime.owner.store.value,bridge.state,service.store.load(),db.data,parent.value)==before
    assert not db.writes and accounting.calls==ai.analyze_receipt.call_count==0


@pytest.mark.parametrize('fault',['STOP','disabled','financial_mode_mismatch'])
def test_readonly_planning_preserves_stop_and_runtime_mode_fences(monkeypatch,fault):
    runtime,bridge,entry,service,db,accounting,ai,parent,runner=execution_rig(monkeypatch)
    runtime.native_apply=runtime.owner.financial_apply=False
    value=deepcopy(runtime.owner.store.value)
    state=value['receipt_hosted_v1'];state['financial_write_enabled']=False
    if fault=='STOP':state['stopped']=True
    elif fault=='disabled':state['enabled']=False
    else:state['financial_write_enabled']=True
    runtime.owner.store.save(value)
    before=deepcopy((runtime.owner.store.value,bridge.state,service.store.load(),db.data,parent.value))
    with pytest.raises(StateError):candidate.complete(runtime,runner,entry['request_id'],apply=False)
    assert (runtime.owner.store.value,bridge.state,service.store.load(),db.data,parent.value)==before
    assert not db.writes and accounting.calls==ai.analyze_receipt.call_count==0


def test_exhausted_budget_after_readonly_preparation_defers_before_any_claim(monkeypatch):
    runtime,bridge,entry,service,db,_,_,parent,runner=execution_rig(monkeypatch)
    before=deepcopy((runtime.owner.store.value,bridge.state,service.store.load(),db.data,parent.value))
    result=candidate.complete(runtime,runner,entry['request_id'],apply=True,admit=lambda:False)
    assert result['status']=='deferred' and result['financial_write_count']==0
    assert (runtime.owner.store.value,bridge.state,service.store.load(),db.data,parent.value)==before
    assert not db.writes and bridge.calls.count('claim_candidate')==0


def test_snapshot_capacity_failure_precedes_durable_claim_and_never_truncates(monkeypatch):
    runtime,bridge,entry,service,db,_,_,parent,runner=execution_rig(monkeypatch)
    before=deepcopy((runtime.owner.store.value,bridge.state,service.store.load(),db.data,parent.value))
    monkeypatch.setattr(layout,'MAX_CELL_TEXT',1,raising=False)
    with pytest.raises(StateError,match='cell_capacity'):candidate.complete(runtime,runner,entry['request_id'],apply=True)
    assert (runtime.owner.store.value,bridge.state,service.store.load(),db.data,parent.value)==before
    assert not db.writes and bridge.calls.count('claim_candidate')==0


@pytest.mark.parametrize('capacity',[layout.PRIOR_ITEMS,layout.MAX_ITEMS])
def test_untouched_candidate_finishes_existing_writer_and_same_uuid_without_human_approval(monkeypatch,capacity):
    runtime,bridge,entry,service,db,accounting,ai,parent,runner=execution_rig(monkeypatch,capacity)
    registry=service.store.load();uid=entry['native_ref']['key']
    old=next(r['units'][uid] for r in registry['pages'].values() if uid in r['units'])
    result=candidate.complete(runtime,runner,entry['request_id'],apply=True)
    assert result['state']=='記帳済み' and result['financial_write_count']==6 and result['exact_readback'] is True
    assert len(db.writes)==3 and len(db.data['支出明細'])==4 and sum(r[4] for r in db.data['支出明細'])==400
    request=runtime.owner.read()['requests'][entry['request_id']]
    assert request['state']=='complete' and request['phase']=='automatic' and request['automatic']['phase']=='complete'
    assert bridge.calls.count('claim_candidate')==bridge.calls.count('finish')==1
    assert bridge.calls.count('claim')==bridge.calls.count('writing')==0
    assert json.loads(runtime.review.read(entry['request_id'])['row'][5])['schema']==candidate.SNAPSHOT
    unit=next(r['units'][uid] for r in service.store.load()['pages'].values() if uid in r['units'])
    assert unit['candidate']==old['candidate'] and unit['status']=='imported'
    assert ai.analyze_receipt.call_count==accounting.calls==0
    before=deepcopy((runtime.owner.store.value,db.data,service.store.load(),bridge.state))
    with pytest.raises(StateError):candidate.complete(runtime,runner,entry['request_id'],apply=True)
    assert (runtime.owner.store.value,db.data,service.store.load(),bridge.state)==before


def test_frozen_forty_slot_automatic_evidence_stays_valid_under_hundred_slot_reader(monkeypatch):
    from app.receipt_purpose_owner import check_request
    runtime,bridge,entry,service,db,_,_,_,runner=execution_rig(monkeypatch,layout.PRIOR_ITEMS)
    candidate.complete(runtime,runner,entry['request_id'],apply=True)
    frozen=deepcopy(bridge.read(entry['request_id']))
    assert len(json.loads(frozen['row'][5])['inputs']['cells'])==layout.PRIOR_WIDTH-3
    request=deepcopy(runtime.owner.read()['requests'][entry['request_id']]);check_request(request,entry['request_id'])
    new=ColumnScriptReview(layout.MAX_ITEMS)
    for key in ('cases','requests','config'):new.state[key]=deepcopy(bridge.state[key])
    new.state['properties']['RECEIPT_REVIEW_CONFIG_JSON']=bridge.state['properties']['RECEIPT_REVIEW_CONFIG_JSON']
    assert new.read(entry['request_id'])==frozen
    check_request(request,entry['request_id'])
    assert request==runtime.owner.read()['requests'][entry['request_id']] and len(db.writes)==3


@pytest.mark.parametrize('after',[1,2])
def test_lost_financial_append_retains_existing_native_fences_without_resending(monkeypatch,after):
    runtime,bridge,entry,service,db,_,ai,_,runner=execution_rig(monkeypatch);db.fail_after=after
    with pytest.raises(StateError):candidate.complete(runtime,runner,entry['request_id'],apply=True)
    before=deepcopy((runtime.owner.store.value,bridge.state,service.store.load(),db.data));writes=len(db.writes)
    assert writes==after
    with pytest.raises(StateError):candidate.complete(runtime,runner,entry['request_id'],apply=True)
    assert (runtime.owner.store.value,bridge.state,service.store.load(),db.data)==before and len(db.writes)==writes
    assert ai.analyze_receipt.call_count==0


def test_lost_last_append_recovers_by_seven_table_readback_without_resending(monkeypatch):
    runtime,bridge,entry,service,db,_,ai,_,runner=execution_rig(monkeypatch);db.fail_after=3
    result=candidate.complete(runtime,runner,entry['request_id'],apply=True)
    assert result['state']=='記帳済み' and result['exact_readback'] is True and len(db.writes)==3
    assert runtime.owner.read()['requests'][entry['request_id']]['automatic']['phase']=='complete'
    assert len(db.data['支出明細'])==4 and sum(r[4] for r in db.data['支出明細'])==400
    assert ai.analyze_receipt.call_count==0 and bridge.calls.count('claim_candidate')==bridge.calls.count('finish')==1


def test_scheduler_reuses_saved_ready_native_draft_without_new_ai_or_ids(monkeypatch):
    from app.pdf_intake_production import _fair_work
    from app.receipt_inbox_confirmation import resumable_pdf
    runtime,bridge,entry,service,db,_,ai,_,_=execution_rig(monkeypatch)
    root=runtime.owner.store.value;registry=service.store.load();uid=entry['native_ref']['key']
    before=deepcopy((root,registry,bridge.state));sid=entry['source']['source_id']
    work=_fair_work([dict(source_id=sid)],registry,root,categories=db.categories(),work_kind='saved')
    assert len(work)==1 and uid in registry['pages'][work[0][1][0]]['units']
    assert resumable_pdf(None,entry['source'],registry,root,normal_automation=True,categories=db.categories())
    assert candidate.request_hint(root,uid)==entry['request_id']
    assert (root,registry,bridge.state)==before and ai.analyze_receipt.call_count==0 and not db.writes


@pytest.mark.parametrize('fence',['unknown_page','legacy_projection','started_owner'])
def test_scheduling_hint_cannot_release_existing_unknown_or_legacy_owners(monkeypatch,fence):
    from app.pdf_intake_production import _fair_work
    from app.receipt_inbox_confirmation import resumable_pdf
    runtime,bridge,entry,service,db,_,ai,_,_=execution_rig(monkeypatch)
    root=deepcopy(runtime.owner.store.value);registry=deepcopy(service.store.load());uid=entry['native_ref']['key']
    if fence=='unknown_page':
        next(r for r in registry['pages'].values() if not r['units'])['status']='analysis_started'
    elif fence=='legacy_projection':
        next(r['units'][uid] for r in registry['pages'].values() if uid in r['units'])['candidate']['ui_projected']=True
    else:root['receipt_hosted_v1']['requests'][entry['request_id']]['state']='started'
    before=deepcopy((root,registry))
    assert _fair_work([dict(source_id=entry['source']['source_id'])],registry,root,categories=db.categories(),work_kind='saved')==[]
    # Other unanalysed normal pages keep the source eligible, without putting
    # this owned Unit in the saved-work queue. UNKNOWN still fences new AI.
    assert resumable_pdf(None,entry['source'],registry,root,normal_automation=True,categories=db.categories())==(fence!='unknown_page')
    assert (root,registry)==before and not db.writes and ai.analyze_receipt.call_count==0


def purchase_rig(monkeypatch):
    args=execution_rig(monkeypatch);runtime,_,_,_,db,*_=args
    expense=['synthetic-purchase','2026-10-07','synthetic店','Existing payment',400,'食費','食料品',
        'au PAY','au PAY','','aupay:synthetic-purchase','Retained memo','active']
    imported=[expense[10],'old timestamp','au PAY','synthetic-payment-source',expense[1],expense[2],400,
        'au PAY','auto_expense',expense[0],'old hash','Purchase']
    db.data['支出明細'].append(expense);db.data['取込データ'].append(imported)
    db.get=lambda region:[] if region.split('!')[0] in ("'店舗'","'要確認'") else db.get_raw(region)
    db.sheet_rows=lambda region,**_kw:[] if region.startswith("'要確認'") else db.get_raw(region)
    runtime.writer.readers=db
    return args


def test_untouched_candidate_links_existing_owned_purchase_without_new_spending(monkeypatch):
    runtime,bridge,entry,service,db,_,ai,_,runner=purchase_rig(monkeypatch)
    before=deepcopy(db.data['支出明細'])
    preview=candidate.complete(runtime,runner,entry['request_id'],apply=False)
    assert preview['plan']['item_count']==0 and preview['plan']['total']==400 and not db.writes
    result=candidate.complete(runtime,runner,entry['request_id'],apply=True)
    assert result['linked_existing'] is True and result['spending_delta']==0 and result['financial_write_count']==2
    assert db.data['支出明細']==before and len(db.writes)==2
    assert db.data['取込データ'][-1][8:10]==['matched_receipt','synthetic-purchase']
    unit=next(r['units'][entry['native_ref']['key']] for r in service.store.load()['pages'].values() if entry['native_ref']['key'] in r['units'])
    assert unit['status']=='reconciled_existing' and unit['intent']['status']=='complete'
    assert runtime.owner.read()['requests'][entry['request_id']]['phase']=='automatic'
    assert ai.analyze_receipt.call_count==0 and bridge.calls.count('claim_candidate')==1
    saved=deepcopy(db.data)
    with pytest.raises(StateError):candidate.complete(runtime,runner,entry['request_id'],apply=True)
    assert db.data==saved and len(db.writes)==2


@pytest.mark.parametrize('fault',['ambiguous','unowned'])
def test_matching_amount_or_payment_label_cannot_resolve_missing_purchase_identity(monkeypatch,fault):
    runtime,bridge,entry,service,db,_,ai,_,runner=purchase_rig(monkeypatch)
    if fault=='ambiguous':
        extra=deepcopy(db.data['取込データ'][0]);extra[0]='aupay:another-purchase'
        db.data['取込データ'].append(extra)
    else:db.data['取込データ'][0][8]='needs_review'
    before=deepcopy((runtime.owner.store.value,bridge.state,service.store.load(),db.data))
    with pytest.raises(StateError):candidate.complete(runtime,runner,entry['request_id'],apply=True)
    assert (runtime.owner.store.value,bridge.state,service.store.load(),db.data)==before
    assert not db.writes and ai.analyze_receipt.call_count==0


def process_rig(monkeypatch):
    from types import SimpleNamespace
    from app import pdf_intake_production as production
    from app.receipt_work_window import WorkWindow
    args=execution_rig(monkeypatch);runtime,_,entry,service,_,_,_,_,runner=args
    monkeypatch.setattr(production,'monotonic',lambda:0)
    monkeypatch.setattr(production,'page_count',lambda _raw:3)
    context=SimpleNamespace(store=service.store,config=dict(registry=service.config),runner=lambda _settings:runner,
        source=lambda _sid:PDF_RAW,process_started=0,work_window=WorkWindow({},clock=lambda:0))
    plan=dict(entry['source'],page_count=3)
    return args,context,[plan]


def test_real_saved_queue_and_native_owner_route_finish_without_registration_or_ai(monkeypatch):
    from app import pdf_intake_production as production
    args,context,plans=process_rig(monkeypatch);runtime,bridge,entry,service,db,_,ai,_,_=args
    result=production.process(context,None,plans,apply=True,financial_write=True,unified_runtime=runtime,work_kind='saved')
    assert result['written']==1 and len(db.writes)==3 and ai.analyze_receipt.call_count==0
    assert runtime.owner.read()['requests'][entry['request_id']]['automatic']['phase']=='complete'
    assert bridge.calls.count('claim_candidate')==1 and bridge.calls.count('claim')==0
    before=deepcopy((runtime.owner.store.value,service.store.load(),db.data,bridge.state))
    again=production.process(context,None,plans,apply=True,financial_write=True,unified_runtime=runtime,work_kind='saved')
    assert again['written']==0 and (runtime.owner.store.value,service.store.load(),db.data,bridge.state)==before


def test_real_saved_queue_keeps_edited_case_and_does_not_create_an_automatic_intent(monkeypatch):
    from app import pdf_intake_production as production
    args,context,plans=process_rig(monkeypatch);runtime,bridge,entry,service,db,_,ai,_,_=args
    col=bridge.state['column_grid'][0].index(entry['case_id'])
    at=next(i for i,(_,key) in enumerate(layout.fields()) if key==7)
    bridge.state['column_grid'][at][col]='Owner unsent input';before=deepcopy((runtime.owner.store.value,service.store.load(),db.data,bridge.state))
    result=production.process(context,None,plans,apply=True,financial_write=True,unified_runtime=runtime,work_kind='saved')
    assert result['written']==0 and (runtime.owner.store.value,service.store.load(),db.data,bridge.state)==before
    assert not db.writes and ai.analyze_receipt.call_count==0 and bridge.calls.count('claim_candidate')==0
