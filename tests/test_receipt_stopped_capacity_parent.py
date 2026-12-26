"""Synthetic admission proof; no real actor, source, client or financial grant."""
from copy import deepcopy
from hashlib import sha256
import base64,json
from types import SimpleNamespace
from unittest.mock import Mock
import pytest
from app import production_flow as flow,receipt_stopped_capacity_parent as p,receipt_capacity_derived_steps as s
from app.page_receipt_model import digest
from app.drive_run_state import StateError
from app.receipt_hosted_writer import ReviewOnlyReceiptAuthority,NativeReceiptWriter
from test_receipt_capacity_normal_maintenance import setup
from test_receipt_capacity_derived_steps import retained_fixture,resume_approval


def fixture(monkeypatch,mode='preview'):
    native,config,env,db,parent,ai,_,_=setup(monkeypatch,mode)
    parent.begin('receipts','e'*32);parent.fail('receipts')
    approval=dict(schema=s.RESUME_SCHEMA,record_digest=digest(config),operation_digest='d'*64,
        before_native_sha256=sha256(native.payload).hexdigest(),before_source_digest='a'*64,
        failed_run_id='987654321',approval_reference='Synthetic explicit STOP maintenance')
    packet=dict(schema=p.SCHEMA,approval_reference='Synthetic separately approved unchanged pending parent',
        parent_exact_b64=base64.b64encode(parent.payload).decode(),parent_sha256=sha256(parent.payload).hexdigest(),
        **{k:approval[k]for k in ('before_native_sha256','record_digest','operation_digest')},financial_rebase=None)
    packet['evidence_reference']=digest(packet)
    approval['approval_reference']=p.reference(packet)
    env.update(RECEIPT_REVIEW_ONLY_PARENT_SHA256=packet['parent_sha256'],GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps({
        'review_column_cutover':config,s.STOP_RESUME_KEY:approval,p.KEY:packet}))
    return native,config,env,db,parent,ai,approval,packet


def bind(env,native,config,approval,parent,*,next_delta=None,reconcile_delta=None):
    packet=dict(schema=p.SCHEMA,approval_reference='Synthetic STOP maintenance on exact immutable parent',
        parent_exact_b64=base64.b64encode(parent.payload).decode(),parent_sha256=sha256(parent.payload).hexdigest(),
        **{k:approval[k]for k in ('before_native_sha256','record_digest','operation_digest')},financial_rebase=None)
    if next_delta is not None:
        packet['next_delta']=next_delta
    if reconcile_delta is not None:
        packet['reconcile_delta']=reconcile_delta
    packet['evidence_reference']=digest(packet)
    approval['approval_reference']=p.reference(packet)
    env.update(RECEIPT_REVIEW_ONLY_PARENT_SHA256=packet['parent_sha256'],GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps({
        'review_column_cutover':config,s.STOP_RESUME_KEY:approval,p.KEY:packet}))
    return packet


@pytest.mark.parametrize('fault',[None,'cells','digest','plan_lost','apply_lost','premature_completion',
    'registry_drift','stop_drift','plan_budget','recheck_budget'])
