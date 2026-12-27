"""Bounded derived deltas preserve frozen inputs and never replay uncertainty."""
from copy import deepcopy
from hashlib import sha256
import json
import pytest
from app import receipt_capacity_derived_steps as s,receipt_capacity_completion as old
from app import receipt_review_capacity_cutover as c,receipt_review_capacity_restore as restore
from app.drive_run_state import StateError
from test_receipt_hosted_connection import script
from test_receipt_capacity_script_cutover import setup
from test_receipt_capacity_completion import proposal as old_proposal
from test_receipt_capacity_completion import initial_image


def repeat(rows=1000,columns=174,**patch):
    value=dict(repeatCell=dict(range=dict(sheetId=1,startRowIndex=389,endRowIndex=389+rows,startColumnIndex=1,endColumnIndex=1+columns),
        cell=dict(userEnteredFormat=dict(backgroundColor=dict(red=.94,green=.95,blue=.96))),fields='userEnteredFormat.backgroundColor,dataValidation'))
    value['repeatCell'].update(patch);return value


def test_compact_request_is_bounded_by_cells_as_well_as_bytes_without_changing_masks():
    value=repeat();before=deepcopy(value)
    reply=script([dict(action='capacity_derived_batch',requests=[value])])
    assert reply['errors']==[] and reply['writes']==0 and value==before
    batch=reply['outputs'][0]
    assert batch and sum((b['repeatCell']['range']['endRowIndex']-b['repeatCell']['range']['startRowIndex'])*174 for b in batch)<=4096
    assert batch[0]['repeatCell']['fields']==value['repeatCell']['fields']
    assert batch[0]['repeatCell']['cell']==value['repeatCell']['cell']
    assert len(json.dumps(batch).encode())<=1048576


@pytest.mark.parametrize('patch',[dict(fields='userEnteredValue'),dict(cell=dict(note='Owner note')),dict(fields='userEnteredFormat'),dict(cell=dict(userEnteredFormat=dict(textFormat=dict(bold=True))))])
def test_no_owner_literals_notes_or_unbounded_style_mask_can_enter_a_derived_batch(patch):
    reply=script([dict(action='capacity_derived_batch',requests=[repeat(1,1,**patch)])])
    assert reply['errors'] and reply['writes']==0


def test_cosmetic_color_comparison_is_distinct_from_preserved_owner_values():
    actual=dict(red=.9372549,green=.9490196,blue=.95686275);wanted=dict(red=.94,green=.95,blue=.96)
    reply=script([dict(action='capacity_color_equal',actual=actual,generated=wanted),
        dict(action='capacity_color_equal',actual=dict(red=.2,green=.95,blue=.96),generated=wanted)])
    assert reply['outputs']==[True,False] and reply['errors']==[] and reply['writes']==0
    assert s.color_equal(actual,wanted) and not s.color_equal(dict(actual,alpha=.5),wanted)


def make_proposal(kind,payload,cells):
    value=dict(kind=kind,payload=payload,cells=cells);return dict(value,digest=restore.snapshot_digest(value))


@pytest.mark.parametrize('change',['memo','quantity','extra_product','uuid','note','font','original_link','category','column_binding','warning_permission'])
def test_full_delta_readback_rejects_every_unrelated_owner_or_identity_change(initial_image,change):
    from app import receipt_review_layout as layout
    plan,before,_,_=deepcopy(initial_image);after=deepcopy(before)
    proposal=make_proposal('decoration',[repeat(1,1)],1)
    body=proposal['payload'][0]['repeatCell'];wanted=body['cell']
    after['cells'][389][1].setdefault('userEnteredFormat',{})['backgroundColor']=deepcopy(wanted['userEnteredFormat']['backgroundColor'])
    after['cells'][389][1].pop('dataValidation',None)
    assert s.verify_delta(plan,before,after,proposal)==restore.source_digest(c.source_guard(after))
    row=lambda key:next(i for i,(_,field)in enumerate(layout.fields())if field==key)
    if change=='memo':after['cells'][row(7)][1]['userEnteredValue']=dict(stringValue='Keep new owner memo')
    elif change=='quantity':after['cells'][row(10)][1]['userEnteredValue']=dict(numberValue=9)
    elif change=='extra_product':after['cells'][row(layout.item_offset(80))][1]['userEnteredValue']=dict(stringValue='New owner product')
    elif change=='uuid':after['cells'][row(93)][1]['userEnteredValue']=dict(stringValue='other-request')
    elif change=='note':after['cells'][389][1]['note']='Keep owner note in the same styled cell'
    elif change=='font':after['cells'][389][1].setdefault('userEnteredFormat',{})['textFormat']=dict(bold=True)
    elif change=='original_link':after['cells'][row(2)][1]['userEnteredValue']=dict(stringValue='https://example.invalid/other')
    elif change=='category':after['cells'][row(12)][1]['userEnteredValue']=dict(stringValue='Other category')
    elif change=='column_binding':after['column_metadata'][1]['developerMetadata'][0]['metadataValue']='other-case'
    else:after['sheet_metadata'].setdefault('protectedRanges',[]).append(dict(protectedRangeId=99,warningOnly=False))
    with pytest.raises(StateError):s.verify_delta(plan,before,after,proposal)


