from copy import deepcopy
import json
import pytest
from app import receipt_pdf_draft_refresh as refresh
from app import receipt_review_layout as layout
from app.pdf_intake_authority import digest
from app.receipt_purpose_owner import make_pdf_case,SCHEMA
from app.receipt_normal_candidate import default_row
from app.drive_run_state import StateError
from test_receipt_pdf_review import setup_pdf


def test_hundred_slot_pdf_formulas_fit_the_existing_cell_limit(monkeypatch):
    from test_receipt_column_layout import script
    service,_,_,_,_=rig(monkeypatch,100)
    uid=next(uid for record in service.store.load()['pages'].values()for uid in record['units'])
    entry=make_pdf_case(service,'pdf_accounting',uid)
    reply=script([dict(action='column_formulas',entry=entry)])
    assert not reply['errors']
    total,difference,status=reply['outputs'][0]
    assert all(formula.startswith('=')and len(formula)<=layout.MAX_CELL_TEXT for formula in (total,difference,status))
    assert total.count('=ma')==total.count('=mi')==100
    assert ',ma,INDEX(v,'in total and ',mi,INDEX(v,'in total
    assert total.count('ISNUMBER(')>=100 and total.count('MOD(')>=100


def rig(monkeypatch,count=42,*,stale_unknown=False):
    _,_,_,_,_,_,_,service,_,db,_=setup_pdf(monkeypatch,'pdf_accounting',item_count=count,classification='normal')
    service.read_categories=db.categories
    service.store.io.config=dict(file_id='synthetic-pdf-registry')
    uid=next(uid for r in service.store.load()['pages'].values()for uid in r['units'])
    from test_pdf_intake_authority import page
    current=service.store.load();source=next(r['page']['source']for r in current['pages'].values()if uid in r['units'])
    for number in range(1,source['page_count']+1):
        if not any(r['page']['page_number']==number for r in current['pages'].values()):
            service.store.register(page(number,classification='normal',source_id=source['source_file_id']))
    current=service.store.load()
    for record in current['pages'].values():
        if not record['units']:record['page']=page(record['page']['page_number'],classification='normal',source_id=source['source_file_id'])
    current['generation']+=1;service.store.save(current)
    entry=make_pdf_case(service,'pdf_accounting',uid)
    if stale_unknown:
        entry['hold_reason']='native_pending_unknown_no_retry'
        entry['draft']={key:''for key in entry['draft']};entry['categories']=[]
        entry['baseline_digest']=digest({k:v for k,v in entry.items()if k not in {'request_id','baseline_digest'}})
    request=dict(schema=SCHEMA,state='draft',phase='intake',kind=entry['kind'],purpose=entry['purpose'],case_id=entry['case_id'],
        native_ref=deepcopy(entry['native_ref']),entry_digest=digest(entry),snapshot_digest=entry['baseline_digest'])
    row=default_row(entry,layout.WIDTH)
    observation=dict(entry=deepcopy(entry),row=row,entry_digest=digest(entry),input_digest=digest([v for i,v in enumerate(row)if i not in {4,5,6}]),
        untouched=True,formula_inputs=0,financial_write_count=0)
    service.item_capacity=layout.MAX_ITEMS
    return service,entry,request,observation,db


@pytest.mark.parametrize('count',[41,42,100])
def test_capacity_refresh_plan_preserves_uuid_native_items_and_full_predecessor(monkeypatch,count):
    service,entry,request,observation,db=rig(monkeypatch,count)
    before=deepcopy((service.store.load(),entry,request,observation,db.data))
    plan=refresh.prepare(service,entry,request,observation,capacity=100)
    assert plan['before_entry']==entry and plan['before_request']==request and plan['before_row']==observation['row']
    assert plan['entry']['case_id']==entry['case_id']and plan['entry']['request_id']==entry['request_id']
    assert not plan['entry']['hold_reason']and plan['entry']['source']==entry['source']
    new=json.loads(plan['entry']['native_snapshot_json']);old=json.loads(entry['native_snapshot_json'])
    assert len(new['items_view']['item_ids'])==count and new['unit_digest']==old['unit_digest']and new['page']==old['page']
    assert plan['financial_write_count']==0 and plan['posting_authority']is False
    assert (service.store.load(),entry,request,observation,db.data)==before and not db.writes


def test_historical_capacity_label_stays_untouched_in_the_hundred_slot_receiver(monkeypatch):
    from test_receipt_column_layout import ColumnScriptReview
    from app.receipt_review_purposes import make_row
    service,entry,request,_,db=rig(monkeypatch,42)
    original=make_row(entry)
    assert '上限40件'in original[111]
    port=ColumnScriptReview(100);port.intake(entry,original)
    observed=port.call(dict(action='pdf_draft_refresh_observe',entry=entry))
    assert observed['untouched']is True and observed['row'][111]==original[111]
    before=deepcopy(port.state)
    plan=refresh.prepare(service,entry,request,observed,capacity=100)
    assert len(json.loads(plan['entry']['native_snapshot_json'])['items_view']['item_ids'])==42
    assert plan['before_row'][111]==original[111]and plan['entry']['request_id']==entry['request_id']
    assert port.state==before and not db.writes and plan['posting_authority']is False