def test_pinned_window_dispatches_only_the_bound_delta(retained_fixture,monkeypatch,capsys,fault):
    from app.production_ledger import ProductionLedger
    from app import receipt_timing as timing
    from test_receipt_reimport_production import MemoryTransport
    native,config,approval,args,calls,port,observer,_,db,old_parent,ai=retained_fixture()
    with pytest.MonkeyPatch.context() as seed:
        seed.setattr(s,'MAX_NEW_STEPS',0)
        s.run(native,config,approval,**args,keep_stopped=True)
    parent=ProductionLedger(MemoryTransport(old_parent.payload),old_parent.binding)
    parent.begin('receipts','e'*32);parent.fail('receipts')
    env=fixture(monkeypatch,'apply')[2]
    key=digest(config)
    candidate=port.cutover_columns('capacity_plan_derived_step',key,native.transport.binding.file_id,sha256(native.payload).hexdigest())
    calls.clear()
    old=deepcopy(native.value[s.c.HISTORY][key])
    snapshot=deepcopy((parent.payload,db.rows,port.state['requests'],port.state['cases']))
    approval=resume_approval(native,config,observer)
    scope={field:candidate[field] for field in ('digest','cells')}
    if fault=='cells':
        scope['cells']=(scope['cells']+1)%4097
    elif fault=='digest':
        scope['digest']='0'*64
    elif fault=='premature_completion':
        scope=dict(cells=0,digest=s.snapshot_digest(dict(kind='done',payload=[],cells=0)))
    elif fault=='plan_lost':
        def lost(*unused):
            calls.append('capacity_plan_derived_step')
            raise StateError('synthetic_plan_lost')
        monkeypatch.setattr(port,'cutover_columns',lost)
    elif fault=='apply_lost':
        port.flags['capacity_derived_step_lost_response']=True
    packet=bind(env,native,config,approval,parent,next_delta=scope)
    authority=p.StoppedCapacityReceiptAuthority(env,parent)
    options=dict(args,guard=authority.check,keep_stopped=True,maintenance=packet)
    if fault=='registry_drift':
        def changed_observation():
            value=args['observe']()
            return dict(value,registry_sha256='0'*64) if calls else value

        options['observe']=changed_observation
    elif fault=='stop_drift':
        options['status']=lambda on,stop: not calls and args['status'](on,stop)
    elif fault in ('plan_budget','recheck_budget'):
        clock=SimpleNamespace(now=0)
        def elapsed():
            return s.MAX_RUN_SECONDS if calls and fault=='plan_budget' else clock.now

        monkeypatch.setattr(s,'time',SimpleNamespace(monotonic=elapsed))

        def slow_observation():
            if calls:
                assert fault=='recheck_budget'
                clock.now=s.MAX_RUN_SECONDS
            return args['observe']()

        options['observe']=slow_observation

    @timing.session('synthetic')
    def observed(*,apply):
        return s.run(native,config,approval,**dict(options,apply=apply))

    def stages():
        return [(row['stage'],row['outcome']) for row in timing.records(capsys.readouterr().err)
                if row['stage'] in timing.CAPACITY_STAGES]

    before=native.payload
    assert observed(apply=False)['written']==0
    assert stages()==[]
    assert calls==[] and native.payload==before
    if fault is None:
        assert observed(apply=True)['written']==0
    else:
        with pytest.raises(StateError):
            observed(apply=True)
    expected=dict(plan='raised' if fault=='plan_lost' else 'returned')
    if fault in (None,'apply_lost','registry_drift','stop_drift','recheck_budget'):
        expected['recheck']='raised' if fault in ('registry_drift','stop_drift') else 'returned'
    if fault in (None,'apply_lost'):
        expected['apply']='raised' if fault=='apply_lost' else 'returned'
    if fault is None:expected['readback']='returned'
    assert stages()==[(f'capacity_{stage}',outcome) for stage,finish in expected.items() for outcome in ('started',finish)]
    sent=['capacity_plan_derived_step']
    if fault in (None,'apply_lost'):
        sent.append('capacity_apply_derived_step')
    assert calls==sent
    after=native.value[s.c.HISTORY][key]
    record=s.guard_record(after,complete=False)
    previous=old['derived_steps']
    assert after['phase']=='started' and after['completion']==old['completion']
    assert record['before_operation']==previous['before_operation']
    assert record['resumptions'][:-1]==previous['resumptions']
    assert record['resumptions'][-1]['approval']['approval_reference']==p.reference(packet)
    assert record['steps'][:len(previous['steps'])]==previous['steps']
    if fault in (None,'apply_lost'):
        assert len(record['steps'])==len(previous['steps'])+1
        step=record['steps'][-1]
        assert step['phase']==('verified' if fault is None else 'started')
        assert s.unpack_proposal(step['proposal'],record['values'])==candidate
    else:
        assert record['steps']==previous['steps']
        assert record['current_source_digest']==previous['current_source_digest']
    assert (parent.payload,db.rows,port.state['requests'],port.state['cases'])==snapshot
    assert args['status'](False,True) and db.calls==ai.analyze_receipt.call_count==0

    after_bytes=native.payload
    with pytest.raises(StateError):
        s.run(native,config,approval,**options)
    assert native.payload==after_bytes and calls==sent
    if fault=='apply_lost':
        approval=resume_approval(native,config,observer)
        packet=bind(env,native,config,approval,parent,next_delta=scope)
        with pytest.raises(StateError):
            s.run(native,config,approval,**dict(options,maintenance=packet))
        assert native.payload==after_bytes and calls==sent
        packet=bind(env,native,config,approval,parent,reconcile_delta=dict(scope,effect='no_effect'))
        with pytest.raises(StateError):
            s.run(native,config,approval,**dict(options,maintenance=packet))
        assert native.payload==after_bytes and calls==sent

        packet=bind(env,native,config,approval,parent,reconcile_delta=dict(scope,effect='delivered'))
        reconcile_options=dict(options,maintenance=packet)
        assert s.run(native,config,approval,**dict(reconcile_options,apply=False))['written']==0
        assert native.payload==after_bytes and calls==sent
        assert s.run(native,config,approval,**reconcile_options)['written']==0
        reconciled=s.guard_record(native.value[s.c.HISTORY][key],complete=False)
        assert reconciled['steps'][:-1]==record['steps'][:-1]
        assert reconciled['steps'][-1]['phase']=='verified'
        assert reconciled['resumptions'][:-1]==record['resumptions']
        assert reconciled['resumptions'][-1]['effect']=='delivered'
        assert (parent.payload,db.rows,port.state['requests'],port.state['cases'])==snapshot
        assert args['status'](False,True) and calls==sent


