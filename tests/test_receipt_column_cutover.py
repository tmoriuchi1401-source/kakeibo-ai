"""Existing native intent/CAS/store with a UI-only cutover, no live services."""
from copy import deepcopy
from hashlib import sha256
import json
from types import SimpleNamespace

import pytest

from app import receipt_review_column_cutover as c,receipt_review_column_migration as migration
from app.receipt_hosted import ReceiptOwner
from app.drive_run_state import StateError
from app.receipt_reimport_production import encoded
from test_receipt_column_migration import fixture,apply_cells
from test_receipt_hosted_connection import script
from test_receipt_purpose_owner import manual_rig,review_only_plan


def plan():
    before,entries,catalog,requests=fixture()
    return migration.prepare(before,entries,catalog,requests)


def test_bounded_archive_rebuilds_every_target_attribute_through_the_actual_script():
    original=plan();archive=c.bundle(original)
    assert c.rebuild_target(archive)==original['target']
    reply=script([dict(action='column_cutover_target',archive=archive)])
    assert reply['errors']==[] and reply['outputs'][0]==original['target']
    restored=deepcopy(original['before']['cells']);apply_cells(restored,json.loads(archive['source_json'])['cells'])
    assert [[migration.entered(cell) for cell in row] for row in restored]==[[migration.entered(cell) for cell in row] for row in original['before']['cells']]
    assert len(encoded(archive))<600000 and archive['record']['new_uuids']==0
    packed=c.pack_archive(archive)
    assert c.unpack_archive(packed)==archive
    assert script([dict(action='column_archive_unpack',packed=packed)])['outputs']==[archive]


@pytest.mark.parametrize('change',['size','digest','footer','base64','trailing_member'])
def test_corrupt_or_unbounded_archive_never_reaches_a_ui_mutation(change):
    import base64,gzip
    packed=c.pack_archive(c.bundle(plan()))
    if change=='size':packed['bytes']=600001
    if change=='digest':packed['sha256']='f'*64
    if change=='footer':
        raw=bytearray(base64.b64decode(packed['data_b64']));raw[-4]^=1;packed['data_b64']=base64.b64encode(raw).decode()
    if change=='base64':packed['data_b64']='%invalid%'
    if change=='trailing_member':packed['data_b64']=base64.b64encode(base64.b64decode(packed['data_b64'])+gzip.compress(b'{}')).decode()
    with pytest.raises(StateError):c.unpack_archive(packed)
    reply=script([dict(action='column_archive_unpack',packed=packed)])
    assert reply['errors'] and reply['writes']==0


def rig(monkeypatch):
    runtime,transport,ai,_,db,_,parent,entry,_,_=manual_rig(monkeypatch)
    from app.receipt_hosted_writer import ReviewOnlyReceiptAuthority
    owner_plan=review_only_plan(runtime,entry);parent.complete('receipts',dict(written=0),0)
    env=dict(runtime.writer.authority.env,GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(dict(review_only_plan=owner_plan)),
        RECEIPT_REVIEW_ONLY_PARENT_SHA256=sha256(parent.payload).hexdigest());env.pop('RECEIPT_PARENT_ATTEMPT')
    authority=ReviewOnlyReceiptAuthority(env,parent);authority.check()
    native=runtime.owner.store;transport.binding=SimpleNamespace(file_id='synthetic-native-state')
    original=plan();archive=c.bundle(original)
    config=c.approval_configuration(archive,'Synthetic separately approved UI-only maintenance',transport.binding.file_id,owner_quiescence_confirmed=True)
    calls=[];stop=[False];fault={};other=dict(finance='a'*64,parent='b'*64,originals='c'*64)
    def invoke(action,key,file_id,payload_sha256):
        calls.append(action)
        assert file_id==config['native_file_id'] and sha256(native.transport.read()).hexdigest()==payload_sha256
        value=json.loads(native.transport.read());record=value[c.HISTORY][key]
        assert record['phase']==dict(pause='started',apply='started',finish='verified',resume='restart_started')[action]
        assert c.unpack_archive(record['archive_packed'])==archive and value['receipt_hosted_v1']==initial_native['receipt_hosted_v1']
        if fault.get('before')==action:raise TimeoutError('Synthetic before delivery')
        stop[0]=action=='apply'
        if fault.get('finance'):other['finance']='d'*64
        if fault.get('after')==action:raise TimeoutError('Synthetic lost response')
        result=dict(cases=1) if action=='apply' else dict(verified=True) if action=='finish' else dict(receiver_paused=True) if action=='pause' else dict(receiver_resumed=True)
        return dict(record_digest=key,financial_write_count=0,**result)
    def verify(archive,stopped):
        assert stop[0] is stopped
        if fault.get('readback'):raise StateError('Synthetic readback mismatch')
        return dict(verified=True,cases=1,new_uuids=0,financial_write_count=0)
    initial_native=deepcopy(native.value)
    args=dict(capture=lambda:deepcopy(original),observe=lambda:deepcopy(other),guard=authority.check,
        port=SimpleNamespace(cutover_columns=invoke),verify=verify,apply=True)
    return native,config,args,calls,stop,fault,runtime,db,parent,ai,initial_native


