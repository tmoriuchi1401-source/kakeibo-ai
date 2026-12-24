"""Actual native/Script planning stays zero-write under the existing RO role."""
from copy import deepcopy
from hashlib import sha256
from types import SimpleNamespace
import json
import pytest
from app import receipt_normal_plan_only as plans,receipt_normal_candidate as candidate
from app import receipt_normal_pdf_posting as normal
from app.drive_run_state import StateError
from app.receipt_hosted_writer import ReviewOnlyReceiptAuthority
from test_receipt_normal_candidate import execution_rig


def rig(monkeypatch):
    runtime,bridge,entry,service,db,accounting,ai,parent,runner=execution_rig(monkeypatch)
    prepared=candidate.complete(runtime,runner,entry['request_id'],apply=False)['plan']
    runtime.native_apply=runtime.owner.financial_apply=False
    value=deepcopy(runtime.owner.store.value);value['receipt_hosted_v1']['financial_write_enabled']=False
    runtime.owner.store.save(value);parent.complete('receipts',dict(written=0),0)
    money=normal.observe_financial(runtime)
    scope=dict(schema=plans.SCHEMA,native_file_id=runtime.owner.store.transport.binding.file_id,
        before_native_sha256=sha256(runtime.owner.store.payload).hexdigest(),parent_sha256=sha256(parent.payload).hexdigest(),
        financial_sha256=money['financial_sha256'],financial_metadata_sha256=money['financial_metadata_sha256'],
        requests=[dict(request_id=entry['request_id'],plan_digest=prepared['digest'])])
    env=dict(runtime.writer.authority.env);env.pop('RECEIPT_PARENT_ATTEMPT',None)
    owner=env['GITHUB_REPOSITORY'].split('/')[0]
    env.update(GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps({plans.KEY:scope}),GITHUB_EVENT_NAME='workflow_dispatch',
        GITHUB_RUN_ATTEMPT='1',GITHUB_ACTOR=owner,GITHUB_TRIGGERING_ACTOR=owner,MANUAL_SCOPE='drive_receipts',MANUAL_MODE='preview',
        RECEIPT_REVIEW_ONLY_PARENT_SHA256=scope['parent_sha256'])
    runtime.writer.authority=ReviewOnlyReceiptAuthority(env,parent)
    return runtime,bridge,entry,service,db,accounting,ai,parent,runner,scope,env


def snapshot(runtime,bridge,service,db,parent):
    return deepcopy((runtime.owner.store.value,bridge.state,service.store.load(),db.data,parent.value))


def test_selected_normal_plan_uses_actual_readonly_authority_and_cannot_apply(monkeypatch):
    runtime,bridge,entry,service,db,accounting,ai,parent,runner,scope,_=rig(monkeypatch)
    before=snapshot(runtime,bridge,service,db,parent)
    result=plans.execute(runtime,runner,scope)
    assert result['status']=='read_only_plans_verified' and result['found']==1 and result['written']==0
    assert result['plans']==[dict(selection_index=1,plan_digest=scope['requests'][0]['plan_digest'],
        expense_rows=4,receipt_rows=1,import_rows=1)]
    assert all(result[k]==0 for k in ('financial_write_requests','Root_write_requests','registry_write_requests','AI_requests','source_operations'))
    assert entry['request_id'] not in json.dumps(result) and entry['source']['source_id'] not in json.dumps(result)
    with pytest.raises(StateError,match='financial_write_forbidden'):
        runtime.writer.apply({},verify_intent=lambda _:pytest.fail('writer intent reached'))
    with pytest.raises(StateError):candidate.complete(runtime,runner,entry['request_id'],apply=True)
    assert snapshot(runtime,bridge,service,db,parent)==before
    assert not db.writes and accounting.calls==ai.analyze_receipt.call_count==0