@pytest.mark.parametrize('update,allowed', [
    ({'reconcile_delta': {'digest': 'a'*64, 'cells': 4095, 'effect': 'delivered'}}, True),
    ({'reconcile_delta': {'digest': 'a'*64, 'cells': 4095, 'effect': 'no_effect'}}, True),
    ({'reconcile_delta': {'digest': 'a'*64, 'cells': 4095, 'effect': 'read_only'}}, False),
    ({'reconcile_delta': {'digest': 'a'*64, 'cells': 4097, 'effect': 'delivered'}}, False),
    ({'reconcile_delta': {'digest': 'a'*64, 'cells': 4095, 'effect': 'delivered'},
      'next_delta': {'digest': 'b'*64, 'cells': 12}}, False),
])
def test_lost_apply_reconciliation_is_separately_pinned_to_one_effect(monkeypatch, update, allowed):
    _, _, _, _, _, _, _, packet = fixture(monkeypatch)
    original = p.reference(packet)
    packet.update(update)
    with pytest.raises(StateError):
        p.checked(packet)
    packet['evidence_reference'] = digest({k: v for k, v in packet.items() if k != 'evidence_reference'})
    if allowed:
        assert p.checked(packet) == packet and p.reference(packet) != original
    else:
        with pytest.raises(StateError):
            p.checked(packet)


def test_scope_is_validated_and_bound_to_the_approved_maintenance_evidence(monkeypatch):
    _,_,env,_,_,_,_,packet=fixture(monkeypatch)
    original=p.reference(packet)
    packet['next_delta']=dict(digest='a'*64,cells=4095)
    with pytest.raises(StateError):
        p.checked(packet)
    packet['evidence_reference']=digest({k:v for k,v in packet.items() if k!='evidence_reference'})
    assert p.checked(packet)==packet and p.reference(packet)!=original
    owner=json.loads(env['GOOGLE_RECEIPT_OWNER_TOKEN_JSON'])
    owner[p.KEY]=packet
    env['GOOGLE_RECEIPT_OWNER_TOKEN_JSON']=json.dumps(owner)
    with pytest.raises(StateError):
        p.configuration(env)
    for bad in (None,dict(digest='a'*64,cells=True),dict(digest='a'*64,cells=4097),dict(digest='z'*64,cells=4095)):
        packet['next_delta']=bad
        packet['evidence_reference']=digest({k:v for k,v in packet.items() if k!='evidence_reference'})
        with pytest.raises(StateError):
            p.checked(packet)


def test_explicit_metadata_authority_preserves_pending_and_cannot_write_finance(monkeypatch):
    native,_,env,db,parent,ai,_,_=fixture(monkeypatch)
    before=deepcopy((native.value,db.rows,parent.value));wire=parent.payload
    with pytest.raises(StateError):ReviewOnlyReceiptAuthority(env,parent).check()
    authority=p.StoppedCapacityReceiptAuthority(env,parent);authority.check()
    with pytest.raises(StateError,match='financial_write_forbidden'):
        NativeReceiptWriter(db,authority,clock=lambda:'synthetic').apply({},verify_intent=lambda _:pytest.fail('financial intent reached'))
    assert parent.payload==wire and (native.value,db.rows,parent.value)==before
    assert db.calls==ai.analyze_receipt.call_count==0


