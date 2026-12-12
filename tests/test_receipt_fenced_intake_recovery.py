"""Nonfinancial intake completion keeps old failure, UUID and all writer fences."""
from copy import deepcopy
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import Mock
import base64,json

import pytest

from app import receipt_existing_parent_recovery as r,receipt_review_purposes as p
from app import receipt_source_identity as identity
from app.page_receipt_model import digest
from app.drive_run_state import StateError
from test_receipt_existing_parent_recovery import fixture as old_fixture
from test_receipt_normal_source_owners import prepare


def fixture(monkeypatch):
    k,ai,db=old_fixture(monkeypatch);native=k['native']
    root,source,b=prepare(SimpleNamespace(owner=SimpleNamespace(store=native)))
    root=deepcopy(root);root['receipt_hosted_v1']['financial_write_enabled']=True;root.setdefault('confirmation_items',{});initial=deepcopy(root)
    key='synthetic-new-held-native-key';item=dict(kind='intake',source={k:v for k,v in source.items()if k!='classification'},
        status='waiting',inputs=['']*8,folder_id=b['owner']['parents'][0],reason='Synthetic privacy UNKNOWN',
        gate=dict(classification='sensitive_unknown',reason='synthetic',extraction='extracted'))
    e=p.make_case('intake',key,item,source=source,hold_reason='',original_url='https://drive.google.com/file/d/'+source['source_id']+'/view',
        draft=dict(action='',kind='',note=''),choices=['種類を確認','保留する'])
    request=dict(schema='receipt-native-review-request-v1',state='started',phase='intake',kind=e['kind'],purpose=e['purpose'],
        case_id=e['case_id'],native_ref=e['native_ref'],entry_digest=digest(e),snapshot_digest=e['baseline_digest'])
    root.setdefault('confirmation_items',{})[key]=item;root['receipt_hosted_v1']['requests'][e['request_id']]=request;native.save(root)
    record={key:value for key,value in k['record'].items()if key not in r.OBSERVATIONS}
    record.update(schema=r.FENCED,native_sha256=sha256(native.payload).hexdigest(),manifest_digest=digest(root['manifest']),
        intake=dict(entry=e,request=deepcopy(request),native_item=deepcopy(item),initial_root_digest=digest(initial),baseline=b,owner_policy=identity.proposed_owner_policy(root)),
        **{key:str(n+1)*64 for n,key in enumerate(r.FENCED_OBSERVATIONS)})
    record['evidence_reference']=digest({key:value for key,value in record.items()if key!='evidence_reference'})
    k['record']=record;k['observe']=Mock(return_value={key:record[key]for key in r.FENCED_OBSERVATIONS})
    def deliver(entry):
        assert entry==e and native.value['receipt_hosted_v1']['requests'][entry['request_id']]==request
        assert identity.lookup(native.value,source)==b and native.value[identity.OWNER_POLICY]==record['intake']['owner_policy']
        k['observe'].return_value['ui_sha256']='f'*64
    k['deliver']=Mock(side_effect=deliver)
    return k,ai,db


def test_preview_then_existing_intake_completion_preserves_uuid_privacy_history_and_finance(monkeypatch):
    from app.receipt_review_column_cutover import unpack_archive
    k,ai,db=fixture(monkeypatch);native=k['native'];before=deepcopy(native.value);parent=k['parent'].read();pw=k['parent'].writes;nw=native.transport.writes
    assert r.reconcile(**dict(k,apply=False))['mode']=='preview'
    assert k['deliver'].call_count==0 and native.transport.writes==nw and k['parent'].writes==pw
    assert r.reconcile(**k)['automatic_resume'] is False
    archive=native.value[r.HISTORY][digest(k['record'])]
    assert unpack_archive(archive['record_packed'])==k['record'] and base64.b64decode(archive['original_parent_exact_b64'])==parent
    assert archive['delivery_phase']=='complete' and native.transport.read()==native.payload
    restored=deepcopy(native.value);restored.pop(r.HISTORY);restored.pop(identity.OWNER_POLICY);restored.pop(identity.KEY)
    rid=k['record']['intake']['entry']['request_id'];restored['receipt_hosted_v1']['requests'][rid]['state']='started'
    assert restored==before and k['deliver'].call_count==1
    assert json.loads(k['parent'].read())['generation']==json.loads(parent)['generation']+1
    assert native.value['receipt_hosted_v1']['requests'][rid]['state']=='draft' and native.value['receipt_hosted_v1']['financial_write_enabled']is True
    assert db.calls==ai.analyze_receipt.call_count==0
    with pytest.raises(StateError):r.reconcile(**k)
    assert k['deliver'].call_count==1