def test_packed_proposal_preserves_unicode_and_rejects_changed_fragment_or_hash():
    value=make_proposal('formulas',[dict(values=[['="日本語😀"']]*1000)],1000)
    packed=s.pack_proposal(value)
    assert s.unpack_proposal(packed)==value
    assert len(json.dumps(packed))<len(json.dumps(value))
    changed=deepcopy(packed);changed['sha256']='0'*64
    with pytest.raises(StateError):s.unpack_proposal(changed)


def test_local_immutable_memoization_preserves_exact_prior_typed_digest_and_new_call_freshness():
    value={'😀':'😀日本語\u2028\t\\"','minus':-0.0,'zero':0,'numbers':[1,1.0,1.5,1e-7,-0.0,0.0]*40,
        'repeated':[dict(condition=dict(type='ONE_OF_LIST',values=[dict(userEnteredValue=str(i)+'食品')for i in range(100)]))]*20}
    changed=deepcopy(value);changed['😀']='Keep new owner input'
    reply=script([dict(action=action,value=item)for item in (value,changed)for action in ('capacity_snapshot_digest','capacity_snapshot_reference')])
    assert reply['errors']==[]and reply['writes']==0
    first,reference,second,other=reply['outputs'];assert first==reference==restore.snapshot_digest(value)
    assert second==other==restore.snapshot_digest(changed)and first!=second


def test_cell_run_signature_memoization_preserves_all_cells_formats_links_and_changed_notes():
    cell=dict(userEnteredFormat=dict(backgroundColor=dict(red=.94,green=.95,blue=.96)),dataValidation=dict(
        condition=dict(type='ONE_OF_LIST',values=[dict(userEnteredValue=str(i)+'商品')for i in range(100)]),strict=True))
    cells=[[deepcopy(cell),deepcopy(cell)]for _ in range(100)]
    cells[20][1]['note']='Preserve owner note'
    cells[21][1]['userEnteredValue']=dict(numberValue=-0.0)
    cells[22][1]['userEnteredFormat']['textFormat']=dict(link=dict(uri='https://example.invalid/source'))
    reply=script([dict(action=action,cells=cells,sheet_id=1)for action in ('capacity_cell_runs','capacity_cell_runs_reference')])
    assert reply['errors']==[]and reply['writes']==0 and reply['outputs'][0]==reply['outputs'][1]


def test_preimage_address_runs_never_bridge_an_untouched_cell(initial_image):
    plan,image,_,_=deepcopy(initial_image);first=repeat(1,1);second=deepcopy(first)
    second['repeatCell']['range'].update(startRowIndex=391,endRowIndex=392)
    proposal=make_proposal('decoration',[first,second],2)
    inverse=s.unpack_proposal(s.capture_preimage(plan,image,proposal))
    coordinates=s.preimage_coordinates(inverse)
    assert sorted((row,col)for row,col,_ in coordinates)==[(389,1),(391,1)]
    assert all(not(r[0]<=390<r[1])for r in inverse['ranges'])
    bad=deepcopy(inverse);bad['ranges']=[inverse['ranges'][0],inverse['ranges'][0]]
    with pytest.raises(StateError):s.preimage_coordinates(bad)