def test_cutover_archives_once_preserves_native_requests_and_releases_only_after_both_readbacks(monkeypatch):
    native,config,args,calls,stop,_,runtime,db,parent,ai,before=rig(monkeypatch)
    old=deepcopy((db.rows,parent.value));key=c.digest(config)
    assert c.cutover(native,config,**args)['written']==0
    assert calls==['apply','finish'] and not stop[0] and native.value[c.HISTORY][key]['phase']=='complete'
    assert {k:v for k,v in native.value.items() if k!=c.HISTORY}==before
    assert ReceiptOwner(native).read()==before['receipt_hosted_v1']
    with pytest.raises(StateError):c.cutover(native,config,**args)
    assert calls==['apply','finish'] and (db.rows,parent.value)==old and db.calls==ai.analyze_receipt.call_count==0
    assert all(s['phase']=='ready' for s in parent.value['sources'].values())


@pytest.mark.parametrize('where,when',[('apply','before'),('apply','after'),('finish','before'),('finish','after')])
def test_unknown_cutover_cannot_repeat_reset_native_history_or_block_the_financial_parent(monkeypatch,where,when):
    native,config,args,calls,_,fault,_,db,parent,ai,before=rig(monkeypatch)
    fault[when]=where;old=deepcopy((db.rows,parent.value))
    with pytest.raises(TimeoutError):c.cutover(native,config,**args)
    assert native.value[c.HISTORY][c.digest(config)]['phase']==('started' if where=='apply' else 'verified')
    count=len(calls)
    with pytest.raises(StateError,match='unknown_no_retry'):ReceiptOwner(native)
    with pytest.raises(StateError):c.cutover(native,config,**args)
    assert len(calls)==count and {k:v for k,v in native.value.items() if k!=c.HISTORY}==before
    assert (db.rows,parent.value)==old and db.calls==ai.analyze_receipt.call_count==0


@pytest.mark.parametrize('fault_kind',['finance','readback','draft','binding','maintenance'])
def test_unexpected_differences_and_wrong_target_or_maintenance_stop_without_clearing_fences(monkeypatch,fault_kind):
    native,config,args,calls,_,fault,_,db,parent,ai,_=rig(monkeypatch)
    if fault_kind in {'finance','readback'}:fault[fault_kind]=True
    if fault_kind=='draft':
        original=args['capture'];count=[0]
        def capture():
            value=original();count[0]+=1
            if count[0]>1:value['cases'][0]['logical'][7]='Concurrent draft'
            return value
        args['capture']=capture
    if fault_kind=='binding':config['native_file_id']='different-native-state'
    if fault_kind=='maintenance':config['owner_quiescence_confirmed']=False
    before=deepcopy((db.rows,parent.value))
    with pytest.raises(StateError):c.cutover(native,config,**args)
    assert calls==(['apply'] if fault_kind in {'finance','readback'} else [])
    if fault_kind in {'finance','readback'}:assert native.value[c.HISTORY][c.digest(config)]['phase']=='started'
    assert (db.rows,parent.value)==before and db.calls==ai.analyze_receipt.call_count==0


