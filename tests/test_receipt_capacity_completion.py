"""A stopped partial migration permits no loss of owner data or replay."""
from copy import deepcopy
from hashlib import sha256
import json
import pytest
from app import receipt_capacity_completion as completion,receipt_review_capacity_cutover as c
from app import receipt_review_capacity_restore as restore,receipt_review_layout as layout
from app.drive_run_state import StateError
from app.receipt_review_column_migration import literal
from test_receipt_capacity_recovery import started
from test_receipt_capacity_script_cutover import setup


@pytest.fixture(scope='module')
def initial_image():
    with pytest.MonkeyPatch.context()as monkeypatch:
        native,config,args,calls,port,observer,plan,db,parent,ai=setup(monkeypatch)
        port.flags['capacity_fail_before_decoration']=True
        with pytest.raises(StateError):c.cutover(native,config,**args)
        assert calls==['capacity_pause','capacity_apply']
        port.flags.pop('capacity_fail_before_decoration');port.capacity=100
        image,catalog,requests=restore.current(observer,after=True)
        return plan,image,catalog,requests


def test_partial_evidence_checks_inputs_but_is_not_final_postimage(initial_image):
    plan,image,catalog,requests=initial_image
    before=deepcopy(image)
    proof=completion.partial_readback(plan,image,catalog,requests)
    assert proof['inputs_verified']and proof['cases']==1 and image==before
    assert proof['new_uuids']==proof['financial_write_count']==0
    with pytest.raises(StateError):c.check_readback(plan,image,catalog,requests)


@pytest.mark.parametrize('change',['memo','item','extra_item','uuid','note','font','link','catalog','history','tail_note','column_metadata','warning'])
def test_partial_completion_refuses_every_owner_or_identity_change(initial_image,change):
    plan,image,catalog,requests=deepcopy(initial_image)
    def row(key):return next(i for i,(_,field)in enumerate(layout.fields())if field==key)
    if change=='memo':image['cells'][row(7)][1]['userEnteredValue']=literal('New owner memo')
    elif change=='item':image['cells'][row(9)][1]['userEnteredValue']=literal('Changed owner product')
    elif change=='extra_item':image['cells'][row(layout.item_offset(43))][1]['userEnteredValue']=literal('New owner product')
    elif change=='uuid':image['cells'][row(93)][1]['userEnteredValue']=literal('different-request')
    elif change=='note':image['cells'][row(9)][1]['note']='New cell note'
    elif change=='font':image['cells'][row(9)][1].setdefault('userEnteredFormat',{})['textFormat']=dict(bold=True)
    elif change=='link':image['cells'][row(2)][1].setdefault('userEnteredFormat',{})['textFormat']=dict(link=dict(uri='https://example.invalid/other'))
    elif change=='catalog':catalog.append(['New case'])
    elif change=='history':requests.append(['New registration'])
    elif change=='tail_note':image['cells'][-1][1]['note']='Keep this tail note'
    elif change=='column_metadata':image['column_metadata'][1]['developerMetadata'][0]['metadataValue']='wrong-case'
    else:image['sheet_metadata'].setdefault('protectedRanges',[]).append(dict(protectedRangeId=9876,warningOnly=True))
    with pytest.raises((StateError,ValueError)):completion.partial_readback(plan,image,catalog,requests)


def proposal(native,config):
    return dict(schema=completion.SCHEMA,record_digest=c.digest(config),operation_digest=c.digest(native.value[c.HISTORY][c.digest(config)]),
        before_native_sha256=sha256(native.payload).hexdigest(),before_source_digest='b'*64,failed_run_id='123456789',
        approval_reference='Synthetic independent partial-readback approval')


@pytest.mark.parametrize('fault',['native','operation','configuration','financial_on','old_history','already_started','mixed_selection'])
def test_native_preflight_preserves_the_first_intent_and_denies_stale_or_mixed_requests(monkeypatch,fault):
    native,config,_,original,db,parent,ai=started(monkeypatch)
    approval=proposal(native,config)
    if fault=='native':approval['before_native_sha256']='c'*64
    elif fault=='operation':approval['operation_digest']='d'*64
    elif fault=='configuration':config=deepcopy(config);config['approval_reference']='Different configuration'
    elif fault in {'financial_on','old_history','already_started'}:
        whole=deepcopy(native.value)
        if fault=='financial_on':whole['receipt_hosted_v1']['financial_write_enabled']=True
        elif fault=='old_history':whole['unexpected_old_history']='Changed'
        else:whole[c.HISTORY][c.digest(config)]['completion']=dict(phase='started')
        c.save(native,whole);approval=proposal(native,config)
    before=deepcopy(native.value)
    if fault=='mixed_selection':
        env=dict(GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps({completion.KEY:approval,'review_capacity_no_effect':{}}))
        with pytest.raises(StateError):completion.selection(env,config)
    else:
        with pytest.raises(StateError):completion.preflight(native,config,approval)
    assert native.value==before and db.calls==ai.analyze_receipt.call_count==0


def test_preflight_only_accepts_the_unchanged_paused_root_and_retains_unknown_attempt(monkeypatch):
    native,config,_,original,db,parent,ai=started(monkeypatch)
    before=deepcopy(native.value)
    assert completion.preflight(native,config,proposal(native,config))==original
    assert native.value==before and db.calls==ai.analyze_receipt.call_count==0