@pytest.mark.parametrize('fault',['missing_record','untyped_stop','schedule','other_scope','wrong_actor','rerun','parent_change','claim_attempt','bad_binding','bad_root_pin','bank_pending','bad_reference'])
def test_unbound_or_broader_request_never_gets_metadata_authority(monkeypatch,fault):
    native,_,env,db,parent,ai,approval,packet=fixture(monkeypatch)
    owner=json.loads(env['GOOGLE_RECEIPT_OWNER_TOKEN_JSON'])
    if fault=='missing_record':owner.pop(p.KEY)
    elif fault=='untyped_stop':owner[s.RESUME_KEY]=owner.pop(s.STOP_RESUME_KEY)
    elif fault=='schedule':env['GITHUB_EVENT_NAME']='schedule'
    elif fault=='other_scope':env['MANUAL_SCOPE']='core'
    elif fault=='wrong_actor':env['GITHUB_TRIGGERING_ACTOR']='different-synthetic-owner'
    elif fault=='rerun':env['GITHUB_RUN_ATTEMPT']='2'
    elif fault=='parent_change':parent.begin('bank','f'*32)
    elif fault=='claim_attempt':env['RECEIPT_PARENT_ATTEMPT']='e'*32
    elif fault=='bad_binding':env['RECEIPT_REVIEW_ONLY_PARENT_SHA256']='0'*64
    elif fault=='bad_root_pin':
        owner[p.KEY]['before_native_sha256']='0'*64
        owner[p.KEY]['evidence_reference']=digest({k:v for k,v in owner[p.KEY].items()if k!='evidence_reference'})
    elif fault=='bad_reference':owner[s.STOP_RESUME_KEY]['approval_reference']='Synthetic unbound reference'
    elif fault=='bank_pending':
        parent.begin('bank','f'*32);owner[p.KEY].update(parent_exact_b64=base64.b64encode(parent.payload).decode(),parent_sha256=sha256(parent.payload).hexdigest())
        owner[p.KEY]['evidence_reference']=digest({k:v for k,v in owner[p.KEY].items()if k!='evidence_reference'})
        env['RECEIPT_REVIEW_ONLY_PARENT_SHA256']=owner[p.KEY]['parent_sha256']
    env['GOOGLE_RECEIPT_OWNER_TOKEN_JSON']=json.dumps(owner)
    before=deepcopy((native.value,db.rows,parent.value));wire=parent.payload
    with pytest.raises(StateError):p.StoppedCapacityReceiptAuthority(env,parent).check()
    assert parent.payload==wire and (native.value,db.rows,parent.value)==before
    assert db.calls==ai.analyze_receipt.call_count==0


@pytest.mark.parametrize('mode',['preview','apply'])
def test_existing_shared_owner_never_claims_or_releases_pending_parent(monkeypatch,tmp_path,mode):
    native,_,env,db,parent,ai,_,_=fixture(monkeypatch,mode)
    env.pop('RECEIPT_REVIEW_ONLY_PARENT_SHA256')
    env.update(GEMINI_API_KEY='SYNTHETIC_NEVER_AI',GOOGLE_GMAIL_TOKEN_JSON='SYNTHETIC_NEVER_MAIL')
    wire=parent.payload;before=deepcopy((native.value,db.rows,parent.value));seen=[]
    def child(source,*,apply,env):
        assert source=='receipts'and apply==(mode=='apply')
        assert not set(env)&{'GEMINI_API_KEY','GOOGLE_GMAIL_TOKEN_JSON','RECEIPT_PARENT_ATTEMPT'}
        p.StoppedCapacityReceiptAuthority(env,parent).check();seen.append(source)
        return dict(found=1,written=0,needs_review=1,failure=0)
    monkeypatch.setattr(flow,'invoke',child)
    assert flow.assemble(env,tmp_path,apply=mode=='apply',bank_apply=False,ledger=parent)['receipts']()['written']==0
    assert seen==['receipts']and parent.payload==wire and (native.value,db.rows,parent.value)==before
    assert db.calls==ai.analyze_receipt.call_count==0


