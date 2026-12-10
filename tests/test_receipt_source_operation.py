"""Actual existing Script/transport; installation has no financial/UI effect."""
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
import json
import pytest
from app import receipt_source_operation as op,receipt_shared_sources as shared
from app.receipt_hosted import ReceiptOwner
from app.page_receipt_model import digest
from app.drive_run_state import StateError
from test_receipt_native_migration import rig as migration_rig


def rig(monkeypatch):
    runtime,transport,ai,port,accounting,args,parent,service,bound=migration_rig(monkeypatch)
    plan=deepcopy(runtime.owner.store.value[shared.KEY]);bound.read_installed=lambda:deepcopy(plan);bound.stage_enabled=False
    value=deepcopy(runtime.owner.store.value);value.pop(shared.KEY);runtime.owner.store.save(value)
    port.state['properties'].pop('RECEIPT_REVIEW_SHARED_SOURCES_JSON')
    port.install_source_bindings=lambda operation_id,file_id,payload_sha256:port.call(dict(action='source_binding_install',
        command=dict(action='install',operation_id=operation_id,file_id=file_id,payload_sha256=payload_sha256)))
    record=dict(schema=op.SCHEMA,native_file_id=transport.binding.file_id,review_spreadsheet_id='synthetic-sheet-b',plan=plan,approval_reference='Explicit synthetic operator approval')
    config=dict(mode='install',record=record)
    def observe():
        return dict(financial_sha256=digest(service.db.rows),financial_metadata_sha256='a'*64,
            ui_sha256=digest({k:port.state.get(k) for k in ('cases','requests','ui')}),other_sheets_sha256='b'*64,
            originals_sha256=digest([b['metadata'] for b in shared.all_bindings(plan)]),
            script_peer_sha256=port.status()['source_binding_operator']['peer_properties_sha256'])
    return runtime,transport,ai,port,accounting,args,parent,service,bound,config,observe


def test_preview_is_fully_read_only_then_install_sets_only_fixed_plan_property_and_append_only_record(monkeypatch):
    runtime,transport,ai,port,accounting,_,parent,service,bound,config,observe=rig(monkeypatch)
    before_raw=transport.read();before=deepcopy((runtime.owner.store.value,service.db.rows,parent.value))
    assert op.operate(runtime.owner.store,config,port,runtime.writer.authority,runtime.purpose_services,bound,observe,apply=False)['native_cases']==9
    assert transport.read()==before_raw and 'RECEIPT_REVIEW_SHARED_SOURCES_JSON' not in port.state['properties']
    result=op.operate(runtime.owner.store,config,port,runtime.writer.authority,runtime.purpose_services,bound,observe,apply=True)
    assert result['source_bindings_installed']==1 and result['financial_write_count']==0
    after=runtime.owner.store.value;assert {k:v for k,v in after.items() if k not in {shared.KEY,op.HISTORY}}==before[0]
    operation=after[op.HISTORY][digest(config['record'])]
    assert operation['started']['before_native_sha256']==sha256(before_raw).hexdigest()
    assert operation['phase']=='complete' and operation['completion']['verified']
    assert ReceiptOwner(runtime.owner.store).read()['financial_write_enabled'] is False
    assert (service.db.rows,parent.value)==before[1:] and ai.analyze_receipt.call_count==accounting.calls==0
    assert port.calls.count('intake')==0 and port.calls.count('source_binding_install')==1
    with pytest.raises(StateError):op.operate(runtime.owner.store,config,port,runtime.writer.authority,runtime.purpose_services,bound,observe,apply=True)
    assert port.calls.count('source_binding_install')==1


def test_unknown_install_reply_keeps_original_started_record_and_never_resends_or_clears_it(monkeypatch):
    runtime,transport,_,port,_,_,_,service,bound,config,observe=rig(monkeypatch)
    original=port.install_source_bindings
    def lost(*args):original(*args);raise TimeoutError('synthetic delivery unknown')
    port.install_source_bindings=lost;before=deepcopy(service.db.rows)
    with pytest.raises(TimeoutError):op.operate(runtime.owner.store,config,port,runtime.writer.authority,runtime.purpose_services,bound,observe,apply=True)
    pending=deepcopy(runtime.owner.store.value);operation=pending[op.HISTORY][digest(config['record'])]
    assert operation['phase']=='started' and 'completion' not in operation
    assert 'RECEIPT_REVIEW_SHARED_SOURCES_JSON' in port.state['properties']
    with pytest.raises(StateError,match='unknown_no_retry'):ReceiptOwner(runtime.owner.store)
    with pytest.raises(StateError):op.operate(runtime.owner.store,config,port,runtime.writer.authority,runtime.purpose_services,bound,observe,apply=True)
    assert runtime.owner.store.value==pending and port.calls.count('source_binding_install')==1 and service.db.rows==before