def interrupted_fixture(monkeypatch):
    """All data and principals are isolated synthetic fixtures, never Google."""
    from app import receipt_capacity_financial_pause as pause
    from test_receipt_capacity_financial_pause import rig as pause_rig
    _,pause_record,*_=pause_rig(monkeypatch)
    native,config,args,calls,port,observer,plan,db,parent,ai=setup(monkeypatch)
    # Explicit synthetic predecessor for the same real Script fixture. No
    # production authority is constructed and no native preflight is bypassed.
    root=deepcopy(native.value);root['receipt_hosted_v1']['financial_write_enabled']=True
    before_root=c.digest(root)
    pause_record=deepcopy(pause_record);pause_record.update(capacity_configuration=deepcopy(config),native_file_id=native.transport.binding.file_id,
        before_native_sha256=sha256(native.payload).hexdigest())
    pause_record['observations'].update(registry_sha256='e'*64)
    root['receipt_hosted_v1']['financial_write_enabled']=False
    root[pause.KEY]={c.digest(pause_record):dict(schema=pause.SCHEMA,phase='paused',record=pause_record,before_root_digest=before_root,
        history_existed=False,column_history_existed=c.HISTORY in root)}
    c.save(native,root)
    port.flags['capacity_fail_before_decoration']=True
    with pytest.raises(StateError):c.cutover(native,config,**args)
    port.flags.pop('capacity_fail_before_decoration');port.capacity=100
    image,catalog,requests=restore.current(observer,after=True)
    approval=old_proposal(native,config);approval['before_source_digest']=restore.source_digest(c.source_guard(image))
    # The unrelated observation is exactly the fixture's initial cutover value.
    observation=args['observe']();observation['registry_sha256']='e'*64
    args.update(observe=lambda:deepcopy(observation),capture=lambda:restore.current(observer,after=True))
    port.flags['capacity_derived_fail_after_batch']=1
    with pytest.raises(StateError):old.complete(native,config,approval,**args)
    port.flags.pop('capacity_derived_fail_after_batch')
    image,_,_=restore.current(observer,after=True)
    proposal=dict(schema=s.SCHEMA,record_digest=c.digest(config),operation_digest=c.digest(native.value[c.HISTORY][c.digest(config)]),
        before_native_sha256=sha256(native.payload).hexdigest(),before_source_digest=restore.source_digest(c.source_guard(image)),
        failed_run_id='987654321',approval_reference='Synthetic bounded derived completion')
    return native,config,proposal,args,calls,port,observer,plan,db,parent,ai


@pytest.fixture(scope='module')
def retained_fixture():
    from app.receipt_reimport_production import ReimportStore
    from test_receipt_reimport_production import MemoryTransport
    from test_receipt_column_layout import ColumnScriptReview
    from test_receipt_column_cutover import ScriptObserver
    with pytest.MonkeyPatch.context()as monkeypatch:
        n,config,approval,args,_,p,_,plan,db,parent,ai=interrupted_fixture(monkeypatch)
        def clone():
            native=ReimportStore(MemoryTransport(n.payload),n.expected_digest,n.spreadsheet_id);native.transport.binding=deepcopy(n.transport.binding)
            port=ColumnScriptReview(100);port.state=deepcopy(p.state);port.flags=deepcopy(p.flags);port.bootstrap_transport=native.transport
            observer=ScriptObserver(port);calls=[]
            def invoke(action,key,file_id,payload_sha256):
                calls.append(action)
                return port.call(dict(action='column_cutover',command=dict(action=action,record_digest=key,file_id=file_id,payload_sha256=payload_sha256)))
            port.cutover_columns=invoke
            def status(on,stop):
                value=observer.registration_status(plan['cases'][0]['entry']['request_id'])
                return value['registration_enabled']is on and value['backend_enabled']is on and value['stopped']is stop
            callbacks=dict(args,port=port,capture=lambda:restore.current(observer,after=True),
                verify=lambda plan,on,stop:c.independent_readback(observer,plan,on,stop),status=status)
            return native,deepcopy(config),deepcopy(approval),callbacks,calls,port,observer,deepcopy(plan),db,parent,ai
        yield clone


