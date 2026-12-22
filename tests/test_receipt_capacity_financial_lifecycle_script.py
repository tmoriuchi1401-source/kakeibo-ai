"""Actual old-column Root pause, Script migration and exact prior-ON restore."""
from copy import deepcopy
from hashlib import sha256
from unittest.mock import Mock
from types import SimpleNamespace
import pytest
from app.drive_run_state import StateError
from app import receipt_capacity_financial_pause as pause,receipt_financial_setting as setting
from app import receipt_review_capacity_cutover as c,receipt_review_capacity_restore as restore
from test_receipt_normal_scope import rig
from test_receipt_column_cutover import ScriptObserver
from test_receipt_capacity_backup import encoded,metadata


@pytest.mark.parametrize('recover',[False,'known_before_effect','unknown_after_pause','unknown_continuation_no_effect','unknown_after_initial'])
def test_existing_on_survives_actual_same_tab_capacity_maintenance_without_financial_effects(monkeypatch,recover):
    runtime,transport,ai,port,db,parent,entry,settings,_=rig(monkeypatch,columns=True,capacity=40)
    native=runtime.owner.store;whole=deepcopy(native.value);whole['receipt_hosted_v1']['financial_write_enabled']=True;native.save(whole)
    from app.receipt_review_column_migration import literal
    # register_case edits the harness's effective grid directly. Model the
    # corresponding Google userEnteredValue too, retaining generated formulas.
    for r,row in enumerate(port.state['column_grid']):
        for col,value in enumerate(row):
            cell=port.state.setdefault('column_cells',{}).setdefault(f'{r+1}:{col+1}',{})
            if 'formulaValue'not in cell.get('userEnteredValue',{})and (value!=''or cell.get('userEnteredValue')):
                cell['userEnteredValue']=literal(value)
    for field in ('drive_metadata_by_id','drive_bytes_by_id'):
        port.flags[field]=port.state.pop(field)
    observer=ScriptObserver(port);plan=c.capture(observer)
    archive=dict(schema='receipt-review-capacity-backup-v1',source=c.source_guard(plan['before']),catalog_rows=plan['catalog_rows'],request_rows=plan['request_rows'],
        record=dict(captured_at='2026-01-01T00:00:00Z',source_digest=c.digest(c.source_guard(plan['before'])),catalog_digest=c.digest(plan['catalog_rows']),
            requests_digest=c.digest(plan['request_rows']),new_uuids=0,financial_write_count=0))
    packed,ref=encoded(archive);ref['owner_email']=native.value['manifest']['owner_email']
    port.flags['drive_metadata_by_id'][ref['file_id']]=metadata(ref);port.flags['drive_bytes_by_id'][ref['file_id']]=list(packed)
    config=c.configuration(plan,ref,'Synthetic normal-ON complete lifecycle',transport.binding.file_id,
        owner_quiescence_confirmed=True,receiver_lifecycle='pause_and_resume')
    replay=port.call(dict(action='capacity_archive_plan',archive=archive,spreadsheet_id=config['spreadsheet_id']))
    assert replay['cases_digest']==config['cases_digest'],[(i,a,b)for i,(a,b)in enumerate(zip(plan['cases'][0]['logical'],replay['cases'][0]['logical']))if i not in {4,5,6}and a!=b]
    from app.receipt_hosted_review import OwnerReviewPort,RPC_TIMEOUT
    rpc_calls=[]
    def post(url,**kwargs):
        rpc_calls.append((url,deepcopy(kwargs)))
        assert url=='https://script.googleapis.com/v1/scripts/synthetic-existing-deployment:run'
        assert kwargs['json']==dict(function='receiptReviewCapacityFinancialStatus',parameters=[])
        assert kwargs['timeout']==RPC_TIMEOUT and kwargs['allow_redirects']is False
        result=port.call(dict(action='capacity_financial_status'))
        return SimpleNamespace(status_code=200,json=lambda:dict(done=True,response={
            '@type':'type.googleapis.com/google.apps.script.v1.ExecutionResponse','result':result}))
    remote=OwnerReviewPort(SimpleNamespace(post=post),'synthetic-existing-script','synthetic-existing-deployment')
    port.capacity_financial_status=remote.capacity_financial_status
    port.registration_status=lambda rid:observer.registration_status(rid)
    port.pending=lambda:port.call(dict(action='hosted',command=dict(action='pending')))
    # This test uses the real Script status fields; the hosted-binding envelope
    # itself is covered by the existing source-operation factory tests.
    port.status=lambda:port.call(dict(action='hosted',command=dict(action='status')))
    binding=dict(port.status()['binding'],deployment_id='synthetic-existing-deployment')
    registry=dict(frozen_synthetic_registry=True)
    from app import google_clients,receipt_pdf_review,receipt_parent_recovery
    monkeypatch.setattr(google_clients,'read_only_sheets_service',lambda:object())
    monkeypatch.setattr(receipt_pdf_review,'open_reviews',lambda *_:SimpleNamespace(store=SimpleNamespace(load=lambda:deepcopy(registry))))
    monkeypatch.setattr(receipt_parent_recovery,'financial_observation',lambda *_:dict(financial_sha256=pause.digest(db.rows),financial_metadata_sha256='a'*64))
    financial=deepcopy((db.rows,parent.payload));before_root=deepcopy(native.value)
    guard=Mock()
    def observe():
        from app.receipt_review_column_cutover import read_grid
        from app.receipt_review_capacity_migration import normalize
        grid=read_grid(observer);image=normalize(grid[1],after=port.capacity==100)
        peers=port.capacity_financial_status()
        return dict(financial_sha256=pause.digest(db.rows),financial_metadata_sha256='a'*64,registry_sha256=pause.digest(registry),
            ui_sha256=pause.digest(dict(book=observer.book_metadata(),grid=grid,catalog=observer.catalog())),binding_sha256=pause.digest(binding),
            peer_sha256=peers['peer_properties_sha256'],capacity_ui_sha256=restore.source_digest(c.source_guard(image)),
            capacity_preimage_sha256=pause.digest(c.source_guard(image)))
    peers=port.capacity_financial_status()
    record=dict(schema=pause.SCHEMA,native_file_id=transport.binding.file_id,before_native_sha256=sha256(native.payload).hexdigest(),
        financial_write_enabled=False,registration_probe=entry['request_id'],intake_config_sha256=sha256(b'').hexdigest(),observations=observe(),
        approval_reference='Synthetic prior-ON only',capacity_configuration=config,resume_peer_sha256=peers['target_peer_properties_sha256'],paused_record_digest=None)
    args=dict(intake_raw=None,guard=guard,observe=observe,port=port,apply=True)
    def setting_run(record):
        return setting.run_context(settings,native,record,env={},authority=SimpleNamespace(check=guard),port=port,
            binding=binding,observer=observer,apply=True)
    assert setting_run(record)['financial_write_count']==0
    calls=[]
    def invoke(action,key,file_id,payload):
        calls.append(action)
        result=port.call(dict(action='column_cutover',command=dict(action=action,record_digest=key,file_id=file_id,payload_sha256=payload)))
        if recover=='unknown_after_pause'and action=='capacity_pause':raise StateError('Synthetic lost pause response')
        return result
    port.cutover_columns=invoke
    def status(on,stopped):
        value=observer.registration_status(entry['request_id'])
        return value['registration_enabled']is on and value['backend_enabled']is on and value['stopped']is stopped
    unrelated=lambda:dict(financial=pause.digest(db.rows),parent=sha256(parent.payload).hexdigest())
    cutover_args=dict(load_backup=lambda _:deepcopy(archive),capture=lambda:c.capture(observer),
        observe=unrelated,guard=guard,port=port,
        verify=lambda value,on,stop:c.independent_readback(observer,value,on,stop),status=status,apply=True)
    if recover:
        from app import receipt_review_capacity_recovery as recovery
        if recover in {'known_before_effect','unknown_continuation_no_effect'}:port.flags['drive_fail_bytes_id']=ref['file_id']
        if recover=='unknown_after_initial':port.flags['capacity_fail_before_decoration']=True
        with pytest.raises(StateError):c.cutover(native,config,**cutover_args)
        port.flags.pop('drive_fail_bytes_id',None)
        port.flags.pop('capacity_fail_before_decoration',None)
        failed=deepcopy(native.value[c.HISTORY][pause.digest(config)])
        assert failed['phase']=='started'and (db.rows,parent.payload)==financial
        with pytest.raises(StateError):c.cutover(native,config,**cutover_args)  # No ordinary retry.
        if recover=='unknown_after_initial':
            from app import receipt_capacity_completion as completion
            port.capacity=100
            image,cases,history=restore.current(observer,after=True)
            partial=completion.partial_readback(plan,image,cases,history)
            approval=dict(schema=completion.SCHEMA,record_digest=pause.digest(config),operation_digest=pause.digest(failed),
                before_native_sha256=sha256(native.payload).hexdigest(),before_source_digest=partial['partial_source_digest'],
                failed_run_id='123456789',approval_reference='Synthetic full partial-image reconciliation, no structural replay')
            assert completion.complete(native,config,approval,load_backup=cutover_args['load_backup'],
                capture=lambda:restore.current(observer,after=True),observe=lambda:dict(unrelated(),registry_sha256=pause.digest(registry)),
                guard=guard,port=port,verify=cutover_args['verify'],status=status,apply=False)['written']==0
            assert calls==['capacity_pause','capacity_apply']
            assert completion.complete(native,config,approval,load_backup=cutover_args['load_backup'],
                capture=lambda:restore.current(observer,after=True),observe=lambda:dict(unrelated(),registry_sha256=pause.digest(registry)),
                guard=guard,port=port,verify=cutover_args['verify'],status=status,apply=True)['written']==0
            saved=native.value[c.HISTORY][pause.digest(config)]['completion']
            assert saved['before_operation']==failed and saved['phase']=='complete'
        else:
            approval=dict(schema=recovery.SCHEMA,record_digest=pause.digest(config),operation_digest=pause.digest(failed),
            before_native_sha256=sha256(native.payload).hexdigest(),before_root_digest=pause.digest(native.value),
            failed_run_id='123456789',approval_reference='Synthetic explicit retained no-effect continuation',
            registry_sha256=pause.digest(registry),peer_sha256=record['observations']['peer_sha256'],
                unrelated_sha256=failed['unrelated_before_sha256'])
            cutover_args.update(recovery=approval,observe=lambda:dict(unrelated(),registry_sha256=pause.digest(registry)))
        if recover=='unknown_after_pause':
            assert status(False,False)
            unchanged=deepcopy(native.value)
            with pytest.raises(StateError):c.cutover(native,config,**cutover_args)
            assert native.value==unchanged and calls==['capacity_pause']and (db.rows,parent.payload)==financial
            assert db.calls==ai.analyze_receipt.call_count==0
            return
        assert status(True,False)
    if recover=='unknown_continuation_no_effect':
        from app import receipt_capacity_no_effect as no_effect
        port.flags['batch_rejection']=dict(http=503,body='{"error":{"status":"UNAVAILABLE"}}')
        with pytest.raises(StateError,match='review_write_unknown'):
            c.cutover(native,config,**cutover_args)
        port.flags.pop('batch_rejection')
        assert status(False,True)
        operation=deepcopy(native.value[c.HISTORY][pause.digest(config)])
        untouched=deepcopy(port.state)
        assert port.cutover_columns('capacity_no_effect_verify',pause.digest(config),config['native_file_id'],sha256(native.payload).hexdigest())==dict(
            record_digest=pause.digest(config),no_effect_verified=True,cases=len(plan['cases']),financial_write_count=0)
        assert port.state==untouched and port.last_reply['writes']==0
        closing=dict(schema=no_effect.SCHEMA,record_digest=pause.digest(config),operation_digest=pause.digest(operation),
            before_native_sha256=sha256(native.payload).hexdigest(),failed_run_id='123456790',
            approval_reference='Synthetic independently verified failed continuation closure')
        def verify_preimage():
            current=c.capture(observer);c.check_plan(current,archive,config)
            return no_effect.proof(config,len(current['cases']))
        assert no_effect.reconcile(native,config,closing,guard=guard,observe=cutover_args['observe'],
            verify_preimage=verify_preimage,status=status,port=port,apply=True)['written']==0
        assert status(True,False)and native.value[c.HISTORY][pause.digest(config)]==operation
        assert calls==['capacity_pause','capacity_verify_no_effect','capacity_verify_no_effect',
            'capacity_recovery_pause','capacity_apply','capacity_no_effect_verify','capacity_no_effect_finish','capacity_no_effect_resume']
        resume=deepcopy(record);resume.update(before_native_sha256=sha256(native.payload).hexdigest(),financial_write_enabled=True,
            paused_record_digest=pause.digest(record),observations=observe())
        assert setting_run(resume)['financial_write_count']==0
        expected=deepcopy(before_root)
        for key in (c.HISTORY,pause.KEY,no_effect.HISTORY):expected[key]=native.value[key]
        assert native.value==expected and (db.rows,parent.payload)==financial
        assert db.calls==ai.analyze_receipt.call_count==0
        from app.receipt_hosted import ReceiptOwner
        ReceiptOwner(native,financial_apply=True).read()
        return
    if recover!='unknown_after_initial':assert c.cutover(native,config,**cutover_args)['written']==0
    if recover and recover!='unknown_after_initial':
        saved=native.value[c.HISTORY][pause.digest(config)]['recovery']
        assert saved['before_operation']==failed and saved['phase']=='complete'and saved['approval']==approval
    port.capacity=100
    resume=deepcopy(record);resume.update(before_native_sha256=sha256(native.payload).hexdigest(),financial_write_enabled=True,
        paused_record_digest=pause.digest(record),observations=observe())
    assert setting_run(resume)['financial_write_count']==0
    expected=deepcopy(before_root);expected[c.HISTORY]=native.value[c.HISTORY];expected[pause.KEY]=native.value[pause.KEY]
    assert native.value==expected and (db.rows,parent.payload)==financial and db.calls==ai.analyze_receipt.call_count==0
    expected=['capacity_pause','capacity_apply','capacity_finish','capacity_resume']
    if recover=='unknown_after_initial':expected=['capacity_pause','capacity_apply','capacity_complete_derived','capacity_finish','capacity_resume']
    elif recover:expected=['capacity_pause','capacity_verify_no_effect','capacity_verify_no_effect','capacity_recovery_pause',*expected[1:]]
    assert calls==expected
    assert rpc_calls  # Exercise the actual public RPC allowlist in every phase.
    if recover is False:
        # A later display-only window starts from this actual completed100,
        # normal-scope ON state, never from a review-only/off test fixture.
        prior=deepcopy(native.value);prior_history=deepcopy(prior[c.HISTORY])
        current=deepcopy(record);current.update(before_native_sha256=sha256(native.payload).hexdigest(),observations=observe(),
            completed_capacity_digest=pause.digest(config),approval_reference='Synthetic completed100 subsequent display maintenance')
        assert setting_run(current)['financial_write_count']==0
        restored=deepcopy(current);restored.update(before_native_sha256=sha256(native.payload).hexdigest(),
            financial_write_enabled=True,paused_record_digest=pause.digest(current),observations=observe())
        assert setting_run(restored)['financial_write_count']==0
        expected=deepcopy(prior);expected[pause.KEY]=deepcopy(native.value[pause.KEY])
        assert native.value==expected and native.value[c.HISTORY]==prior_history
        assert (db.rows,parent.payload)==financial and db.calls==ai.analyze_receipt.call_count==0