@pytest.mark.parametrize('change',['wrong_native','wrong_book','missing_receiver','native_reference'])
def test_preflight_rejects_misbound_components_before_any_metadata_write(monkeypatch,change):
    runtime,transport,_,port,_,_,_,_,bound,config,observe=rig(monkeypatch)
    if change=='wrong_native':config['record']['native_file_id']='other-synthetic-native-file'
    if change=='wrong_book':config['record']['review_spreadsheet_id']='other-synthetic-review-book'
    if change=='native_reference':
        value=deepcopy(runtime.owner.store.value);next(iter(value['confirmation_items'].values()))['reason']='newer native state';runtime.owner.store.save(value)
    if change=='missing_receiver':
        status=port.status
        def old_receiver():
            result=status();result.pop('source_binding_operator');return result
        port.status=old_receiver
    before=transport.read()
    with pytest.raises(StateError):op.operate(runtime.owner.store,config,port,runtime.writer.authority,runtime.purpose_services,bound,observe,apply=True)
    assert transport.read()==before and port.calls.count('source_binding_install')==0


def test_config_selector_never_intercepts_schedules_or_combines_financial_operations(monkeypatch):
    *_,config,_observe=rig(monkeypatch)
    env=dict(GITHUB_EVENT_NAME='schedule',MANUAL_SCOPE='drive_receipts',MANUAL_MODE='apply',GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(dict(review_source_binding_installation=config['record'])))
    assert op.selected_configuration(env) is None
    env['GITHUB_EVENT_NAME']='workflow_dispatch';assert op.selected_configuration(env)==config
    for k in ('review_manual_posting','review_column_cutover','review_draft_reconciliation'):
        info=dict(review_source_binding_installation=config['record']);info[k]={}
        with pytest.raises(StateError):op.configuration(dict(env,GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(info)))


@pytest.mark.parametrize('field,value',[('GITHUB_EVENT_NAME','schedule'),('GITHUB_RUN_ATTEMPT','2'),('GITHUB_ACTOR','other'),('MANUAL_SCOPE','core'),('RUNNER_DEBUG','1')])
def test_existing_operator_actor_attempt_and_scope_boundary_remains_mandatory(field,value):
    env=dict(GITHUB_EVENT_NAME='workflow_dispatch',GITHUB_RUN_ATTEMPT='1',GITHUB_ACTOR='owner',GITHUB_TRIGGERING_ACTOR='owner',GITHUB_REPOSITORY='owner/repo',
        MANUAL_SCOPE='drive_receipts',MANUAL_MODE='preview',RECEIPT_HOSTED_REVIEW_BINDING='existing-bound-script')
    op.execution_request(env)
    with pytest.raises(StateError):op.execution_request(dict(env,**{field:value}))