def test_capacity_refresh_still_rejects_an_owner_edited_hold_reason(monkeypatch):
    service,entry,request,observation,db=rig(monkeypatch,42)
    observation['row'][111]='Owner retained reason'
    observation['untouched']=False
    with pytest.raises(StateError):refresh.prepare(service,entry,request,observation,capacity=100)
    assert not db.writes


@pytest.mark.parametrize('fault',['edited','formula','registered','started','source_version','stale_entry','physical40','legacy_projection'])
def test_owner_input_identity_pending_state_and_unsupported_capacity_block_refresh(monkeypatch,fault):
    service,entry,request,observation,db=rig(monkeypatch)
    if fault=='edited':observation['row'][7]='Owner note'
    elif fault=='formula':observation['formula_inputs']=1
    elif fault=='registered':request.update(state='complete',phase='registration',result={})
    elif fault=='started':request['state']='started'
    elif fault=='source_version':entry['source']['version']=str(int(entry['source']['version'])+1)
    elif fault=='stale_entry':entry['native_ref']['snapshot_digest']='f'*64
    elif fault=='legacy_projection':
        value=service.store.load();next(u for r in value['pages'].values()for u in r['units'].values())['candidate']['ui_projected']=True
        value['generation']+=1;service.store.save(value)
    before=deepcopy((service.store.load(),entry,request,observation,db.data))
    with pytest.raises(StateError):refresh.prepare(service,entry,request,observation,capacity=40 if fault=='physical40' else 100)
    assert (service.store.load(),entry,request,observation,db.data)==before and not db.writes


def test_stale_display_label_needs_current_positive_native_evidence_and_keeps_hard_item_issues(monkeypatch):
    service,entry,request,observation,db=rig(monkeypatch,2,stale_unknown=True)
    before=deepcopy(service.store.load())
    plan=refresh.prepare(service,entry,request,observation,capacity=100)
    assert not plan['entry']['hold_reason']and plan['entry']['request_id']==entry['request_id']
    assert service.store.load()==before and plan['registry_digest']==digest(before)and not db.writes
    old=json.loads(entry['native_snapshot_json']);new=json.loads(plan['entry']['native_snapshot_json'])
    assert old['unit_digest']==new['unit_digest']and old['items_view']['item_ids']==new['items_view']['item_ids']


def test_actual_unanswered_source_cannot_be_treated_as_a_stale_label(monkeypatch):
    service,entry,request,observation,db=rig(monkeypatch,2,stale_unknown=True)
    value=service.store.load();other=next(r for r in value['pages'].values()if not r['units'])
    other['status']='analysis_started';value['generation']+=1;service.store.save(value)
    before=deepcopy(service.store.load())
    with pytest.raises(StateError):refresh.prepare(service,entry,request,observation,capacity=100)
    assert service.store.load()==before and other['status']=='analysis_started'and not db.writes


@pytest.mark.parametrize('fault',[None,'target','invalid_target','missing','unconfirmed','wrong_record','restore','extra'])
def test_refresh_selection_is_explicit_bound_and_separate_from_restoration(monkeypatch,fault):
    from test_receipt_capacity_cutover import rig as capacity_rig
    _,config,*_=capacity_rig(monkeypatch)
    selected=dict(record_digest=digest(config),approval_reference='synthetic owner quiescence',owner_quiescence_confirmed=True,receiver_lifecycle='already_off')
    info=dict(review_column_refresh=selected)
    if fault=='missing':info={}
    elif fault=='unconfirmed':selected['owner_quiescence_confirmed']=False
    elif fault=='wrong_record':selected['record_digest']='f'*64
    elif fault=='restore':info['review_column_restore']={}
    elif fault=='extra':selected['allow_financial']=True
    elif fault=='target':selected['target_request_id']='11111111-1111-4111-8111-111111111111'
    elif fault=='invalid_target':selected['target_request_id']='not-an-existing-uuid-format'
    env=dict(GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(info))
    if fault in {None,'missing','target'}:assert refresh.selection(env,config)==(None if fault=='missing'else selected)
    else:
        with pytest.raises(StateError):refresh.selection(env,config)


