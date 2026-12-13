"""Conservative metadata-only intake uses the normal owner, never an AI plan."""
from copy import deepcopy
import json
from unittest.mock import Mock
import pytest

from app import receipt_confirmation_production as scan
from app.drive_receipts import (receipt_intake_exclusions,receipt_intake_source_matches,
    receipt_intake_check_bytes,receipt_intake_plan_matches)
from app.drive_run_state import StateError
from test_receipt_intake_suppression_scope import scope
from test_receipt_normal_scan import scanner


def restriction():
    selected=scope();selected['only'][0].update(processing_hold='privacy_unknown',sha256Checksum='c'*64)
    return selected


def test_hold_scope_cannot_become_a_payload_or_financial_plan():
    selected=restriction();item=selected['only'][0];raw=json.dumps(selected)
    source=dict(source_id=item['id'],version=item['version'],sha256=item['sha256Checksum'],mime_type=item['mimeType'])
    assert receipt_intake_exclusions(raw,files=[item])==set(selected['excluded'])
    assert not receipt_intake_source_matches(raw,source)
    assert not receipt_intake_plan_matches(raw,source,{})
    with pytest.raises(ValueError,match='receipt_intake_scope_changed'):
        receipt_intake_check_bytes(raw,source,b'x'*123)


@pytest.mark.parametrize('fault',['normal','false','extra','purchase'])
def test_metadata_hold_is_not_a_privacy_override_or_financial_permission(fault):
    selected=restriction();item=selected['only'][0]
    if fault=='normal':item['processing_hold']='normal'
    elif fault=='false':item['processing_hold']=False
    elif fault=='extra':item['ai_allowed']=True
    else:item['expected_purchase']=dict(expense_id='synthetic-expense',amount=123)
    with pytest.raises(ValueError,match='receipt_intake_exclusions_invalid'):
        receipt_intake_exclusions(json.dumps(selected))


@pytest.mark.parametrize('fault',[None,'version','hash','mime','size','folder','trashed','concurrent'])
def test_unknown_single_page_admission_never_downloads_ocr_or_ai(monkeypatch,tmp_path,fault):
    selected=restriction();item=selected['only'][0]
    store,db,api,download,path,env,before=scanner(monkeypatch,tmp_path,[item])
    observed={k:v for k,v in item.items()if k!='processing_hold'}
    observed.update(parents=['synthetic-inbox'],trashed=False)
    altered=deepcopy(observed)
    if fault in {'version','hash','mime','size'}:
        key={'version':'version','hash':'sha256Checksum','mime':'mimeType','size':'size'}[fault]
        altered[key]={'version':'10','hash':'b'*64,'mime':'application/pdf','size':'124'}[fault]
    elif fault=='folder':altered['parents']=['other-inbox']
    elif fault=='trashed':altered['trashed']=True
    elif fault=='concurrent':altered['version']='10'
    api.files().get().execute.side_effect=[observed,altered]if fault=='concurrent'else lambda **_:deepcopy(altered)
    env['RECEIPT_INTAKE_EXCLUDED_SOURCE_IDS']=json.dumps(selected)
    gate=Mock(side_effect=AssertionError('metadata hold must not OCR or classify content'))
    monkeypatch.setattr(scan,'evaluate_receipt_privacy',gate)
    baseline=deepcopy((store.value,db.rows))
    if fault:
        with pytest.raises(StateError,match='confirmation_source_changed'):scan.execute(env,True)
        assert (store.value,db.rows)==baseline and not path.exists()
    else:
        result=scan.execute(env,True);plan=json.loads(path.read_text())
        assert result['blocked']==1 and result['written']==0
        assert plan['sources']==plan['multipage_sources']==[] and len(plan['native_questions'])==1
        hold=store.value['confirmation_items'][plan['native_questions'][0]['native_ref']['key']]
        assert hold['inputs']==['']*8 and hold['status']=='waiting'
        assert hold['gate']['classification']=='sensitive_unknown'
        assert 'privacy未確定' in hold['reason'] and '取得できませんでした' not in hold['reason']
        assert all(store.value['confirmation_items'][k]==v for k,v in baseline[0]['confirmation_items'].items())
        assert db.rows==baseline[1] and db.writes==0
    download.assert_not_called();gate.assert_not_called()