@pytest.mark.parametrize('apply',[False,True])
@pytest.mark.parametrize('operation',['install','reconcile_intake'])
def test_real_parent_receipt_child_and_script_preserve_metadata_only_boundary(monkeypatch,tmp_path,apply,operation):
    from unittest.mock import Mock
    from app import production_flow as flow,production_source as source,receipt_hosted as hosted
    from app import receipt_confirmation_production as context,google_clients as clients
    from app import receipt_hosted_review as review,receipt_parent_recovery as recovery
    from app.receipt_hosted_writer import ReviewOnlyReceiptAuthority
    from app.production_ledger import ProductionLedger,initial_ledger
    from test_receipt_reimport_production import MemoryTransport
    from test_receipt_purpose_owner import review_only_plan
    from test_receipt_purpose_owner import manual_rig
    runtime,transport,ai,port,accounting,_,old_parent,service,bound,config,_=rig(monkeypatch)
    manual,*_rest=manual_rig(monkeypatch)
    entry=_rest[6]
    manual_entry=entry;plan=review_only_plan(runtime,manual_entry)
    if operation=='reconcile_intake':
        from test_receipt_native_intake_reconciliation import stopped
        runtime,transport,ai,port,accounting,old_parent,service,bound,record,entry,_=stopped(monkeypatch)
        plan=review_only_plan(runtime,manual_entry)
        config=dict(mode='reconcile_intake',record=record,pointer=dict(schema=shared.KEY,native_file_id=bound.native_file_id,digest=bound.expected_digest))
        from app import receipt_review_column_cutover as column
        monkeypatch.setattr(column,'read_grid',lambda *_:None)
        def verify(catalog,grid,current):
            assert catalog==port.state['cases'] and grid is None and current==record
            assert port.lookup_case(entry['case_id'],entry['request_id'])==entry
            return deepcopy(entry)
        monkeypatch.setattr(op,'verify_intake_view',verify)
    parent=ProductionLedger(MemoryTransport(initial_ledger(old_parent.binding)),old_parent.binding)
    env=dict(runtime.writer.authority.env,GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(dict(review_only_plan=plan,review_source_binding_installation=config['record'])),
        RECEIPT_CONFIRMATION_BINDING='synthetic-native-binding',RECEIPT_HOSTED_REVIEW_BINDING='synthetic-owner-binding',
        GEMINI_API_KEY='SYNTHETIC_NEVER_AI',GOOGLE_GMAIL_TOKEN_JSON='SYNTHETIC_NEVER_MAIL',GITHUB_STEP_SUMMARY='SYNTHETIC_PRIVATE',
        GITHUB_EVENT_NAME='workflow_dispatch',GITHUB_RUN_ATTEMPT='1',GITHUB_ACTOR='tmoriuchi1401-source',GITHUB_TRIGGERING_ACTOR='tmoriuchi1401-source',
        MANUAL_SCOPE='drive_receipts',MANUAL_MODE='apply' if apply else 'preview')
    env.pop('RECEIPT_PARENT_ATTEMPT',None)
    if operation=='reconcile_intake':
        env['GOOGLE_RECEIPT_OWNER_TOKEN_JSON']=json.dumps(dict(review_only_plan=plan,review_shared_sources=config['pointer'],review_shared_source_intake_reconciliation=record))
    settings=SimpleNamespace(spreadsheet_id='synthetic-sheet',receipt_drive_folder_id=runtime.owner.store.value['manifest']['folder_id'],validate=Mock())
    port.state['config']['folder_id']=settings.receipt_drive_folder_id
    binding=dict(port.status()['binding'])
    monkeypatch.setattr(context,'open_context',lambda *_:(settings,runtime.owner.store,service.db,Mock()))
    monkeypatch.setattr(source,'SheetsDB',lambda *_a,**_kw:SimpleNamespace(sid=settings.spreadsheet_id,svc=Mock()))
    monkeypatch.setattr(clients,'read_only_sheets_service',lambda:object())
    monkeypatch.setattr(source,'read_only_sheets_service',lambda:object())
    monkeypatch.setattr(source,'make_receipt_pipeline',lambda *_:pytest.fail('AI factory'))
    monkeypatch.setattr(hosted,'production_authority',lambda _settings,current:ReviewOnlyReceiptAuthority(current,parent))
    monkeypatch.setattr(review,'_open_port',lambda *_:(port,binding))
    observer=SimpleNamespace(_get=lambda *_a,**_kw:deepcopy({k:port.state.get(k) for k in ('ui','cases','requests')}),
        catalog=lambda:deepcopy(port.state['cases']),book_metadata=lambda:dict(sheets=[dict(properties=dict(title='確認'))]))
    monkeypatch.setattr(review,'open_registration_observer',lambda *_:observer)
    monkeypatch.setattr(op,'proposed_services',lambda *_:(runtime.purpose_services,bound))
    monkeypatch.setattr(recovery,'financial_observation',lambda *_:dict(financial_sha256=digest(service.db.rows),financial_metadata_sha256='a'*64))
    node_run=flow.subprocess.run;seen=[];before_parent=parent.payload;before_native=transport.read();before_finance=deepcopy(service.db.rows)
    def child(command,**kw):
        if command[0]=='node':return node_run(command,**kw)
        current=kw['env'];seen.append(command)
        assert command[2:]==['app.production_source','receipts','apply' if apply else 'preview']
        assert current['GOOGLE_RECEIPT_OWNER_TOKEN_JSON']==env['GOOGLE_RECEIPT_OWNER_TOKEN_JSON']
        assert current['RECEIPT_REVIEW_ONLY_PARENT_SHA256']==sha256(before_parent).hexdigest()
        assert not set(current)&{'GEMINI_API_KEY','GOOGLE_GMAIL_TOKEN_JSON','GITHUB_STEP_SUMMARY'}
        with monkeypatch.context() as scope:
            for k in ('GOOGLE_RECEIPT_OWNER_TOKEN_JSON','GEMINI_API_KEY','GOOGLE_GMAIL_TOKEN_JSON','GITHUB_STEP_SUMMARY'):
                scope.delenv(k,raising=False)
            for k,v in current.items():scope.setenv(k,str(v))
            result=source.receipts(settings,apply=apply)
        return SimpleNamespace(returncode=0,stdout=json.dumps(result),stderr='')
    monkeypatch.setattr(flow.subprocess,'run',child)
    result=flow.assemble(env,tmp_path,apply=apply,bank_apply=False,ledger=parent)['receipts']()
    assert len(seen)==1 and result['written']==0
    assert parent.transport.read()==before_parent and service.db.rows==before_finance
    assert accounting.calls==ai.analyze_receipt.call_count==0
    if operation=='reconcile_intake':
        if apply:assert runtime.owner.store.value[op.INTAKE_HISTORY][digest(record)]['phase']=='complete'
        else:assert transport.read()==before_native
        assert port.calls.count('claim')==0
    elif apply:assert result['source_bindings_installed']==1 and port.calls.count('source_binding_install')==1
    else:assert transport.read()==before_native and port.calls.count('source_binding_install')==0