def test_empty_effective_formula_in_an_unbound_row_is_never_silently_erased():
    before,entries,catalog,requests=fixture()
    before['cells'][40][7]=dict(userEnteredValue=dict(formulaValue='=IF(TRUE,"","")'),effectiveValue=dict(stringValue=''))
    with pytest.raises(ValueError,match='unbound_cells'):migration.prepare(before,entries,catalog,requests)


def script_fixture(monkeypatch):
    from app.receipt_reimport_production import digest as manifest_digest
    from test_receipt_column_layout import ColumnScriptReview
    runtime,transport,ai,old,db,args,parent,entry,_,_=manual_rig(monkeypatch)
    native=runtime.owner.store
    whole=deepcopy(native.value);whole['manifest'].update(owner_email='owner@synthetic.invalid',folder_id='synthetic-folder-b')
    native.expected_digest=manifest_digest(whole['manifest']);native.save(whole)
    owner_plan=review_only_plan(runtime,entry);runtime.stage_native(entry)
    from app.receipt_hosted_writer import ReviewOnlyReceiptAuthority
    parent.complete('receipts',dict(written=0),0)
    env=dict(runtime.writer.authority.env,GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(dict(review_only_plan=owner_plan)),
        RECEIPT_REVIEW_ONLY_PARENT_SHA256=sha256(parent.payload).hexdigest());env.pop('RECEIPT_PARENT_ATTEMPT')
    runtime.writer.authority=ReviewOnlyReceiptAuthority(env,parent)
    transport.binding=SimpleNamespace(file_id='synthetic-native-state')
    port=ColumnScriptReview(40);port.state=deepcopy(old.state);port.bootstrap_transport=transport
    config=json.loads(port.state['properties']['RECEIPT_REVIEW_CONFIG_JSON']);config['enabled']=False
    port.state['properties'].update(RECEIPT_REVIEW_CONFIG_JSON=json.dumps(config),RECEIPT_REVIEW_REGISTER_ENABLED='false')
    backup=port.call(dict(action='column_cutover_backup'));source=backup['source'];grid=source['properties']['gridProperties']
    cells=[[{} for _ in range(grid['columnCount'])] for _ in range(grid['rowCount'])]
    apply_cells(cells,source['cells'])
    for r,row in enumerate(backup['values']):
        for col,value in enumerate(row):
            if value!='':cells[r][col]['effectiveValue']=migration.literal(value)
    before=dict(spreadsheet_id=source['spreadsheet_id'],properties=source['properties'],cells=cells,
        row_metadata=source['row_metadata'],column_metadata=source['column_metadata'],sheet_metadata=source['sheet_metadata'],raw_chunks=[backup])
    original=migration.prepare(before,[entry],port.state['cases'],port.state['requests'])
    archive=c.bundle(original)
    assert json.loads(archive['source_json'])==source
    approval=c.approval_configuration(archive,'Synthetic explicit OFF UI cutover with no owner edits',transport.binding.file_id,owner_quiescence_confirmed=True)
    def invoke(action,key,file_id,payload_sha256):
        return port.call(dict(action='column_cutover',command=dict(action=action,record_digest=key,file_id=file_id,payload_sha256=payload_sha256)))
    port.cutover_columns=invoke
    return runtime,native,approval,original,archive,port,db,parent,ai