@pytest.mark.parametrize('fault',['Root','financial','plan','selection'])
def test_changed_private_evidence_or_target_cannot_become_a_verified_plan(monkeypatch,fault):
    runtime,bridge,_,service,db,accounting,ai,parent,runner,scope,env=rig(monkeypatch)
    if fault=='Root':scope['before_native_sha256']='f'*64
    elif fault=='financial':scope['financial_sha256']='f'*64
    elif fault=='plan':scope['requests'][0]['plan_digest']='f'*64
    else:scope['requests'][0]['request_id']='00000000-0000-4000-8000-000000000000'
    # The private configuration is fixed first; none of these values is a
    # stand-in for a current native observation or permission to write.
    env['GOOGLE_RECEIPT_OWNER_TOKEN_JSON']=json.dumps({plans.KEY:scope})
    runtime.writer.authority=ReviewOnlyReceiptAuthority(env,parent)
    before=snapshot(runtime,bridge,service,db,parent)
    with pytest.raises(StateError):plans.execute(runtime,runner,scope)
    assert snapshot(runtime,bridge,service,db,parent)==before
    assert not db.writes and accounting.calls==ai.analyze_receipt.call_count==0


@pytest.mark.parametrize('fault',['apply','scope','retry','actor','debug','parent_attempt'])
def test_wrong_execution_cannot_open_a_client(monkeypatch,fault):
    *_,scope,env=rig(monkeypatch)
    if fault=='apply':env['MANUAL_MODE']='apply'
    elif fault=='scope':env['MANUAL_SCOPE']='all'
    elif fault=='retry':env['GITHUB_RUN_ATTEMPT']='2'
    elif fault=='actor':env['GITHUB_TRIGGERING_ACTOR']='other-synthetic-actor'
    elif fault=='debug':env['RUNNER_DEBUG']='1'
    else:env['RECEIPT_PARENT_ATTEMPT']='synthetic-old-unknown'
    monkeypatch.setattr('app.receipt_hosted.production_authority',lambda *_:pytest.fail('client opened'))
    with pytest.raises(StateError):plans.run_from_environment(SimpleNamespace(),env)


def test_parent_invoke_has_no_worker_or_ai_fallthrough_and_direct_source_is_denied(monkeypatch):
    from app import production_flow as flow,production_source as source
    *_,scope,env=rig(monkeypatch);env['GEMINI_API_KEY']='synthetic-unused-key'
    seen=[]
    def preview(current):
        assert 'GEMINI_API_KEY'not in current;seen.append(current)
        return dict(found=1,written=0)
    monkeypatch.setattr(plans,'preview_from_environment',preview)
    monkeypatch.setattr(flow.subprocess,'run',lambda *_a,**_k:pytest.fail('ordinary worker reached'))
    assert flow.invoke('receipts',apply=False,env=env)==dict(found=1,written=0)
    with pytest.raises(StateError):flow.invoke('receipts',apply=True,env=env)
    monkeypatch.setattr(source.os,'environ',env)
    with pytest.raises(StateError,match='hosted_entry_required'):
        source.receipts(SimpleNamespace(validate=lambda **_:pytest.fail('ordinary client reached')),apply=False)
    assert len(seen)==1


def test_selector_does_not_intercept_unrelated_core_or_ordinary_schedule(monkeypatch):
    *_,scope,env=rig(monkeypatch)
    assert plans.configuration(env)==scope
    assert plans.configuration(dict(env,MANUAL_SCOPE='drive_core'))is None
    assert plans.configuration(dict(env,GITHUB_EVENT_NAME='schedule'))is None


def test_environment_factory_composes_existing_readonly_ports_and_runner(monkeypatch):
    runtime,bridge,_,service,db,accounting,ai,parent,runner,scope,env=rig(monkeypatch)
    before=snapshot(runtime,bridge,service,db,parent);opened=[]
    settings=SimpleNamespace(spreadsheet_id=db.sid)
    monkeypatch.setattr('app.receipt_hosted.production_authority',lambda *_:SimpleNamespace(ledger=parent))
    def context(current,apply):
        assert current==env and apply is False;opened.append('context')
        return settings,runtime.owner.store,db,runtime.verify_source
    monkeypatch.setattr('app.receipt_confirmation_production.open_context',context)
    monkeypatch.setattr('app.receipt_purpose_owner.review_source_folder',lambda *_:'synthetic-existing-folder')
    monkeypatch.setattr('app.receipt_hosted_review.open_review',lambda *_:runtime.review)
    def services(_settings,native,verify,current,**kwargs):
        assert _settings is settings and native is runtime.owner.store and current==env
        assert set(kwargs)=={'read_pacer'};opened.append('services')
        return runtime.purpose_services
    monkeypatch.setattr('app.receipt_purpose_owner.open_services',services)
    def open_runner(current,current_db,*,apply):
        assert current is service and current_db is db and apply is False;opened.append('runner')
        return runner
    monkeypatch.setattr('app.receipt_pdf_posting.open_runner',open_runner)
    result=plans.run_from_environment(settings,env)
    assert result['found']==1 and result['posting_authority']is False
    assert opened==['context','services','runner']
    assert snapshot(runtime,bridge,service,db,parent)==before
    assert not db.writes and accounting.calls==ai.analyze_receipt.call_count==0