@pytest.mark.parametrize('apply',[False,True])
def test_lost_source_configuration_cannot_fall_back_to_original_scan_or_ai(monkeypatch,tmp_path,apply):
    from app import production_source as source
    marker=tmp_path/'scan.json';marker.write_text(json.dumps(dict(source_operation=op.SCHEMA)),encoding='utf-8')
    monkeypatch.setenv('RECEIPT_SCAN_PLAN',str(marker));monkeypatch.delenv('GOOGLE_RECEIPT_OWNER_TOKEN_JSON',raising=False)
    monkeypatch.setattr(source,'SheetsDB',lambda *_a,**_kw:object())
    monkeypatch.setattr(source,'read_only_sheets_service',lambda:object())
    monkeypatch.setattr(source,'make_receipt_pipeline',lambda *_:pytest.fail('AI fallback'))
    with pytest.raises(ValueError,match='receipt_review_only_scan_invalid'):
        source.receipts(SimpleNamespace(spreadsheet_id='synthetic-financial',validate=lambda **_:None),apply=apply)


@pytest.mark.parametrize('apply',[False,True])
@pytest.mark.parametrize('fault',[None,'actor','attempt','sha','parent'])
def test_restore_without_legacy_plan_binds_ready_parent_before_real_scan(monkeypatch,tmp_path,apply,fault):
    from app import production_flow as flow,receipt_source_restoration as restore,receipt_source_identity as identity
    from app.receipt_hosted_writer import ReviewOnlyReceiptAuthority
    from app.production_ledger import ProductionLedger,initial_ledger
    from test_receipt_reimport_production import MemoryTransport
    from test_shared_original_script_boundary import rig as shared_rig
    from test_receipt_source_restoration import baseline
    boundary=flow.verify_execution_boundary
    runtime,transport,ai,port,accounting,_,old_parent,_,entry,db,meta,_=shared_rig(
        monkeypatch,'pdf_accounting',item_count=1,classification='normal')
    monkeypatch.setattr(flow,'verify_execution_boundary',boundary)
    native=runtime.owner.store;plan=native.value[shared.KEY]
    old=next(b['metadata'] for b in shared.all_bindings(plan) if b['metadata']['id']==entry['source']['source_id'])
    base=baseline(entry['source'],meta,old)
    proofs={digest(base['source']):identity.verify(base,[base['owner']]*2,[base['service_account']]*2)}
    record=dict(schema=restore.SCHEMA,native_file_id=transport.binding.file_id,review_spreadsheet_id='synthetic-review-book',
        before_native_sha256=sha256(native.payload).hexdigest(),before_root_digest=digest(native.value),before_receiver_root_digest='c'*64,
        baselines=[base],registration=None,observations={k:'a'*64 for k in restore.OBSERVATIONS},observed_sources=proofs,
        approval_reference='Synthetic parent composition regression')
    record['observations']['originals_sha256']=digest(proofs)
    pointer=dict(schema=shared.KEY,native_file_id=transport.binding.file_id,digest=plan['digest'])
    env=dict(runtime.writer.authority.env,GITHUB_EVENT_NAME='workflow_dispatch',GITHUB_RUN_ATTEMPT='1',
        GITHUB_ACTOR='tmoriuchi1401-source',GITHUB_TRIGGERING_ACTOR='tmoriuchi1401-source',MANUAL_SCOPE='drive_receipts',
        MANUAL_MODE='apply' if apply else 'preview',RECEIPT_CONFIRMATION_BINDING='synthetic-bound-native',
        RECEIPT_HOSTED_REVIEW_BINDING='synthetic-bound-owner',GEMINI_API_KEY='SYNTHETIC_NO_AI',GOOGLE_GMAIL_TOKEN_JSON='SYNTHETIC_NO_MAIL',
        GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(dict(review_source_binding_installation=restore.packed(record),review_shared_sources=pointer)))
    env.pop('RECEIPT_PARENT_ATTEMPT',None)
    parent=ProductionLedger(MemoryTransport(initial_ledger(old_parent.binding)),old_parent.binding)
    if fault=='actor':env['GITHUB_ACTOR']='other'
    if fault=='attempt':env['GITHUB_RUN_ATTEMPT']='2'
    if fault=='sha':env['KAKEIBO_VALIDATED_MAIN_SHA']='0'*40
    if fault=='parent':parent.begin('bank','b'*32)
    before=deepcopy((native.value,db.data,parent.payload));seen=[]
    monkeypatch.setattr('app.receipt_confirmation_production.open_context',lambda *_:(None,native,None,None))
    node=flow.subprocess.run
    def child(command,**kw):
        if command[0]=='node':return node(command,**kw)
        current=kw['env'];ReviewOnlyReceiptAuthority(current,parent).check();op.execution_request(current)
        assert current['RECEIPT_REVIEW_ONLY_PARENT_SHA256']==sha256(parent.payload).hexdigest()
        assert 'RECEIPT_PARENT_ATTEMPT' not in current and not set(current)&{'GEMINI_API_KEY','GOOGLE_GMAIL_TOKEN_JSON'}
        assert json.loads(Path(current['RECEIPT_SCAN_PLAN']).read_text())==dict(
            sources=[],multipage_sources=[],hosted_receipts=True,review_only=True,source_operation=op.SCHEMA)
        seen.append(command)
        return SimpleNamespace(returncode=0,stdout=json.dumps(dict(found=1,written=0)),stderr='')
    monkeypatch.setattr(flow.subprocess,'run',child)
    call=lambda:flow.assemble(env,tmp_path,apply=apply,bank_apply=False,ledger=parent)['receipts']()
    if fault:
        with pytest.raises(StateError):call()
        assert not seen
    else:
        result=call();assert result['written']==0 and result['found']==1 and len(seen)==1
    assert (native.value,db.data,parent.payload)==before
    assert ai.analyze_receipt.call_count==accounting.calls==0