class ScriptObserver:
    def __init__(self,port):self.port=port
    def _get(self,suffix,params):
        assert suffix==''
        return self.port.call(dict(action='column_cutover_raw',range=params['ranges'],fields=params.get('fields')))
    def book_metadata(self):return self._get('',dict(ranges="'確認'!A1:A1"))
    def catalog(self):return dict(valueRanges=[dict(values=deepcopy(self.port.state['cases'])),dict(values=deepcopy(self.port.state['requests']))])
    def registration_status(self,rid):return self.port.call(dict(action='registration_status',request_id=rid,verify_source=False))


def test_actual_owner_scriptlock_archive_read_tab_transpose_and_metadata_result_binding(monkeypatch):
    from app import receipt_review_layout as layout
    layout=layout.bound(layout.PRIOR_ITEMS)
    runtime,native,config,original,archive,port,db,parent,ai=script_fixture(monkeypatch)
    old=deepcopy((db.rows,parent.value,native.value['receipt_hosted_v1']));calls=[]
    observer=ScriptObserver(port)
    def verify(archive,stopped):
        assert bool(port.state['properties'].get('RECEIPT_REVIEW_STOPPED')) is stopped
        values=[row[1] for row in port.state['column_grid'][:len(layout.fields())]]
        assert layout.from_column(values,original['cases'][0]['entry'])==original['cases'][0]['logical']
        assert port.state['requests']==original['request_rows'] and port.state['cases']==original['catalog_rows']
        result=c.independent_readback(observer,archive,stopped)
        calls.append(stopped);return result
    assert c.cutover(native,config,capture=lambda:deepcopy(original),observe=lambda:'unchanged',guard=runtime.writer.authority.check,
        port=port,verify=verify,apply=True)['written']==0
    assert calls==[True,False] and native.value[c.HISTORY][c.digest(config)]['phase']=='complete'
    assert (db.rows,parent.value,native.value['receipt_hosted_v1'])==old
    assert port.state['properties']['RECEIPT_REVIEW_REGISTER_ENABLED']=='false'
    assert json.loads(port.state['properties']['RECEIPT_REVIEW_CONFIG_JSON'])['enabled'] is False
    assert db.calls==ai.analyze_receipt.call_count==0


@pytest.mark.parametrize('fault',['none','new_draft','restore_before','restore_after','finish_after'])
def test_actual_script_restoration_preserves_old_cells_and_never_repairs_unknown_or_overwrites_new_input(monkeypatch,fault):
    runtime,native,config,original,archive,port,db,parent,ai=script_fixture(monkeypatch)
    observer=ScriptObserver(port);guard=runtime.writer.authority.check
    c.cutover(native,config,capture=lambda:deepcopy(original),observe=lambda:'unchanged',guard=guard,port=port,
        verify=lambda a,stop:c.independent_readback(observer,a,stop),apply=True)
    before=deepcopy((db.rows,parent.value,native.value['receipt_hosted_v1']));key=c.digest(config)
    approval=dict(record_digest=key,approval_reference='Synthetic separately approved restoration; no owner edits')
    if fault=='new_draft':port.state['column_grid'][9][1]='New owner draft; retain it'
    invoke=port.cutover_columns;calls=[]
    def rpc(action,*args):
        calls.append(action)
        if fault=='restore_before' and action=='restore':raise TimeoutError()
        result=invoke(action,*args)
        if fault=='restore_after' and action=='restore' or fault=='finish_after' and action=='restore_finish':raise TimeoutError()
        return result
    port.cutover_columns=rpc
    def status(on,stop):
        value=observer.registration_status(original['cases'][0]['entry']['request_id'])
        return value['registration_enabled'] is on and value['backend_enabled'] is on and value['stopped'] is stop
    args=dict(observe=lambda:'unchanged',guard=guard,port=port,
        verify_column=lambda a,on:c.independent_readback(observer,a,False,enabled=on),
        verify_legacy=lambda a:c.legacy_readback(observer,a),status=status)
    if fault=='none':
        assert c.restoration(native,config,approval,**args)['written']==0
        assert calls==['restore','restore_finish'] and c.legacy_readback(observer,archive)['verified']
        assert native.value[c.HISTORY][key]['restoration']['complete'] is True
        assert native.value[c.HISTORY][key]['phase']=='complete'
        assert 'RECEIPT_REVIEW_LAYOUT_JSON' not in port.state['properties'] and status(False,False)
    else:
        with pytest.raises(StateError if fault=='new_draft' else TimeoutError):c.restoration(native,config,approval,**args)
        if fault=='new_draft':
            assert calls==[] and 'restoration' not in native.value[c.HISTORY][key]
            assert port.state['column_grid'][9][1]=='New owner draft; retain it'
        else:
            count=len(calls)
            with pytest.raises(StateError):c.restoration(native,config,approval,**args)
            with pytest.raises(StateError,match='unknown_no_retry'):ReceiptOwner(native)
            assert len(calls)==count
    assert (db.rows,parent.value,native.value['receipt_hosted_v1'])==before and db.calls==ai.analyze_receipt.call_count==0
    assert all(s['phase']=='ready' for s in parent.value['sources'].values())