def test_authority_admission_cannot_substitute_for_native_preflight(monkeypatch):
    native,config,env,db,parent,ai,approval,_=fixture(monkeypatch)
    p.StoppedCapacityReceiptAuthority(env,parent).check()
    with pytest.raises(StateError):s.preflight(native,config,approval)
    assert db.calls==ai.analyze_receipt.call_count==0


def test_every_omitted_native_dependency_still_must_be_ready(monkeypatch):
    from app import google_clients as clients,drive_run_state as state
    _,_,env,_,parent,_,_,_=fixture(monkeypatch)
    env.update(SPREADSHEET_ID='synthetic-sheet',KAKEIBO_STATE_FOLDER_ID='synthetic-folder',
        AMAZON_STATE_FILE_ID='synthetic-amazon-file',AUPAY_CARD_STATE_FILE_ID='synthetic-card-file',BANK_STATE_FILE_ID='synthetic-bank-file')
    monkeypatch.setattr(clients,'read_only_drive_service',lambda:object())
    monkeypatch.setattr(state,'DriveStateTransport',lambda *a:object())
    calls=[]
    class Native:
        def __init__(self,*a):calls.append(1)
        def inspect(self):return dict(phase='pending'if len(calls)==2 else'ready')
    monkeypatch.setattr(state,'DurableState',Native)
    wire=parent.payload
    with pytest.raises(StateError):p.verify_dependencies(env,parent)
    assert len(calls)==2 and parent.payload==wire


def test_real_script_windows_preserve_failed_parent_and_both_old_intents(retained_fixture,monkeypatch):
    from app.production_ledger import ProductionLedger
    from test_receipt_reimport_production import MemoryTransport
    native,config,approval,args,calls,port,observer,plan,db,old_parent,ai=retained_fixture()
    with pytest.MonkeyPatch.context()as seed:
        seed.setattr(s,'MAX_NEW_STEPS',0)
        assert s.run(native,config,approval,**args,keep_stopped=True)['written']==0
    parent=ProductionLedger(MemoryTransport(old_parent.payload),old_parent.binding)
    parent.begin('receipts','e'*32);parent.fail('receipts');wire=parent.payload
    env=fixture(monkeypatch,'apply')[2]
    before=deepcopy(native.value[s.c.HISTORY][digest(config)])
    approval=resume_approval(native,config,observer)
    monkeypatch.setattr(s,'MAX_NEW_STEPS',1);windows=0;bounded_completion=False
    while native.value[s.c.HISTORY][digest(config)]['phase']!='verified':
        try:
            completed=s.c.check_readback(plan,*args['capture']())['verified']
        except StateError:
            completed=False
        next_delta=None
        if completed:
            next_delta=dict(cells=0,digest=s.snapshot_digest(dict(kind='done',payload=[],cells=0)))
        packet=bind(env,native,config,approval,parent,next_delta=next_delta)
        authority=p.StoppedCapacityReceiptAuthority(env,parent)
        before_call_count=len(calls)
        before_steps=deepcopy(native.value[s.c.HISTORY][digest(config)]['derived_steps']['steps'])
        assert s.run(native,config,approval,**dict(args,guard=authority.check),keep_stopped=True,maintenance=packet)['written']==0
        assert parent.payload==wire and args['status'](False,True)
        windows+=1;assert windows<10
        record=s.guard_record(native.value[s.c.HISTORY][digest(config)],complete=False)
        assert record['resumptions'][-1]['approval']['approval_reference']==p.reference(packet)
        if completed:
            assert calls[before_call_count:]==['capacity_plan_derived_step']
            assert record['steps']==before_steps and record['readback']['verified']
            bounded_completion=True
        approval=resume_approval(native,config,observer)
    operation=native.value[s.c.HISTORY][digest(config)]
    assert operation['completion']==before['completion']and operation['derived_steps']['before_operation']==before['derived_steps']['before_operation']
    assert not set(calls)&{'capacity_finish','capacity_resume'}
    assert db.calls==ai.analyze_receipt.call_count==0 and windows>1 and bounded_completion
    packet=bind(env,native,config,approval,parent);raw=native.payload;history=deepcopy(calls)
    assert s.run(native,config,approval,**dict(args,guard=p.StoppedCapacityReceiptAuthority(env,parent).check),keep_stopped=True,maintenance=packet)['written']==0
    assert native.payload==raw and calls==history and parent.payload==wire