def test_unknown_initial_native_save_stops_before_script_rpc_and_preserves_started_evidence(monkeypatch):
    runtime,transport,_,port,_,_,_,_,bound,config,observe=rig(monkeypatch)
    original=runtime.owner.store.save
    def lost(value):original(value);raise TimeoutError('synthetic native acknowledgement unknown')
    monkeypatch.setattr(runtime.owner.store,'save',lost)
    with pytest.raises(TimeoutError):op.operate(runtime.owner.store,config,port,runtime.writer.authority,runtime.purpose_services,bound,observe,apply=True)
    assert port.calls.count('source_binding_install')==0
    record=runtime.owner.store.value[op.HISTORY][digest(config['record'])]
    assert record['phase']=='started' and 'completion' not in record
    with pytest.raises(StateError,match='unknown_no_retry'):ReceiptOwner(runtime.owner.store)


@pytest.mark.parametrize('change',['pointer','observations','operation_id'])
def test_corrupted_completed_installation_history_remains_fenced(monkeypatch,change):
    runtime,_,_,port,_,_,_,_,bound,config,observe=rig(monkeypatch)
    op.operate(runtime.owner.store,config,port,runtime.writer.authority,runtime.purpose_services,bound,observe,apply=True)
    value=deepcopy(runtime.owner.store.value);record=value[op.HISTORY][digest(config['record'])]
    if change=='pointer':record['completion']['pointer']['digest']='b'*64
    if change=='observations':record['started']['observations'].pop('ui_sha256')
    if change=='operation_id':record['operation_id']='c'*64
    runtime.owner.store.save(value)
    with pytest.raises(StateError,match='unknown_no_retry'):ReceiptOwner(runtime.owner.store)