@pytest.mark.parametrize('change',['queued','native_item','initial_root','policy','baseline','financial_intent','observation','other_parent'])
def test_changed_context_stops_before_native_ui_or_parent_writes(monkeypatch,change):
    k,_,_=fixture(monkeypatch);record=k['record'];native=k['native'];rid=record['intake']['entry']['request_id']
    if change=='queued':native.value['receipt_hosted_v1']['requests'][rid]['state']='draft'
    if change=='native_item':native.value['confirmation_items'][record['intake']['entry']['native_ref']['key']]['inputs'][0]='changed input'
    if change=='initial_root':record['intake']['initial_root_digest']='0'*64
    if change=='policy':record['intake']['owner_policy']['owners'].append('unapproved@synthetic.invalid')
    if change=='baseline':record['intake']['baseline']['owner']['headRevisionId']='changed'
    if change=='financial_intent':native.value['receipt_hosted_v1']['requests'][rid]['posting']=dict(phase='writer_started')
    if change=='observation':k['observe'].return_value['registry_sha256']='0'*64
    if change=='other_parent':k['parent'].payload+=b' '
    record['evidence_reference']=digest({key:value for key,value in record.items()if key!='evidence_reference'})
    nw=native.transport.writes;pw=k['parent'].writes
    with pytest.raises((StateError,KeyError)):r.reconcile(**k)
    assert native.transport.writes==nw and k['parent'].writes==pw and k['deliver'].call_count==0


def test_lost_intake_response_is_not_resent_and_keeps_parent_and_started_fences(monkeypatch):
    k,ai,db=fixture(monkeypatch);parent=k['parent'].read();rid=k['record']['intake']['entry']['request_id']
    k['deliver'].side_effect=OSError('synthetic lost acknowledgement')
    with pytest.raises(OSError):r.reconcile(**k)
    assert k['parent'].read()==parent and k['native'].value['receipt_hosted_v1']['requests'][rid]['state']=='started'
    archive=k['native'].value[r.HISTORY][digest(k['record'])];assert archive['delivery_phase']=='started'
    with pytest.raises(StateError):r.reconcile(**k)
    assert k['deliver'].call_count==1 and db.calls==ai.analyze_receipt.call_count==0


def delivered_fixture(monkeypatch):
    k,ai,db=fixture(monkeypatch);deliver=k['deliver'].side_effect;transport=k['native'].transport
    def stopped(entry):
        deliver(entry)
        raise StateError('synthetic native dimension readback stop')
    k['deliver'].side_effect=stopped
    with pytest.raises(StateError):r.reconcile(**k)
    record=k['record'];archive=k['native'].value[r.HISTORY][digest(record)]
    completion=dict(schema=r.DELIVERED,native_sha256=sha256(k['native'].payload).hexdigest(),ui_sha256='f'*64,
        effect_proof_sha256='a'*64,delivery_operator=deepcopy(archive['operator']))
    completion['evidence_reference']=digest(dict(record_digest=digest(record),**completion))
    k.update(completion=completion,verify=Mock(return_value=deepcopy(record['intake']['entry'])),
        operator=dict(run_id=789,sha='d'*40,attempt=1))
    k['deliver'].reset_mock();k['deliver'].side_effect=AssertionError('never redeliver')
    k['native'].transport=transport  # A fresh process reopens the underlying store.
    return k,ai,db


