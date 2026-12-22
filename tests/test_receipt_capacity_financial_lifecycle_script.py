"""Actual old-column Root pause, Script migration and exact prior-ON restore."""
from copy import deepcopy
from hashlib import sha256
from unittest.mock import Mock
from types import SimpleNamespace
from app import receipt_capacity_financial_pause as pause,receipt_financial_setting as setting
from app import receipt_review_capacity_cutover as c,receipt_review_capacity_restore as restore
from test_receipt_normal_scope import rig
from test_receipt_column_cutover import ScriptObserver
from test_receipt_capacity_backup import encoded,metadata


def test_existing_on_survives_actual_same_tab_capacity_maintenance_without_financial_effects(monkeypatch):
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
        return port.call(dict(action='column_cutover',command=dict(action=action,record_digest=key,file_id=file_id,payload_sha256=payload)))
    port.cutover_columns=invoke
    def status(on,stopped):
        value=observer.registration_status(entry['request_id'])
        return value['registration_enabled']is on and value['backend_enabled']is on and value['stopped']is stopped
    assert c.cutover(native,config,load_backup=lambda _:deepcopy(archive),capture=lambda:c.capture(observer),
        observe=lambda:dict(financial=pause.digest(db.rows),parent=sha256(parent.payload).hexdigest()),guard=guard,port=port,
        verify=lambda value,on,stop:c.independent_readback(observer,value,on,stop),status=status,apply=True)['written']==0
    port.capacity=100
    resume=deepcopy(record);resume.update(before_native_sha256=sha256(native.payload).hexdigest(),financial_write_enabled=True,
        paused_record_digest=pause.digest(record),observations=observe())
    assert setting_run(resume)['financial_write_count']==0
    expected=deepcopy(before_root);expected[c.HISTORY]=native.value[c.HISTORY];expected[pause.KEY]=native.value[pause.KEY]
    assert native.value==expected and (db.rows,parent.payload)==financial and db.calls==ai.analyze_receipt.call_count==0
    assert calls==['capacity_pause','capacity_apply','capacity_finish','capacity_resume']
    assert rpc_calls  # Exercise the actual public RPC allowlist in every phase.