@pytest.mark.parametrize('fault',[None,'incomplete_cutover','financial_on','restored','wrong_owner'])
def test_refresh_preflight_requires_completed_verified_capacity_migration_and_financial_off(monkeypatch,fault):
    from test_receipt_capacity_cutover import rig as capacity_rig
    from app import receipt_review_capacity_cutover as capacity
    native,config,args,*_=capacity_rig(monkeypatch)
    verify=args['verify'];args['verify']=lambda *a:dict(verify(*a),postimage_digest='a'*64)
    capacity.cutover(native,config,**args)
    selected=dict(record_digest=digest(config),approval_reference='synthetic owner quiescence',owner_quiescence_confirmed=True,receiver_lifecycle='already_off')
    operation=native.value[capacity.HISTORY][digest(config)]
    if fault=='incomplete_cutover':operation['phase']='started'
    elif fault=='financial_on':native.value['receipt_hosted_v1']['financial_write_enabled']=True
    elif fault=='restored':operation['restoration']={}
    elif fault=='wrong_owner':native.value['manifest']['owner_email']='another@example.invalid'
    before=deepcopy(native.value)
    if fault is None:refresh.preflight(native,config,selected)
    else:
        with pytest.raises(StateError):refresh.preflight(native,config,selected)
    assert native.value==before


@pytest.mark.parametrize('fault',['uuid','item_ids','source','input','new_request','registry','hard_hold'])
def test_stored_refresh_plan_rejects_resealed_identity_or_input_changes(monkeypatch,fault):
    service,entry,request,observation,_=rig(monkeypatch)
    plan=refresh.prepare(service,entry,request,observation,capacity=100)
    if fault=='uuid':plan['entry']['request_id']='11111111-1111-4111-8111-111111111111'
    elif fault=='item_ids':
        snapshot=json.loads(plan['entry']['native_snapshot_json']);snapshot['items_view']['item_ids'][1]=snapshot['items_view']['item_ids'][0]
        plan['entry']['native_snapshot_json']=json.dumps(snapshot)
    elif fault=='source':plan['entry']['source']['version']='1000'
    elif fault=='input':plan['before_row'][7]='Owner note'
    elif fault=='new_request':plan['request']['state']='complete'
    elif fault=='registry':plan['registry_file_id']=''
    else:plan['entry']['hold_reason']='native_pdf_existing_confirmation_hold'
    plan['digest']=refresh.signature({k:v for k,v in plan.items()if k!='digest'})
    with pytest.raises(StateError):refresh.validate(plan)


def test_existing_root_bundle_retains_exact_old_entry_and_request_and_preserves_registered_history(monkeypatch):
    from test_receipt_capacity_cutover import rig as capacity_rig
    from app.receipt_review_column_cutover import unpack_archive
    service,entry,request,observation,_=rig(monkeypatch)
    plan=refresh.prepare(service,entry,request,observation,capacity=100)
    _,config,*_=capacity_rig(monkeypatch)
    selected=dict(record_digest=digest(config),approval_reference='synthetic owner quiescence',owner_quiescence_confirmed=True,receiver_lifecycle='already_off')
    catalog=[['catalog header'],refresh.case_row(entry)];history=[['request header'],['old-unrelated-uuid','old-other-case','retain']]
    before=deepcopy((catalog,history,plan))
    archived=refresh.bundle([plan],config,selected,catalog_rows=catalog,request_rows=history,source_digest='a'*64)
    assert unpack_archive(archived['plans_packed'][0])==plan and archived['new_uuids']==archived['financial_write_count']==0
    assert archived['requests_digest']==refresh.signature(history)and archived['catalog_digest']!=archived['before_catalog_digest']
    assert (catalog,history,plan)==before
    history.append([entry['request_id'],entry['case_id']])
    with pytest.raises(StateError):refresh.bundle([plan],config,selected,catalog_rows=catalog,request_rows=history,source_digest='a'*64)


def test_actual_script_codec_matches_typed_plan_and_compact_existing_root_bundle(monkeypatch):
    from test_receipt_column_layout import script
    from test_receipt_capacity_cutover import rig as capacity_rig
    service,entry,request,observation,_=rig(monkeypatch)
    plan=refresh.prepare(service,entry,request,observation,capacity=100)
    _,config,*_=capacity_rig(monkeypatch)
    selected=dict(record_digest=digest(config),approval_reference='synthetic owner quiescence',owner_quiescence_confirmed=True,receiver_lifecycle='already_off')
    batch=refresh.bundle([plan],config,selected,catalog_rows=[['catalog header'],refresh.case_row(entry)],request_rows=[['history header']],source_digest='a'*64)
    answer=script([dict(action='pdf_draft_refresh_plan',value=plan),dict(action='pdf_draft_refresh_bundle',value=batch)])
    assert answer['errors']==[]and answer['outputs']==[plan,[plan]]and answer['writes']==0


def test_actual_script_observes_old_held_draft_without_editing_or_registering_it(monkeypatch):
    from test_receipt_column_layout import ColumnScriptReview
    from app.receipt_review_purposes import make_row
    service,entry,request,_,db=rig(monkeypatch)
    port=ColumnScriptReview(100);port.intake(entry,make_row(entry))
    before=deepcopy(port.state)
    observation=port.call(dict(action='pdf_draft_refresh_observe',entry=entry))
    plan=refresh.prepare(service,entry,request,observation,capacity=100)
    assert observation['untouched']is True and observation['formula_inputs']==0 and plan['entry']['request_id']==entry['request_id']
    assert port.state==before and not db.writes