@pytest.mark.parametrize('processing_hold',[None,'privacy_unknown'])
def test_unknown_memo_reaches_existing_column_without_registration(monkeypatch,processing_hold):
    from test_receipt_scan_questions import rig
    from test_receipt_column_layout import ColumnScriptReview
    from app import receipt_scan_questions as questions
    from app.medical_receipt_privacy import classify_receipt_text
    from app.receipt_confirmation import PRIVACY_UNKNOWN_REASON
    runtime,_,ai,_,db,_,parent,_,service,_=rig(monkeypatch)
    source=deepcopy(next(iter(service.items.values()))['source'])
    value=deepcopy(runtime.owner.store.value);value['confirmation_items']={};runtime.owner.store.save(value)
    service.verify_source=Mock(return_value=dict(version=source['version']))
    service.observe_intake_hold(source,'synthetic-folder',classify_receipt_text(''),processing_hold=processing_hold)
    before=deepcopy((service.items,db.rows,parent.value));port=ColumnScriptReview();runtime.review=port
    rows=questions.references({},service.items,'synthetic-folder')
    assert questions.stage(runtime,rows,'synthetic-folder')==1
    case=json.loads(port.state['cases'][-1][4])
    assert case['draft']['note']==PRIVACY_UNKNOWN_REASON
    assert case['original_url'].endswith(source['source_id']+'/view')
    assert port.calls.count('intake')==1 and port.calls.count('claim')==0
    assert (service.items,db.rows,parent.value)==before and db.calls==ai.analyze_receipt.call_count==0



@pytest.mark.parametrize('native_owned',[False,True])
def test_financial_on_normal_parent_still_only_stages_unknown_and_never_overrides_owner(monkeypatch,tmp_path,native_owned):
    from test_receipt_blocked_progress import prepared
    runtime,transport,ai,db,multi,single,_,download,privacy,_=prepared(monkeypatch,tmp_path,owned=native_owned)
    target=dict(multi,size='123',sha256Checksum='c'*64)
    from app.google_clients import read_only_drive_service
    api=read_only_drive_service();api.files().list().execute.return_value=dict(files=[target,single])
    api.files().get().execute.return_value=dict(target,parents=['synthetic-inbox'],trashed=False)
    # Use the exact existing configured inbox; the synthetic reader's hash is
    # metadata, never an OCR/classification result or native posting authority.
    folder=runtime.review.state['config']['folder_id']
    api.files().get().execute.return_value['parents']=[folder]
    selected=dict(schema='receipt-intake-suppression-v1',excluded=[],only=[dict(target,processing_hold='privacy_unknown')])
    path=tmp_path/'normal-financial-on.json';before=deepcopy(runtime.owner.store.value);ledger=deepcopy(db.rows)
    result=scan.execute(dict(RECEIPT_SCAN_PLAN=str(path),RECEIPT_HOSTED_REVIEW_BINDING='synthetic-owner-binding',
        RECEIPT_PARENT_ATTEMPT=runtime.writer.authority.attempt,PDF_INTAKE_AUTOMATION_ENABLED='false',
        PDF_INTAKE_CONFIG_FILE_ID='synthetic-config',RECEIPT_INTAKE_LIMIT='1',
        RECEIPT_INTAKE_EXCLUDED_SOURCE_IDS=json.dumps(selected)),True)
    plan=json.loads(path.read_text())
    assert plan['sources']==plan['multipage_sources']==[]
    assert runtime.owner.store.value['receipt_hosted_v1']==before['receipt_hosted_v1']
    assert db.rows==ledger and db.calls==ai.analyze_receipt.call_count==0
    download.assert_not_called();privacy.assert_not_called()
    if native_owned:
        assert result['found']==0 and transport.read()==runtime.owner.store.payload
        assert runtime.owner.store.value==before
    else:
        assert result['blocked']==1 and len(plan['native_questions'])==1