def test_already_delivered_intake_completes_without_another_rpc_or_financial_effect(monkeypatch):
    k,ai,db=delivered_fixture(monkeypatch);native=k['native'];transport=native.transport;old=deepcopy(native.value);pw=k['parent'].writes;nw=transport.writes
    assert r.reconcile(**dict(k,apply=False))['mode']=='preview'
    assert native.value==old and native.transport.writes==nw and k['parent'].writes==pw
    result=r.reconcile(**k);archive=native.value[r.HISTORY][digest(k['record'])]
    assert result['intake_requests']==0 and transport.writes==nw+1 and k['parent'].writes==pw+1
    assert archive['delivery_phase']=='complete'and archive['completion_operator']==k['operator']
    assert archive['operator']==k['completion']['delivery_operator']
    restored=deepcopy(native.value);restored[r.HISTORY][digest(k['record'])]=old[r.HISTORY][digest(k['record'])]
    restored['receipt_hosted_v1']['requests'][k['record']['intake']['entry']['request_id']]['state']='started'
    assert restored==old and not k['deliver'].called and db.calls==ai.analyze_receipt.call_count==0
    with pytest.raises(StateError):r.reconcile(**k)
    assert transport.writes==nw+1


@pytest.mark.parametrize('change',['root','ui','registry','source','operator','original','parent','late_request'])
def test_delivered_completion_rejects_every_unproved_difference_before_write(monkeypatch,change):
    k,_,_=delivered_fixture(monkeypatch);native=k['native']
    if change=='root':native.payload+=b' '
    if change=='ui':k['observe'].return_value['ui_sha256']='0'*64
    if change=='registry':k['observe'].return_value['registry_sha256']='0'*64
    if change=='source':k['observe'].return_value['source_identity_sha256']='0'*64
    if change=='operator':k['completion']['delivery_operator']['run_id']+=1
    if change=='original':k['record']['native_sha256']='0'*64
    if change=='parent':k['parent'].payload+=b' '
    if change=='late_request':k['verify'].return_value=None
    pw=k['parent'].writes;nw=native.transport.writes
    with pytest.raises(StateError):r.reconcile(**k)
    assert native.transport.writes==nw and k['parent'].writes==pw and not k['deliver'].called


@pytest.mark.parametrize('apply',[False,True])
@pytest.mark.parametrize('delivered',[False,True])
def test_existing_environment_factory_uses_same_operator_port_and_readers(monkeypatch,apply,delivered):
    k,ai,db=(delivered_fixture if delivered else fixture)(monkeypatch);native=k['native'];native.transport.binding=SimpleNamespace(file_id='synthetic-native-file')
    info=dict(receipt_parent_reconciliation=k['record'])
    if delivered:info['receipt_parent_reconciliation_completion']=k['completion']
    env=dict(MANUAL_SCOPE='receipt_confirmation',MANUAL_MODE='apply'if apply else'preview',
        GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(info),
        KAKEIBO_STATE_FOLDER_ID=k['binding'].folder_id,KAKEIBO_RUN_LEDGER_FILE_ID=k['binding'].file_id,GITHUB_RUN_ID='456',GITHUB_SHA='b'*40)
    from app.receipt_normal_scope import completed
    folder=completed(native.value)['config']['after_binding']['folder_id']
    settings=SimpleNamespace(spreadsheet_id=native.spreadsheet_id,receipt_drive_folder_id=folder)
    port=SimpleNamespace(status=lambda:dict(source_owner_policy='existing-native-owners-v1'));owner=SimpleNamespace(catalog=lambda:{});sheets=object()
    monkeypatch.setattr('app.aupay_card_window_preview.GitHub',lambda _:object())
    monkeypatch.setattr(r,'execution_guard',lambda *_:None)
    monkeypatch.setattr('app.receipt_confirmation_production.open_context',lambda *_:(settings,native,None,None))
    monkeypatch.setattr('app.receipt_hosted_review.open_registration_observer',lambda *_:owner)
    monkeypatch.setattr('app.receipt_hosted_review._open_port',lambda *_:(port,{}))
    monkeypatch.setattr('app.google_clients.read_only_drive_service',lambda:object())
    monkeypatch.setattr('app.google_clients.read_only_sheets_service',lambda:sheets)
    monkeypatch.setattr('app.google_clients.drive_service',lambda:object())
    monkeypatch.setattr(r,'DriveStateTransport',lambda _,binding:k['parent']if binding.file_id==k['binding'].file_id else native.transport)
    monkeypatch.setattr(r,'observe',lambda *a:k['observe']())
    monkeypatch.setattr('app.receipt_review_column_cutover.read_grid',lambda actual:(None,None)if actual is owner else pytest.fail('wrong observer'))
    monkeypatch.setattr('app.receipt_source_operation.verify_intake_view',lambda *_:deepcopy(k['record']['intake']['entry']))
    monkeypatch.setattr(r,'deliver_fenced',lambda actual_owner,actual_port,entry:k['deliver'](entry)if actual_owner is owner and actual_port is port else pytest.fail('wrong receiver'))
    k['deliver'].side_effect=lambda entry:k['observe'].return_value.update(ui_sha256='f'*64) if entry==k['record']['intake']['entry'] else pytest.fail('wrong frozen entry')
    answer=r.run_from_environment(env,apply=apply)
    assert answer['financial_write_requests']==0 and k['deliver'].call_count==int(apply and not delivered)
    assert ai.analyze_receipt.call_count==db.calls==0


