from copy import deepcopy
import math
import pytest
from app import receipt_review_capacity_cutover as c,receipt_review_capacity_restore as r
from app.drive_run_state import StateError
from test_receipt_capacity_script_cutover import setup
from test_receipt_hosted_connection import script


def test_cross_language_snapshot_digest_preserves_numeric_bits_and_value_types():
    value={'unicode':'😀日本語\u2028','tiny':1e-7,'whole':1.0,'minuszero':-0.0,'mixed':[True,False,None,'1',1,1.5]}
    reply=script([dict(action='capacity_snapshot_digest',value=value)])
    assert reply['errors']==[]and reply['outputs']==[r.snapshot_digest(value)]and reply['writes']==0
    assert r.snapshot_digest(1)==r.snapshot_digest(1.0)
    assert len({r.snapshot_digest(x)for x in [1,'1',True,None,0,-0.0]})==6
    for x in [math.inf,math.nan,2**53,1e20]:
        with pytest.raises(StateError):r.snapshot_digest(x)


def test_only_unordered_protection_and_fold_representation_is_normalized_without_dropping_duplicates():
    source=dict(sheet_metadata=dict(protectedRanges=[dict(protectedRangeId=7,warningOnly=True,unprotectedRanges=[dict(startRowIndex=9),dict(startRowIndex=2),dict(startRowIndex=2)]),dict(protectedRangeId=3)],
        rowGroups=[dict(depth=1,range=dict(startIndex=12)),dict(depth=1,range=dict(startIndex=2),collapsed=True)]),cells=[dict(note='Preserve input exactly')])
    before=deepcopy(source);reordered=deepcopy(source)
    reordered['sheet_metadata']['protectedRanges'].reverse();reordered['sheet_metadata']['protectedRanges'][1]['unprotectedRanges'].reverse()
    reordered['sheet_metadata']['rowGroups'].reverse();reordered['sheet_metadata']['rowGroups'][1]['collapsed']=False
    assert r.source_equal(source,reordered)and r.source_digest(source)==r.source_digest(reordered)and source==before
    reply=script([dict(action='capacity_source_digest',value=source),dict(action='capacity_source_digest',value=reordered)])
    assert reply['errors']==[]and reply['outputs']==[r.source_digest(source)]*2 and reply['writes']==0
    reordered['sheet_metadata']['protectedRanges'][1]['unprotectedRanges'].pop()
    assert not r.source_equal(source,reordered)and r.source_digest(source)!=r.source_digest(reordered)


@pytest.fixture(scope='module')
def migrated_image():
    # Exercise the complete real migration once, then clone its verified
    # durable postimage. Each fault case still executes the real restoration,
    # ScriptLock, CAS and independent REST reader against isolated stores.
    with pytest.MonkeyPatch.context()as monkeypatch:
        native,config,args,calls,port,observer,plan,db,parent,ai=setup(monkeypatch)
        archive=args['load_backup'](config['backup'])
        c.cutover(native,config,**args)
        protected=deepcopy((db.rows,parent.value,native.payload,port.state))
        yield dict(payload=native.payload,expected_digest=native.expected_digest,spreadsheet_id=native.spreadsheet_id,
            binding=deepcopy(native.transport.binding),state=deepcopy(port.state),flags=deepcopy(port.flags),
            config=deepcopy(config),archive=deepcopy(archive),plan=deepcopy(plan),db=db,parent=parent,ai=ai,
            guard=args['guard'],observe=args['observe'])
        assert (db.rows,parent.value,native.payload,port.state)==protected
        assert db.calls==ai.analyze_receipt.call_count==0


def complete(monkeypatch,migrated_image):
    from app.receipt_reimport_production import ReimportStore
    from test_receipt_reimport_production import MemoryTransport
    from test_receipt_column_layout import ColumnScriptReview
    from test_receipt_column_cutover import ScriptObserver
    image=migrated_image
    native=ReimportStore(MemoryTransport(image['payload']),image['expected_digest'],image['spreadsheet_id'])
    native.transport.binding=deepcopy(image['binding'])
    config,archive,plan=deepcopy((image['config'],image['archive'],image['plan']))
    port=ColumnScriptReview(100);port.state=deepcopy(image['state']);port.flags=deepcopy(image['flags'])
    port.bootstrap_transport=native.transport;observer=ScriptObserver(port);calls=[]
    def invoke(action,key,file_id,payload):
        calls.append(action)
        return port.call(dict(action='column_cutover',command=dict(action=action,record_digest=key,file_id=file_id,payload_sha256=payload)))
    port.cutover_columns=invoke
    def status(enabled,stopped):
        value=observer.registration_status(plan['cases'][0]['entry']['request_id'])
        return value['registration_enabled']is enabled and value['backend_enabled']is enabled and value['stopped']is stopped
    args=dict(load_backup=lambda _:deepcopy(archive),guard=image['guard'],observe=image['observe'],status=status)
    db,parent,ai=image['db'],image['parent'],image['ai']
    rebuilt=r.archive_plan(archive,config['spreadsheet_id']);c.check_plan(rebuilt,archive,config)
    assert c.cases_digest(rebuilt)==c.cases_digest(plan)
    approval=dict(record_digest=c.digest(config),approval_reference='Synthetic explicit restoration with owner quiescent')
    kw=dict(load_backup=args['load_backup'],capture=lambda:r.current(observer,after=True),observe=args['observe'],guard=args['guard'],
        port=port,verify=lambda p,on,stop:r.independent_readback(observer,p,on,stop),status=args['status'])
    return native,config,approval,kw,calls,port,observer,plan,db,parent,ai