@pytest.mark.parametrize('multipage',[False,True])
def test_kind_closed_then_unknown_is_held_once_without_new_request_and_does_not_starve(monkeypatch,tmp_path,multipage):
    from hashlib import sha256
    from test_receipt_blocked_progress import prepared
    from app.receipt_confirmation import review_id,INTAKE_CLOSED_NO_EFFECT_REASON,INTAKE_REHELD_REASON
    from types import SimpleNamespace
    runtime,_,ai,db,multi,single,_,download,privacy,run=prepared(monkeypatch,tmp_path)
    multi['sha256Checksum']=sha256(b'synthetic two-page original').hexdigest()
    if not multipage:multi['mimeType']='image/png'
    source=dict(source_id=multi['id'],version=multi['version'],sha256=multi['sha256Checksum'],mime_type=multi['mimeType'])
    key=review_id('intake',source);value=deepcopy(runtime.owner.store.value)
    old=dict(kind='intake',source=source,folder_id=runtime.review.state['config']['folder_id'],status='closed_machine',
        reason=INTAKE_CLOSED_NO_EFFECT_REASON,gate=dict(classification='sensitive_unknown',reason='insufficient_evidence',extraction='unknown'),inputs=['']*8)
    value.setdefault('confirmation_items',{})[key]=deepcopy(old);runtime.owner.store.save(value)
    before=deepcopy((runtime.owner.store.value,db.rows))
    privacy.side_effect=lambda payload,*_:SimpleNamespace(classification='sensitive_unknown'if payload==b'synthetic two-page original'else'normal',gemini_allowed=payload!=b'synthetic two-page original')
    result,plan=run(1)
    assert result['blocked']==1 and plan['sources']==plan['multipage_sources']==[]
    assert 'native_questions'not in plan
    held=runtime.owner.store.value['confirmation_items'][key]
    assert held['source']==old['source']and held['inputs']==old['inputs']and held['status']=='waiting'
    assert held['reason']==INTAKE_REHELD_REASON
    kept=deepcopy(runtime.owner.store.value);kept['confirmation_items'][key]=deepcopy(old)
    assert kept==before[0]  # All UUIDs, completed requests and history unchanged.
    result,plan=run(2)
    assert [s['source_id']for s in plan['sources']]==[single['id']]
    assert [c.args[0]for c in download.call_args_list]==[multi['id'],single['id']]
    assert runtime.owner.store.value['confirmation_items'][key]==held
    assert db.rows==before[1]and db.calls==ai.analyze_receipt.call_count==0


def test_unknown_rehold_does_not_adopt_changed_source_or_old_input(monkeypatch,tmp_path):
    from app.receipt_confirmation import ReceiptConfirmation,review_id,INTAKE_CLOSED_NO_EFFECT_REASON
    from app.medical_receipt_privacy import classify_receipt_text
    from test_receipt_scan_questions import rig
    runtime,_,_,_,_,_,_,_,service,_=rig(monkeypatch)
    source=dict(source_id='synthetic-closed-source',version='1',sha256='c'*64,mime_type='application/pdf')
    key=review_id('intake',source);value=deepcopy(runtime.owner.store.value)
    old=dict(kind='intake',source=source,folder_id='synthetic-folder',status='closed_machine',reason=INTAKE_CLOSED_NO_EFFECT_REASON,
        gate=dict(classification='sensitive_unknown'),inputs=['']*8)
    value.setdefault('confirmation_items',{})[key]=deepcopy(old);runtime.owner.store.save(value)
    changed=dict(source,version='2')
    assert not service.observe_intake_hold(changed,'synthetic-folder',classify_receipt_text(''))
    assert service.items[key]==old
    value=deepcopy(runtime.owner.store.value);value['confirmation_items'][key]['inputs'][0]='Retained input';runtime.owner.store.save(value)
    before=deepcopy(runtime.owner.store.value)
    assert not service.observe_intake_hold(source,'synthetic-folder',classify_receipt_text(''))
    assert runtime.owner.store.value==before