@pytest.mark.parametrize('fault',['native_before','native_after','parent_before','parent_after'])
def test_completion_response_loss_retains_effect_and_never_replays_intake(monkeypatch,fault):
    k,ai,db=delivered_fixture(monkeypatch);transport=k['native'].transport
    target=transport if fault.startswith('native')else k['parent'];setattr(target,'fail_'+fault.split('_')[1],True)
    if fault=='native_after':assert r.reconcile(**k)['mode']=='reconciled_stop'  # Existing exact readback confirms the save.
    else:
        with pytest.raises((StateError,OSError)):r.reconcile(**k)
    nw=transport.writes;pw=k['parent'].writes
    if not fault.endswith('before')or fault.startswith('parent'):
        with pytest.raises(StateError):r.reconcile(**k)
        assert transport.writes==nw and k['parent'].writes==pw
    assert not k['deliver'].called and ai.analyze_receipt.call_count==db.calls==0


@pytest.mark.parametrize('changed',['none','range','depth','collapse_unneeded','row_order'])
def test_only_existing_case_required_row_group_expansion_is_predicted(changed):
    from app import receipt_review_layout as layout
    from test_receipt_column_layout import ordinary
    entry=ordinary(9);column=layout.to_column(__import__('app.receipt_review_cases',fromlist=['make_row']).make_row(entry),entry)
    cells={(i,1):dict(effectiveValue={'numberValue'if type(v)in {int,float}else'boolValue'if type(v)is bool else'stringValue':v})for i,v in enumerate(column)}
    catalog=dict(valueRanges=[dict(values=[[],['','','','',json.dumps(entry)]])])
    groups=[dict(range=dict(sheetId=1,dimension='ROWS',startIndex=a,endIndex=b),depth=1,collapsed=True)for a,b in layout.foldable_ranges()]
    before=dict(properties=dict(sheetId=1),rowGroups=groups);after=deepcopy(before);after['rowGroups'][0]['collapsed']=False
    if changed=='range':after['rowGroups'][0]['range']['startIndex']+=1
    if changed=='depth':after['rowGroups'][0]['depth']=2
    if changed=='collapse_unneeded':after['rowGroups'][1]['collapsed']=False
    if changed=='row_order':after['rowGroups'].reverse()
    if changed=='none':
        expected=range(groups[0]['range']['startIndex'],groups[0]['range']['endIndex'])
        assert r.intake_group_expansion(cells,catalog,before,after,layout)==set(expected) and after==before
    else:
        with pytest.raises(StateError):
            r.intake_group_expansion(cells,catalog,before,after,layout)
            r.require(after==before,'receipt_existing_recovery_old_input_changed')
