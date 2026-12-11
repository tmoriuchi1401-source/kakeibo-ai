"""One Root bit through the real metadata lane; no live IO or money grant."""
from copy import deepcopy
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import Mock
import json

import pytest

from app import receipt_financial_setting as setting,receipt_source_operation as source
from app.drive_run_state import StateError
from app.receipt_hosted import KEY
from test_receipt_normal_scope import rig
from test_receipt_intake_suppression_scope import scope


def prepared(monkeypatch):
    runtime,transport,ai,port,db,parent,entry,settings,_=rig(monkeypatch)
    native=runtime.owner.store
    selected=scope();selected['only'][0]['expected_purchase']=dict(expense_id='synthetic-existing-purchase',amount=170)
    raw=json.dumps(selected)
    observation={k:'a'*64 for k in setting.OBS}
    record=dict(schema=setting.SCHEMA,native_file_id=transport.binding.file_id,
        before_native_sha256=sha256(native.payload).hexdigest(),financial_write_enabled=True,
        registration_probe=entry['request_id'],intake_config_sha256=sha256(raw.encode()).hexdigest(),
        observations=deepcopy(observation),approval_reference='Synthetic explicit approval only')
    bounded=SimpleNamespace(status=lambda:dict(enabled=True,stopped=False,processing_count=0),pending=lambda:[],
        registration_status=lambda rid:dict(registration_enabled=False,backend_enabled=True,stopped=False))
    return runtime,transport,ai,port,db,parent,entry,settings,record,raw,observation,bounded


@pytest.mark.parametrize('apply',[False,True])
def test_one_bit_only_and_replay_denied(monkeypatch,apply):
    runtime,transport,ai,port,db,parent,entry,settings,record,raw,obs,bounded=prepared(monkeypatch)
    native=runtime.owner.store;before=deepcopy(native.value);finance=deepcopy(db.rows);parent_before=parent.payload
    save=Mock(wraps=native.save);native.save=save
    result=setting.operate(native,record,intake_raw=raw,guard=Mock(),observe=lambda:deepcopy(obs),port=bounded,apply=apply)
    expected=deepcopy(before);expected[KEY]['financial_write_enabled']=apply
    assert native.value==expected and save.call_count==int(apply)
    assert db.rows==finance and parent.payload==parent_before and db.calls==ai.analyze_receipt.call_count==0
    assert result==dict(found=1,written=0,needs_review=0,financial_write_count=0)
    if apply:
        with pytest.raises(StateError):setting.operate(native,record,intake_raw=raw,guard=Mock(),observe=lambda:obs,port=bounded,apply=True)
        assert save.call_count==1


@pytest.mark.parametrize('fault',['root','file','probe','observation','pending','registration','processing','intake','unbounded','unexpected_purchase','authority'])
def test_failed_precondition_stops_before_save(monkeypatch,fault):
    runtime,transport,ai,port,db,parent,entry,settings,record,raw,obs,bounded=prepared(monkeypatch)
    native=runtime.owner.store;guard=Mock()
    if fault=='root':record['before_native_sha256']='b'*64
    elif fault=='file':record['native_file_id']='other-synthetic-native-file'
    elif fault=='probe':record['registration_probe']='00000000-0000-4000-8000-000000000000'
    elif fault=='observation':obs['ui_sha256']='b'*64
    elif fault=='pending':bounded.pending=lambda:['synthetic-unexpected-request']
    elif fault=='registration':bounded.registration_status=lambda _:dict(registration_enabled=True,backend_enabled=True,stopped=False)
    elif fault=='processing':bounded.status=lambda:dict(enabled=True,stopped=False,processing_count=1)
    elif fault=='intake':raw+=' '
    elif fault in {'unbounded','unexpected_purchase'}:
        selected=scope();raw='[]' if fault=='unbounded' else json.dumps(selected)
        record['intake_config_sha256']=sha256(raw.encode()).hexdigest()
    elif fault=='authority':guard.side_effect=StateError('synthetic_parent_changed')
    before=native.payload;native.save=Mock(side_effect=AssertionError('No save'))
    with pytest.raises(StateError):setting.operate(native,record,intake_raw=raw,guard=guard,observe=lambda:obs,port=bounded,apply=True)
    assert transport.read()==before and native.save.call_count==0 and db.calls==ai.analyze_receipt.call_count==0