@pytest.mark.parametrize('fault',['STOP','parent','changed_between_reads'])
def test_stop_parent_change_or_changed_second_observation_still_denies(monkeypatch,fault):
    runtime,bridge,_,service,db,accounting,ai,parent,runner,scope,env=rig(monkeypatch)
    if fault=='STOP':
        value=deepcopy(runtime.owner.store.value);value['receipt_hosted_v1']['stopped']=True
        runtime.owner.store.save(value)
        scope['before_native_sha256']=sha256(runtime.owner.store.payload).hexdigest()
        env['GOOGLE_RECEIPT_OWNER_TOKEN_JSON']=json.dumps({plans.KEY:scope})
        runtime.writer.authority=ReviewOnlyReceiptAuthority(env,parent)
    elif fault=='parent':
        env['RECEIPT_REVIEW_ONLY_PARENT_SHA256']='f'*64
        runtime.writer.authority=ReviewOnlyReceiptAuthority(env,parent)
    else:
        original=candidate.complete;calls=[]
        def changed(*args,**kwargs):
            result=original(*args,**kwargs);calls.append(1)
            if len(calls)==2:result['plan']['digest']='f'*64
            return result
        monkeypatch.setattr(candidate,'complete',changed)
    before=snapshot(runtime,bridge,service,db,parent)
    with pytest.raises(StateError):plans.execute(runtime,runner,scope)
    assert snapshot(runtime,bridge,service,db,parent)==before
    assert not db.writes and accounting.calls==ai.analyze_receipt.call_count==0


@pytest.mark.parametrize('fault',['empty','duplicate','too_many','digest','extra','mixed'])
def test_malformed_or_mixed_selector_is_not_an_ordinary_receipt_run(fault):
    scope=dict(schema=plans.SCHEMA,native_file_id='synthetic-existing-native-file',
        before_native_sha256='a'*64,parent_sha256='b'*64,financial_sha256='c'*64,
        financial_metadata_sha256='d'*64,
        requests=[dict(request_id='00000000-0000-4000-8000-000000000001',plan_digest='e'*64)])
    info={plans.KEY:scope}
    if fault=='empty':scope['requests']=[]
    elif fault=='duplicate':scope['requests']*=2
    elif fault=='too_many':scope['requests']*=4
    elif fault=='digest':scope['requests'][0]['plan_digest']='not-a-digest'
    elif fault=='extra':scope['apply']=True
    else:info['review_validation_reconciliation']={}
    with pytest.raises(StateError):plans.configuration(dict(GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(info)))


def test_cli_cannot_combine_the_readonly_plan_with_another_source_or_apply(monkeypatch):
    from app import production_flow as flow
    scope=dict(schema=plans.SCHEMA,native_file_id='synthetic-existing-native-file',
        before_native_sha256='a'*64,parent_sha256='b'*64,financial_sha256='c'*64,
        financial_metadata_sha256='d'*64,
        requests=[dict(request_id='00000000-0000-4000-8000-000000000001',plan_digest='e'*64)])
    monkeypatch.setenv('GOOGLE_RECEIPT_OWNER_TOKEN_JSON',json.dumps({plans.KEY:scope}))
    monkeypatch.setenv('MANUAL_SCOPE','drive_receipts')
    args=dict(scope='drive_receipts',mode='preview',bank_apply=False,amazon_target='',
        receipt_manifest='',receipt_store='',projection_bootstrap=False)
    flow.validate_scope(SimpleNamespace(**args))
    for key,value in [('scope','all'),('mode','apply'),('bank_apply',True),
            ('receipt_manifest','synthetic-other-operation')]:
        with pytest.raises(StateError):flow.validate_scope(SimpleNamespace(**dict(args,**{key:value})))