def test_real_script_completes_only_missing_derived_controls_and_keeps_both_failed_journals(retained_fixture):
    native,config,approval,args,calls,port,observer,plan,db,parent,ai=retained_fixture()
    before=deepcopy(native.value[c.HISTORY][c.digest(config)]);protected=deepcopy((db.rows,parent.value,port.state['requests'],port.state['cases']))
    assert s.run(native,config,approval,**dict(args,apply=False))['written']==0
    assert native.value[c.HISTORY][c.digest(config)]==before
    assert s.run(native,config,approval,**args)['written']==0
    op=native.value[c.HISTORY][c.digest(config)];record=s.guard_record(op,complete=True)
    assert record['before_operation']==before and op['completion']==before['completion']
    assert all(step['phase']=='verified' for step in record['steps']) and record['steps']
    assert all(s.unpack_proposal(step['proposal'],record['values'])['cells']<=4096 for step in record['steps'])
    assert (db.rows,parent.value,port.state['requests'],port.state['cases'])==protected
    assert c.independent_readback(observer,plan,True,False)['verified'] and db.calls==ai.analyze_receipt.call_count==0
    history=deepcopy(calls)
    with pytest.raises(StateError):s.run(native,config,approval,**args)
    assert calls==history


@pytest.mark.parametrize('selector',[s.KEY,s.STOP_KEY])
def test_actual_scan_selector_is_read_only_and_cannot_fall_through_to_normal_ai_intake(retained_fixture,monkeypatch,tmp_path,selector):
    from app import receipt_review_column_cutover as operator,receipt_confirmation_production as context
    native,config,approval,args,calls,port,observer,plan,db,parent,ai=retained_fixture()
    target=tmp_path/'scan.json'
    env=dict(GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(dict(review_column_cutover=config,**{selector:approval})),
        GITHUB_EVENT_NAME='workflow_dispatch',GITHUB_RUN_ATTEMPT='1',GITHUB_REPOSITORY='owner/repo',GITHUB_ACTOR='owner',
        GITHUB_TRIGGERING_ACTOR='owner',MANUAL_SCOPE='drive_receipts',MANUAL_MODE='preview',
        RECEIPT_HOSTED_REVIEW_BINDING='synthetic-existing-binding',RECEIPT_REVIEW_ONLY_PARENT_SHA256='a'*64,RECEIPT_SCAN_PLAN=str(target))
    monkeypatch.setattr(context,'open_context',lambda current,apply:(None,native,None,None)
        if current is env and apply is False else pytest.fail('unexpected native writer'))
    before=deepcopy((native.value,native.payload))
    assert operator.prepare_scan(env)['written']==0
    assert json.loads(target.read_text())==dict(sources=[],multipage_sources=[],hosted_receipts=True,review_only=True)
    assert (native.value,native.payload)==before and not calls and db.calls==ai.analyze_receipt.call_count==0


def resume_approval(native,config,observer):
    image,_,_=restore.current(observer,after=True)
    return dict(schema=s.RESUME_SCHEMA,record_digest=c.digest(config),operation_digest=c.digest(native.value[c.HISTORY][c.digest(config)]),
        before_native_sha256=sha256(native.payload).hexdigest(),before_source_digest=restore.source_digest(c.source_guard(image)),
        failed_run_id='876543219',approval_reference='Synthetic explicit positive read-only reconciliation')


@pytest.mark.parametrize('delivered',[False,True])
def test_lost_step_reply_keeps_intent_and_requires_positive_reconciliation_before_continuing(retained_fixture,delivered):
    native,config,approval,args,calls,port,observer,plan,db,parent,ai=retained_fixture()
    flag='capacity_derived_step_lost_response'if delivered else'capacity_derived_step_fail_before_write'
    port.flags[flag]=True
    with pytest.raises(StateError):s.run(native,config,approval,**args)
    op=native.value[c.HISTORY][c.digest(config)];record=s.guard_record(op,complete=False)
    assert op['phase']=='started' and record['steps'][-1]['phase']=='started'
    history=deepcopy(calls);root=deepcopy(native.value)
    with pytest.raises(StateError):s.run(native,config,approval,**args)
    assert calls==history and native.value==root and db.calls==ai.analyze_receipt.call_count==0
    port.flags.pop(flag);approval=resume_approval(native,config,observer)
    assert s.run(native,config,approval,**dict(args,apply=False))['written']==0 and native.value==root and calls==history
    assert s.run(native,config,approval,**args)['written']==0
    record=s.guard_record(native.value[c.HISTORY][c.digest(config)],complete=True)
    assert record['resumptions'][0]['effect']==('delivered'if delivered else'no_effect')
    assert record['steps'][0]['proposal']==root[c.HISTORY][c.digest(config)]['derived_steps']['steps'][0]['proposal']
    assert calls.count('capacity_apply_derived_step')==len(record['steps'])
    assert db.calls==ai.analyze_receipt.call_count==0
    for field in ('operation_digest','before_source_digest'):
        changed=deepcopy(native.value[c.HISTORY][c.digest(config)])
        changed['derived_steps']['resumptions'][0]['approval'][field]='0'*64
        with pytest.raises(StateError):s.guard_record(changed,complete=True)