@pytest.mark.parametrize('mode,unexpected',[
    ('apply','none'),('apply','historical_source_change'),('apply','auxiliary_change'),
    ('apply','owner_denied'),('preview','none'),('preview','owner_denied')])
def test_actual_parent_scan_sanitized_child_factory_script_and_readback_accept_unrelated_completed_card_progress(monkeypatch,tmp_path,mode,unexpected):
    from app import production_flow as flow,production_source as source,receipt_hosted as hosted
    from app import receipt_confirmation_production as context,receipt_hosted_review as review,receipt_purpose_owner as purposes
    from app import google_clients as clients,receipt_parent_recovery as recovery
    from app.receipt_hosted_writer import ReviewOnlyReceiptAuthority
    runtime,native,config,_,_,port,db,parent,ai=script_fixture(monkeypatch)
    receiver=json.loads(port.state['properties']['RECEIPT_REVIEW_CONFIG_JSON']);receiver['enabled']=True
    port.state['properties'].update(RECEIPT_REVIEW_CONFIG_JSON=json.dumps(receiver),RECEIPT_REVIEW_REGISTER_ENABLED='true')
    from test_receipt_column_layout import ordinary
    from app import receipt_review_cases as general
    historical=ordinary(1,source_id='synthetic-historical-ui-original');port.intake(historical,general.make_row(historical))
    config=c.approval_configuration(c.bundle(c.capture(ScriptObserver(port),expected_enabled=True)),
        'Synthetic approved same-tab UI cutover',native.transport.binding.file_id,
        owner_quiescence_confirmed=True,receiver_lifecycle='pause_and_resume')
    # The fixed approval predates this normal card update. Only fresh unrelated
    # evidence inside the existing lock is used; no global record re-approval.
    parent.begin('aupay_card','c'*32);parent.complete('aupay_card',dict(written=5),0)
    db.rows['取込データ'].extend([['synthetic-card-'+str(n)]+['']*11 for n in range(5)])
    initial=deepcopy((db.rows,parent.value,native.value['receipt_hosted_v1']))
    settings=SimpleNamespace(spreadsheet_id=native.spreadsheet_id,receipt_drive_folder_id='distinct-ordinary-inbox',validate=lambda **_:None)
    env=dict(runtime.writer.authority.env,GITHUB_EVENT_NAME='workflow_dispatch',GITHUB_RUN_ATTEMPT='1',
        GITHUB_ACTOR='tmoriuchi1401-source',GITHUB_TRIGGERING_ACTOR='tmoriuchi1401-source',MANUAL_SCOPE='drive_receipts',MANUAL_MODE=mode,
        RECEIPT_CONFIRMATION_BINDING='synthetic-native-binding',RECEIPT_HOSTED_REVIEW_BINDING='synthetic-owner-binding',
        GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(dict(review_only_plan=native.value['receipt_hosted_v1']['review_only_plan'],review_column_cutover=config)),
        GEMINI_API_KEY='SYNTHETIC_NEVER_AI',GOOGLE_GMAIL_TOKEN_JSON='SYNTHETIC_NEVER_MAIL',BANK_AUDIT_KEY_JSON='SYNTHETIC_NEVER_BANK',
        AUPAY_CARD_RECURRING_AUTHORITY_JSON='SYNTHETIC_NEVER_CARD',GITHUB_STEP_SUMMARY='SYNTHETIC_PRIVATE')
    env.pop('RECEIPT_REVIEW_ONLY_PARENT_SHA256')
    opened=[]
    def opened_context(current,apply):
        opened.append(apply);return settings,native,db,lambda *_:pytest.fail('original download')
    monkeypatch.setattr(context,'open_context',opened_context)
    monkeypatch.setattr(hosted,'production_authority',lambda _,current:ReviewOnlyReceiptAuthority(current,parent))
    monkeypatch.setattr(review,'_open_port',lambda *_:(port,dict(spreadsheet_id=config['spreadsheet_id'])))
    class Observer(ScriptObserver):
        def catalog(self):
            result=super().catalog()
            result['valueRanges'].append(dict(values=[['Synthetic immutable policy history'],
                ['unexpected' if unexpected=='auxiliary_change' and port.state.get('column_grid') else 'prior']]))
            return result
    monkeypatch.setattr(review,'open_registration_observer',lambda *_:Observer(port))
    monkeypatch.setattr(recovery,'financial_observation',lambda *_:dict(financial_sha256=c.digest(db.rows),financial_metadata_sha256='f'*64))
    source_reads=[];sa_reads=[]
    class OwnerSession:
        def get(self,url,*,params,timeout,allow_redirects):
            prefix='https://www.googleapis.com/drive/v3/files/'
            assert url.startswith(prefix) and timeout==30 and allow_redirects is False
            assert params==dict(fields='id,version,sha256Checksum,mimeType,parents,owners(emailAddress),trashed')
            sid=url[len(prefix):]
            s=next(e['source'] for e in [historical,*native.value['receipt_hosted_v1']['review_only_plan']['entries']] if e['source']['source_id']==sid)
            source_reads.append(sid);old=s==historical['source']
            version='12' if old else s['version']  # Historical version drift is retained, never rebound.
            if old and unexpected=='historical_source_change' and port.state.get('column_grid'):version='13'
            return SimpleNamespace(status_code=403 if unexpected=='owner_denied' else 200,json=lambda:dict(id=sid,version=version,sha256Checksum=s['sha256'],mimeType=s['mime_type'],trashed=False,
                parents=[native.value['manifest']['folder_id']],owners=[dict(emailAddress=native.value['manifest']['owner_email'])]))
    # Production incident: the accounting SA gets 404 for a historical UI
    # original that the existing owner can read. It is not the review reader.
    class AccountingReader:
        def files(self):return self
        def get(self,**kw):
            from googleapiclient.errors import HttpError
            from httplib2 import Response
            sa_reads.append(kw['fileId'])
            raise HttpError(Response(dict(status='404')),b'{"error":{"message":"synthetic inaccessible original"}}')
    port.session=OwnerSession()
    monkeypatch.setattr(clients,'read_only_drive_service',lambda:AccountingReader())
    monkeypatch.setattr(clients,'read_only_sheets_service',lambda:object())
    monkeypatch.setattr(source,'read_only_sheets_service',lambda:object())
    monkeypatch.setattr(source,'SheetsDB',lambda *_a,**_kw:SimpleNamespace(sid=native.spreadsheet_id,svc=object()))
    monkeypatch.setattr(source,'make_receipt_pipeline',lambda *_:pytest.fail('AI or normal writer factory'))
    node_run=flow.subprocess.run;seen=[]
    def child(command,**kw):
        if command[0]=='node':return node_run(command,**kw)
        assert command[2:]==['app.production_source','receipts',mode];current=kw['env'];seen.append(command)
        assert not set(current)&{'GEMINI_API_KEY','GOOGLE_GMAIL_TOKEN_JSON','BANK_AUDIT_KEY_JSON','AUPAY_CARD_RECURRING_AUTHORITY_JSON','GITHUB_STEP_SUMMARY'}
        assert current['GOOGLE_RECEIPT_OWNER_TOKEN_JSON']==env['GOOGLE_RECEIPT_OWNER_TOKEN_JSON']
        assert current['RECEIPT_REVIEW_ONLY_PARENT_SHA256']==sha256(parent.payload).hexdigest()
        with monkeypatch.context() as scope:
            for k,v in current.items():scope.setenv(k,str(v))
            try:result=source.receipts(settings,apply=mode=='apply')
            except Exception as error:
                cause=error.__context__
                raise AssertionError(getattr(error,'receipt_diagnostics',{}),str(cause) if isinstance(cause,StateError) else type(cause).__name__) from error
        return SimpleNamespace(returncode=0,stdout=json.dumps(result),stderr='')
    monkeypatch.setattr(flow.subprocess,'run',child)
    before_payload=native.payload;before_ui=deepcopy(port.state);before_calls=list(port.calls)
    execute=flow.assemble(env,tmp_path,apply=mode=='apply',bank_apply=False,ledger=parent)['receipts']
    if unexpected=='owner_denied':
        with pytest.raises(AssertionError):execute()
        assert c.HISTORY not in native.value and native.payload==before_payload and port.state==before_ui
        assert set(port.calls[len(before_calls):])<={'registration_status','column_cutover_raw'}
        assert sa_reads==[] and (db.rows,parent.value,native.value['receipt_hosted_v1'])==initial
        assert all(s['phase']=='ready' for s in parent.value['sources'].values()) and db.calls==ai.analyze_receipt.call_count==0
        return
    if unexpected!='none':
        with pytest.raises(AssertionError):execute()
        assert native.value[c.HISTORY][c.digest(config)]['phase']=='started'
        assert (db.rows,parent.value,native.value['receipt_hosted_v1'])==initial
        assert all(s['phase']=='ready' for s in parent.value['sources'].values()) and db.calls==ai.analyze_receipt.call_count==0
        assert port.state['properties'].get('RECEIPT_REVIEW_STOPPED')
        return
    result=execute()
    assert result['written']==0 and len(seen)==1 and opened==[False,mode=='apply'] and sa_reads==[]
    if mode=='preview':
        assert c.HISTORY not in native.value and native.payload==before_payload and port.state==before_ui
        assert (db.rows,parent.value,native.value['receipt_hosted_v1'])==initial
        assert all(s['phase']=='ready' for s in parent.value['sources'].values()) and db.calls==ai.analyze_receipt.call_count==0
        assert set(port.calls[len(before_calls):])=={'registration_status','column_cutover_raw'}
        return
    assert native.value[c.HISTORY][c.digest(config)]['phase']=='complete'
    assert (db.rows,parent.value,native.value['receipt_hosted_v1'])==initial
    assert all(s['phase']=='ready' for s in parent.value['sources'].values()) and db.calls==ai.analyze_receipt.call_count==0
    assert set(source_reads)=={historical['source']['source_id'],native.value['receipt_hosted_v1']['review_only_plan']['entries'][0]['source']['source_id']}
    status=ScriptObserver(port).registration_status(native.value['receipt_hosted_v1']['review_only_plan']['entries'][0]['request_id'])
    assert status['registration_enabled'] and status['backend_enabled'] and not status['stopped']
    # A separately approved rollback uses the SAME parent/child/owner path.
    # New drafts or UNKNOWN are tested above and cannot enter this branch.
    owner=json.loads(env['GOOGLE_RECEIPT_OWNER_TOKEN_JSON'])
    owner['review_column_restore']=dict(record_digest=c.digest(config),approval_reference='Synthetic owner-approved completed-UI restoration')
    env.update(GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(owner),GITHUB_RUN_ID='synthetic-new-restore-run')
    assert flow.assemble(env,tmp_path,apply=True,bank_apply=False,ledger=parent)['receipts']()['written']==0
    assert native.value[c.HISTORY][c.digest(config)]['restoration']['complete'] is True
    status=ScriptObserver(port).registration_status(native.value['receipt_hosted_v1']['review_only_plan']['entries'][0]['request_id'])
    assert status['registration_enabled'] and status['backend_enabled'] and not status['stopped']
    assert (db.rows,parent.value,native.value['receipt_hosted_v1'])==initial