def test_actual_script_restores_exact_original_grid_and_same_uuid_without_accounting_or_ai(monkeypatch,migrated_image):
    native,config,approval,args,calls,port,observer,plan,db,parent,ai=complete(monkeypatch,migrated_image)
    protected=deepcopy((db.rows,parent.value,native.value['receipt_hosted_v1']))
    assert r.restore(native,config,approval,**args)['written']==0
    assert calls[-4:]==['capacity_restore_pause','capacity_restore_apply','capacity_restore_finish','capacity_restore_resume']
    assert r.independent_readback(observer,plan,True,False)['verified']
    assert native.value[c.HISTORY][c.digest(config)]['phase']=='complete'
    assert native.value[c.HISTORY][c.digest(config)]['restoration']['complete']is True
    assert (db.rows,parent.value,native.value['receipt_hosted_v1'])==protected and db.calls==ai.analyze_receipt.call_count==0
    with pytest.raises(StateError):r.restore(native,config,approval,**args)


@pytest.mark.parametrize('change',['owner_note','extra_item','new_registration','new_case','new_format','formula_same_value'])
def test_restore_stops_over_any_new_input_registration_or_case_before_intent_or_rpc(monkeypatch,migrated_image,change):
    native,config,approval,args,calls,port,observer,plan,db,parent,ai=complete(monkeypatch,migrated_image)
    image,rows,history=r.current(observer,after=True)
    if change=='owner_note':image['cells'][10][1]['note']='New owner input'
    elif change=='extra_item':image['cells'][388][1]['userEnteredValue']=dict(stringValue='Additional product')
    elif change=='new_registration':history.append(['A new registration'])
    elif change=='new_format':image['cells'][388][1].setdefault('userEnteredFormat',{})['wrapStrategy']='CLIP'
    elif change=='formula_same_value':image['cells'][388][1]['userEnteredValue']=dict(formulaValue='=""')
    else:rows.append(['A new case'])
    args['capture']=lambda:(image,rows,history)
    before=deepcopy(native.value);old=list(calls)
    with pytest.raises((StateError,ValueError)):r.restore(native,config,approval,**args)
    assert native.value==before and calls==old and db.calls==ai.analyze_receipt.call_count==0


@pytest.mark.parametrize('action',['capacity_restore_pause','capacity_restore_apply','capacity_restore_finish','capacity_restore_resume'])
@pytest.mark.parametrize('when',['before','after'])
def test_restore_unknown_delivery_preserves_native_fence_and_never_replays(monkeypatch,migrated_image,action,when):
    from app.receipt_hosted import ReceiptOwner
    native,config,approval,args,calls,port,observer,plan,db,parent,ai=complete(monkeypatch,migrated_image)
    invoke=port.cutover_columns;attempts=[];protected=deepcopy((db.rows,parent.value))
    def uncertain(name,*values):
        attempts.append(name)
        if name==action and when=='before':raise TimeoutError('Synthetic pre-delivery failure')
        answer=invoke(name,*values)
        if name==action and when=='after':raise TimeoutError('Synthetic lost response')
        return answer
    port.cutover_columns=uncertain
    with pytest.raises(TimeoutError):r.restore(native,config,approval,**args)
    old=list(attempts)
    with pytest.raises(StateError,match='unknown_no_retry'):ReceiptOwner(native).read()
    with pytest.raises(StateError):r.restore(native,config,approval,**args)
    assert attempts==old and (db.rows,parent.value)==protected and db.calls==ai.analyze_receipt.call_count==0


def test_script_rechecks_exact_restore_preimage_after_python_capture_before_any_write(monkeypatch,migrated_image):
    native,config,approval,args,calls,port,observer,plan,db,parent,ai=complete(monkeypatch,migrated_image)
    invoke=port.cutover_columns
    def raced(name,*values):
        if name=='capacity_restore_pause':port.state['column_cells'].setdefault('11:2',{})['note']='New owner input after capture'
        return invoke(name,*values)
    port.cutover_columns=raced
    with pytest.raises(StateError,match='restore_input_changed'):r.restore(native,config,approval,**args)
    assert 'New owner input after capture'==port.state['column_cells']['11:2']['note']
    assert args['status'](True,False)and db.calls==ai.analyze_receipt.call_count==0
    assert native.value[c.HISTORY][c.digest(config)]['phase']=='capacity_restore_started'