def test_lost_save_reply_is_not_retried_or_reversed(monkeypatch):
    runtime,transport,ai,port,db,parent,entry,settings,record,raw,obs,bounded=prepared(monkeypatch)
    native=runtime.owner.store;save=native.save
    def lost(value):save(value);raise TimeoutError('Synthetic response unknown')
    native.save=Mock(side_effect=lost)
    with pytest.raises(TimeoutError):setting.operate(native,record,intake_raw=raw,guard=Mock(),observe=lambda:obs,port=bounded,apply=True)
    assert native.value[KEY]['financial_write_enabled'] is True and native.save.call_count==1
    with pytest.raises(StateError):setting.preflight(native,record)
    assert native.save.call_count==1


def test_existing_metadata_configuration_disallows_mix_and_schedules(monkeypatch):
    *_,record,raw,obs,bounded=prepared(monkeypatch)
    info=dict(review_normal_financial_setting=record)
    env=dict(GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(info),GITHUB_EVENT_NAME='workflow_dispatch',MANUAL_SCOPE='drive_receipts',MANUAL_MODE='apply')
    assert source.configuration(env)==dict(mode='restore',financial_setting=record)
    assert source.selected_configuration(dict(env,GITHUB_EVENT_NAME='schedule')) is None
    info['review_manual_posting']={}
    with pytest.raises(StateError):source.configuration(dict(env,GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(info)))