@pytest.mark.parametrize('action,when',[('pause','before'),('pause','after'),('resume','before'),('resume','after')])
def test_managed_receiver_unknown_never_replays_or_releases_native_fence(monkeypatch,action,when):
    native,config,args,calls,_,fault,_,db,parent,ai,_=rig(monkeypatch)
    config['receiver_lifecycle']='pause_and_resume';fault[when]=action;before=deepcopy((db.rows,parent.value))
    def pause(key,payload):
        args['port'].cutover_columns('pause',key,config['native_file_id'],payload);return True
    def resume(archive,key,payload):
        args['port'].cutover_columns('resume',key,config['native_file_id'],payload);return dict(verified=True)
    args.update(pause=pause,resume=resume)
    with pytest.raises(TimeoutError):c.cutover(native,config,**args)
    assert native.value[c.HISTORY][c.digest(config)]['phase']==('started' if action=='pause' else 'restart_started')
    count=len(calls)
    with pytest.raises(StateError):c.cutover(native,config,**args)
    with pytest.raises(StateError,match='unknown_no_retry'):ReceiptOwner(native)
    assert len(calls)==count and (db.rows,parent.value)==before and db.calls==ai.analyze_receipt.call_count==0


def test_temporary_ui_configuration_does_not_intercept_normal_schedules_and_cannot_hide_unknown(monkeypatch):
    from app import receipt_validation_reconciliation as reconciliation
    native,config,_,_,_,_,_,_,_,_,_=rig(monkeypatch)
    env=dict(GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(dict(review_column_cutover=config)),GITHUB_EVENT_NAME='schedule',MANUAL_SCOPE='core',MANUAL_MODE='apply')
    assert c.configuration(env)==config and c.selected_configuration(env) is None
    assert reconciliation.prepare_scan(env) is None
    whole=deepcopy(native.value);whole[c.HISTORY]={c.digest(config):dict(phase='restart_started')};native.save(whole)
    with pytest.raises(StateError,match='unknown_no_retry'):ReceiptOwner(native)


@pytest.mark.parametrize('mode,apply',[('preview',True),('apply',False)])
def test_child_cli_mode_must_agree_before_context_or_authority_creation(monkeypatch,mode,apply):
    from app import receipt_confirmation_production as context,receipt_hosted as hosted
    _,config,_,_,_,_,_,_,_,_,_=rig(monkeypatch)
    env=dict(GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(dict(review_column_cutover=config)),
        GITHUB_EVENT_NAME='workflow_dispatch',GITHUB_RUN_ATTEMPT='1',GITHUB_ACTOR='owner',GITHUB_TRIGGERING_ACTOR='owner',
        GITHUB_REPOSITORY='owner/repo',MANUAL_SCOPE='drive_receipts',MANUAL_MODE=mode,RECEIPT_HOSTED_REVIEW_BINDING='bound')
    monkeypatch.setattr(context,'open_context',lambda *_:pytest.fail('context created'))
    monkeypatch.setattr(hosted,'production_authority',lambda *_:pytest.fail('authority created'))
    with pytest.raises(StateError):c.run_from_environment(object(),env,apply=apply)