@pytest.mark.parametrize('action',['capacity_finish','capacity_resume'])
def test_receiver_phase_lost_reply_is_observed_without_repeating_it(retained_fixture,action):
    native,config,approval,args,calls,port,observer,plan,db,parent,ai=retained_fixture()
    port.flags['capacity_derived_lifecycle_lost']=action
    with pytest.raises(StateError):s.run(native,config,approval,**args)
    assert calls.count(action)==1
    port.flags.pop('capacity_derived_lifecycle_lost');approval=resume_approval(native,config,observer)
    assert s.run(native,config,approval,**args)['written']==0
    assert calls.count(action)==1 and s.guard_record(native.value[c.HISTORY][c.digest(config)],complete=True)['resumptions']
    assert db.calls==ai.analyze_receipt.call_count==0


def test_verified_checkpoint_continues_with_fresh_binding_and_keeps_normal_owner_stopped(retained_fixture,monkeypatch):
    from app.receipt_hosted import ReceiptOwner
    native,config,approval,args,calls,port,observer,plan,db,parent,ai=retained_fixture()
    monkeypatch.setattr(s,'MAX_NEW_STEPS',1)
    windows=0
    while native.value[c.HISTORY][c.digest(config)]['phase']!='complete':
        before_calls=len(calls);assert s.run(native,config,approval,**args)['written']==0;windows+=1
        operation=native.value[c.HISTORY][c.digest(config)]
        if operation['phase']=='complete':break
        assert operation['derived_steps']['steps'][-1]['phase']=='verified'
        assert calls[before_calls:].count('capacity_apply_derived_step')==1
        with pytest.raises(StateError):ReceiptOwner(native).read()
        approval=resume_approval(native,config,observer)
        assert windows<6
    assert windows>1 and all(p['effect']=='read_only'for p in operation['derived_steps']['resumptions'])
    assert db.calls==ai.analyze_receipt.call_count==0


def test_complete_derived_history_remains_valid_after_existing_exact_backup_restore(retained_fixture):
    native,config,approval,args,calls,port,observer,plan,db,parent,ai=retained_fixture()
    assert s.run(native,config,approval,**args)['written']==0
    proof=deepcopy(native.value[c.HISTORY][c.digest(config)]['derived_steps'])
    request=dict(record_digest=c.digest(config),approval_reference='Synthetic existing lossless restore')
    restore.restore(native,config,request,**{k:v for k,v in args.items()if k!='apply'and k!='verify'},
        verify=lambda plan,on,stop:restore.independent_readback(observer,plan,on,stop))
    old.guard_history(native.value)
    assert native.value[c.HISTORY][c.digest(config)]['derived_steps']==proof
    assert db.calls==ai.analyze_receipt.call_count==0


def test_keep_stopped_completes_controls_without_finish_resume_or_financial_effect(retained_fixture,monkeypatch):
    native,config,approval,args,calls,port,observer,plan,db,parent,ai=retained_fixture()
    before=deepcopy(native.value[c.HISTORY][c.digest(config)])
    protected=deepcopy((db.rows,parent.value,port.state['requests'],port.state['cases']))
    monkeypatch.setattr(s,'MAX_NEW_STEPS',1)
    for window in range(8):
        s.run(native,config,approval,**dict(args,keep_stopped=True))
        op=native.value[c.HISTORY][c.digest(config)]
        assert args['status'](False,True)
        assert not {'capacity_finish','capacity_resume'} & set(calls)
        if op['phase']=='verified':break
        approval=resume_approval(native,config,observer)
    else:pytest.fail('bounded controls did not complete')
    assert window>0 and op['derived_steps']['phase']=='running'
    assert op['derived_steps']['readback']==op['readback']
    assert c.independent_readback(observer,plan,False,True)['verified']
    assert op['completion']==before['completion'] and op['derived_steps']['before_operation']==before
    assert (db.rows,parent.value,port.state['requests'],port.state['cases'])==protected
    assert db.calls==ai.analyze_receipt.call_count==0
    root=deepcopy(native.value);history=deepcopy(calls)
    approval=resume_approval(native,config,observer)
    s.run(native,config,approval,**dict(args,keep_stopped=True))
    assert native.value==root and calls==history and args['status'](False,True)