@pytest.mark.parametrize('apply',[False,True])
@pytest.mark.parametrize('binding_mismatch',[False,True])
def test_actual_parent_assemble_scan_child_context_changes_only_the_bit(monkeypatch,tmp_path,apply,binding_mismatch):
    from app import production_flow as flow,production_source as child,google_clients as clients
    from app import receipt_confirmation_production as context,receipt_hosted as hosted,receipt_hosted_review as review
    from app import receipt_parent_recovery as recovery,receipt_review_column_cutover as column,receipt_pdf_review as pdf
    from app.page_receipt_model import digest
    from app.production_ledger import ProductionLedger,initial_ledger
    from app.receipt_hosted_writer import ReviewOnlyReceiptAuthority
    from test_receipt_reimport_production import MemoryTransport
    runtime,transport,ai,port,db,old_parent,entry,settings,record,raw,obs,_=prepared(monkeypatch)
    native=runtime.owner.store;before=deepcopy(native.value);finance=deepcopy(db.rows)
    parent=ProductionLedger(MemoryTransport(initial_ledger(old_parent.binding)),old_parent.binding)
    parent_before=parent.payload
    port.call(dict(action='registration_disable'))
    assert 'RECEIPT_REVIEW_REGISTER_ENABLED' not in port.state['properties']
    binding=dict(port.status()['binding'],deployment_id='synthetic-native-deployment')
    def post(url,*,json,timeout,allow_redirects):
        assert url=='https://script.googleapis.com/v1/scripts/'+binding['deployment_id']+':run'
        if json['function']=='receiptReviewRegistrationStatus':
            result=port.call(dict(action='registration_status',request_id=json['parameters'][0],verify_source=json['parameters'][1]))
        else:
            assert json['function']=='receiptHostedBackend'
            request=json['parameters'][0];assert request['action']in {'status','pending'}
            result=getattr(port,request['action'])()
        return SimpleNamespace(status_code=200,json=lambda:dict(done=True,response={
            '@type':'type.googleapis.com/google.apps.script.v1.ExecutionResponse','result':result}))
    actual_port=review.OwnerReviewPort(SimpleNamespace(post=post),binding['script_id'],binding['deployment_id'])
    assert not hasattr(actual_port,'binding')  # _open_port's real transport contract.
    observer=SimpleNamespace(book_metadata=lambda:dict(sheets=[]),catalog=lambda:dict(synthetic='catalog'))
    registry=SimpleNamespace(load=lambda:dict(synthetic='registry'))
    observation=dict(financial_sha256=digest(finance),financial_metadata_sha256='a'*64,
        ui_sha256=digest(dict(book=observer.book_metadata(),grid=[],catalog=observer.catalog())),
        registry_sha256=digest(registry.load()),binding_sha256=digest(binding),
        peer_sha256=port.status()['source_binding_operator']['peer_properties_sha256'])
    record['observations']=observation
    settings.validate=Mock()
    env=dict(runtime.writer.authority.env,GITHUB_EVENT_NAME='workflow_dispatch',GITHUB_RUN_ATTEMPT='1',
        GITHUB_ACTOR='tmoriuchi1401-source',GITHUB_TRIGGERING_ACTOR='tmoriuchi1401-source',MANUAL_SCOPE='drive_receipts',
        MANUAL_MODE='apply' if apply else 'preview',RECEIPT_CONFIRMATION_BINDING='synthetic-bound-native',
        RECEIPT_HOSTED_REVIEW_BINDING='synthetic-bound-owner',GEMINI_API_KEY='SYNTHETIC_NO_AI',GOOGLE_GMAIL_TOKEN_JSON='SYNTHETIC_NO_MAIL',
        RECEIPT_INTAKE_EXCLUDED_SOURCE_IDS=raw,GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(dict(review_normal_financial_setting=record)))
    env.pop('RECEIPT_PARENT_ATTEMPT',None)
    monkeypatch.setattr(context,'open_context',lambda *_:(settings,native,db,Mock()))
    monkeypatch.setattr(child,'SheetsDB',lambda *_a,**_kw:SimpleNamespace(sid=settings.spreadsheet_id,svc=Mock()))
    monkeypatch.setattr(clients,'read_only_sheets_service',lambda:object())
    monkeypatch.setattr(child,'read_only_sheets_service',lambda:object())
    monkeypatch.setattr(child,'make_receipt_pipeline',lambda *_:pytest.fail('No AI factory for a Root setting'))
    monkeypatch.setattr(hosted,'production_authority',lambda _s,current:ReviewOnlyReceiptAuthority(current,parent))
    returned_binding=dict(binding,folder_id='unexpected-synthetic-folder')if binding_mismatch else binding
    monkeypatch.setattr(review,'_open_port',lambda *_:(actual_port,returned_binding))
    monkeypatch.setattr(review,'open_registration_observer',lambda *_:observer)
    monkeypatch.setattr(recovery,'financial_observation',lambda *_:dict(financial_sha256=digest(db.rows),financial_metadata_sha256='a'*64))
    monkeypatch.setattr(column,'read_grid',lambda *_:[])
    monkeypatch.setattr(pdf,'open_reviews',lambda *_:SimpleNamespace(store=registry))
    node=flow.subprocess.run;seen=[]
    def invoke(command,**kw):
        if command[0]=='node':return node(command,**kw)
        current=kw['env'];seen.append(command)
        assert current['RECEIPT_REVIEW_ONLY_PARENT_SHA256']==sha256(parent_before).hexdigest()
        assert not set(current)&{'GEMINI_API_KEY','GOOGLE_GMAIL_TOKEN_JSON'}
        with monkeypatch.context() as child_env:
            for key in ('GOOGLE_RECEIPT_OWNER_TOKEN_JSON','GEMINI_API_KEY','GOOGLE_GMAIL_TOKEN_JSON'):
                child_env.delenv(key,raising=False)
            for key,value in current.items():child_env.setenv(key,str(value))
            result=child.receipts(settings,apply=apply)
        return SimpleNamespace(returncode=0,stdout=json.dumps(result),stderr='')
    monkeypatch.setattr(flow.subprocess,'run',invoke)
    run=flow.assemble(env,tmp_path,apply=apply,bank_apply=False,ledger=parent)['receipts']
    if binding_mismatch:
        with pytest.raises(StateError):run()
        assert native.value==before and parent.payload==parent_before and db.rows==finance
        assert ai.analyze_receipt.call_count==db.calls==0
        return
    result=run()
    expected=deepcopy(before);expected[KEY]['financial_write_enabled']=apply
    assert result['written']==0 and result['financial_write_count']==0 and len(seen)==1
    assert native.value==expected and parent.payload==parent_before and db.rows==finance
    assert ai.analyze_receipt.call_count==db.calls==0