@pytest.mark.parametrize('mode',['preview','apply'])
@pytest.mark.parametrize('selected',[False,True])
def test_actual_main_entry_keeps_default_denial_and_selected_parent_exact(monkeypatch,tmp_path,capsys,mode,selected):
    import sys
    from app import private_state_bindings as bindings,google_clients as clients,drive_run_state as state
    native,_,env,db,parent,ai,_,_=fixture(monkeypatch,mode)
    env.update(SPREADSHEET_ID=parent.binding.spreadsheet_id,KAKEIBO_STATE_FOLDER_ID=parent.binding.folder_id,
        KAKEIBO_RUN_LEDGER_FILE_ID=parent.binding.file_id,AMAZON_STATE_FILE_ID='synthetic-amazon-file',
        AUPAY_CARD_STATE_FILE_ID='synthetic-card-file',BANK_STATE_FILE_ID='synthetic-bank-file')
    if not selected:
        owner=json.loads(env['GOOGLE_RECEIPT_OWNER_TOKEN_JSON']);owner.pop(p.KEY)
        env['GOOGLE_RECEIPT_OWNER_TOKEN_JSON']=json.dumps(owner)
    monkeypatch.setattr(flow.os,'environ',dict(env))
    monkeypatch.setattr(sys,'argv',['synthetic-production','--mode',mode,'--scope','drive_receipts'])
    monkeypatch.setattr(flow.subprocess,'check_output',lambda *a,**k:env['GITHUB_SHA'])
    monkeypatch.setattr(bindings,'decode_environment',lambda value,*,canary_target:(value,canary_target))
    for name in ('read_only_drive_service','drive_service'):monkeypatch.setattr(clients,name,lambda:object())
    monkeypatch.setattr(flow,'DriveStateTransport',lambda *a:object())
    monkeypatch.setattr(flow,'ProductionLedger',lambda *a:parent)
    monkeypatch.setattr(state,'DriveStateTransport',lambda *a:object())
    inspected=[]
    class Native:
        def __init__(self,*a):inspected.append(1)
        def inspect(self):return dict(phase='ready')
    monkeypatch.setattr(state,'DurableState',Native)
    calls=[]
    def child(source,*,apply,env):
        p.StoppedCapacityReceiptAuthority(env,parent).check();calls.append(source)
        return dict(found=1,written=0,needs_review=1,failure=0)
    monkeypatch.setattr(flow,'invoke',child)
    wire=parent.payload;before=deepcopy((native.value,db.rows,parent.value))
    if selected:flow.main()
    else:
        with pytest.raises(SystemExit):flow.main()
    report=json.loads(capsys.readouterr().out.splitlines()[-1])
    assert report['success']is selected
    assert calls==(['receipts']if selected else[])and len(inspected)==(3 if selected else 0)
    assert parent.payload==wire and (native.value,db.rows,parent.value)==before
    assert db.calls==ai.analyze_receipt.call_count==0


def test_production_factory_selects_only_explicit_stopped_metadata_type(monkeypatch):
    from types import SimpleNamespace
    from app import receipt_hosted as hosted,google_clients as clients,drive_run_state as state
    _,_,env,_,parent,_,_,_=fixture(monkeypatch)
    env.update(KAKEIBO_STATE_FOLDER_ID=parent.binding.folder_id,KAKEIBO_RUN_LEDGER_FILE_ID=parent.binding.file_id)
    monkeypatch.setattr(clients,'read_only_drive_service',lambda:object())
    monkeypatch.setattr(state,'DriveStateTransport',lambda *a:parent.transport)
    authority=hosted.production_authority(SimpleNamespace(spreadsheet_id=parent.binding.spreadsheet_id),env)
    assert type(authority)is p.StoppedCapacityReceiptAuthority
    authority.check()
    owner=json.loads(env['GOOGLE_RECEIPT_OWNER_TOKEN_JSON']);owner.pop(p.KEY)
    env['GOOGLE_RECEIPT_OWNER_TOKEN_JSON']=json.dumps(owner)
    authority=hosted.production_authority(SimpleNamespace(spreadsheet_id=parent.binding.spreadsheet_id),env)
    assert type(authority)is ReviewOnlyReceiptAuthority
    with pytest.raises(StateError):authority.check()