@pytest.mark.parametrize('delivered',[False,True])
def test_keep_stopped_lost_reply_requires_new_bound_reconciliation_and_never_replays(retained_fixture,delivered):
    native,config,approval,args,calls,port,observer,plan,db,parent,ai=retained_fixture()
    flag='capacity_derived_step_lost_response'if delivered else'capacity_derived_step_fail_before_write'
    port.flags[flag]=True
    with pytest.raises(StateError):s.run(native,config,approval,**dict(args,keep_stopped=True))
    root=deepcopy(native.value);history=deepcopy(calls)
    with pytest.raises(StateError):s.run(native,config,approval,**dict(args,keep_stopped=True))
    assert native.value==root and calls==history
    port.flags.pop(flag)
    s.run(native,config,resume_approval(native,config,observer),**dict(args,keep_stopped=True))
    op=native.value[c.HISTORY][c.digest(config)];record=s.guard_record(op,complete=False)
    assert op['phase']=='verified' and args['status'](False,True)
    assert calls.count('capacity_apply_derived_step')==len(record['steps'])
    assert record['resumptions'][0]['effect']==('delivered'if delivered else'no_effect')
    assert not {'capacity_finish','capacity_resume'} & set(calls)
    assert db.calls==ai.analyze_receipt.call_count==0


@pytest.mark.parametrize('reconcile',[False,True])
def test_keep_stopped_selector_uses_existing_bound_approval_and_rejects_mixed_lanes(retained_fixture,reconcile):
    native,config,approval,*_=retained_fixture()
    key=s.STOP_RESUME_KEY if reconcile else s.STOP_KEY
    approval=dict(approval,schema=s.RESUME_SCHEMA if reconcile else s.SCHEMA)
    env=dict(GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps({key:approval}))
    assert s.selection(env,config)==approval and s.keep_stopped(env)
    env['GOOGLE_RECEIPT_OWNER_TOKEN_JSON']=json.dumps({key:approval,s.KEY:approval})
    with pytest.raises(StateError):s.selection(env,config)


def test_keep_stopped_refuses_unstopped_receiver_before_any_new_intent(retained_fixture):
    native,config,approval,args,calls,port,observer,plan,db,parent,ai=retained_fixture()
    root=deepcopy(native.value)
    with pytest.raises(StateError):
        s.run(native,config,approval,**dict(args,keep_stopped=True,status=lambda on,stop:not stop))
    assert native.value==root and not calls and db.calls==ai.analyze_receipt.call_count==0


def test_formula_repair_observation_binds_exact_formula_error_and_coordinate():
    image={'cells':[[{},{}] for _ in range(8)]}
    target={'userEnteredValue':{'formulaValue':'=A1'},'effectiveValue':{'errorValue':{'type':'REF','message':'Circular dependency'}}}
    image['cells'][6][1]=deepcopy(target)
    observed=s.repair_observations(image)
    assert observed==[dict(row=6,col=1,previous='=A1',error=target['effectiveValue'])]
    original_digest=s.snapshot_digest(observed)
    image['cells'][6][1]['effectiveValue']['errorValue']['message']+=' detected'
    assert s.snapshot_digest(s.repair_observations(image))!=original_digest
    image['cells'][2][1]=target
    with pytest.raises(StateError):
        s.repair_observations(image)


def test_formula_repair_readback_requires_numeric_total_and_preserves_blank_difference():
    image={'cells':[[{},{}] for _ in range(8)]}
    pin=[dict(row=6,col=1),dict(row=7,col=1)]
    with pytest.raises(StateError):
        s.repair_results(image,pin)
    image['cells'][6][1]['effectiveValue']={'numberValue':0}
    assert s.repair_results(image,pin)==[dict(row=6,col=1,value=0),dict(row=7,col=1,value='')]
    image['cells'][7][1]['effectiveValue']={'numberValue':0}
    assert s.repair_results(image,pin)[-1]['value']==0
