"""Same Google owner + actual Script receiver, synthetic native subsystems."""
from copy import deepcopy
from hashlib import sha256
import json
from unittest.mock import Mock

import pytest

from app.drive_run_state import StateError
from app.receipt_hosted import KEY
from app.receipt_purpose_owner import NativePurposeServices, make_pdf_case
from app import receipt_review_purposes as p
from test_receipt_hosted_connection import native, ScriptReview
from test_receipt_hosted import restored, RAW, SID


def rig(monkeypatch, kind='correction'):
    runtime,transport,ai,_,accounting,args,parent=native(monkeypatch,apply=False)
    port=ScriptReview(http_ports=True);port.state['ui_width']=112
    if kind=='correction':
        from test_daily_corrections import setup
        store,reader,_,db,service=setup()
        entry=p.make_correction_case(service,'a')
        services=NativePurposeServices(corrections=service)
        before=lambda:deepcopy((store.data,reader.rows,db.calls))
    elif kind=='medical':
        from app.receipt_confirmation import ReceiptConfirmation
        from test_receipt_confirmation import DB
        db=DB();service=ReceiptConfirmation(runtime.owner.store,db,Mock(side_effect=lambda source,folder:dict(version=source['version'])))
        source=dict(source_id=SID,version='1',sha256=sha256(RAW).hexdigest(),mime_type='image/png')
        service.observe_medical(source,'synthetic-folder')
        entry=p.make_medical_case(service,next(iter(service.items)))
        services=NativePurposeServices(medical=service)
        before=lambda:deepcopy((service.items,db.rows,db.writes))
    else:
        from test_amazon_money_review import exception
        store,db,_,record,service=exception()
        entry=p.make_money_case(service,record.money_id,{'保留':dict(action='hold',related_id='',expense_ids=[])})
        services=NativePurposeServices(money=service)
        before=lambda:deepcopy((store.data,db.rows,db.calls))
    runtime.review=port;runtime.legacy_migration=True;runtime.purpose_services=services
    args.update(review=port,legacy_migration=True,purpose_services=services)
    return runtime,transport,ai,port,accounting,args,parent,entry,service,before


def register(port, entry, values=None):
    row=next(r for r in port.state['ui'] if r[0]==entry['case_id'])
    row[8]='register:'+entry['request_id']
    for name,value in (values or {}).items():row[p.COLUMNS[name]]=value
    port.call(dict(action='register',request_id=entry['request_id']))
    return entry['request_id']


def manual_rig(monkeypatch, classification='unknown'):
    from test_receipt_legacy_posting import setup_legacy
    from app import receipt_legacy_posting as legacy
    from app.receipt_review_migration import prepare_manual
    from app.receipt_reimport_production import target_snapshot
    runtime,transport,ai,_,db,args,parent,case=setup_legacy(monkeypatch,apply=False,installed=False)
    case=deepcopy(case);case.update(state='hold',reasons=['saved_item_candidates_missing','saved_analysis_and_source_binding_missing'],entry=None,row=None)
    case['evidence']['analysis']=None;case['evidence']['candidate_rows']=[]
    case['evidence']['current_source']['classification']=classification
    case['evidence']['current_source']['sha256']=sha256(RAW).hexdigest()
    case['evidence_digest']=p.digest(case['evidence'])
    before=target_snapshot(legacy.planner(legacy.ConfirmationView(db,db)).tables(),case['evidence']['current_source']['source_id'])
    db.categories=lambda:[['食費','食品'],['医療・保険','病院']]
    entry=prepare_manual(case,before,db.categories(),ownership=[])
    port=ScriptReview(http_ports=True);port.state['ui_width']=112
    service=dict(db=db,readers=db,verify=Mock(side_effect=lambda source:dict(version=source['version'])),owner_check=Mock(return_value=True))
    services=NativePurposeServices(legacy=service)
    runtime.review=port;runtime.legacy_migration=True;runtime.purpose_services=services;runtime.pdf_owner_check=lambda _:True
    args.update(review=port,legacy_migration=True,purpose_services=services,pdf_owner_check=runtime.pdf_owner_check)
    return runtime,transport,ai,port,db,args,parent,entry,service,case


def manual_register(port,entry,*,kind='一般（非医療）',category=('食費','食品')):
    row=port.state['ui'][0]
    row[9:18]=['Product A',1.5,500,*category,'商品','指定なし','採用',False]
    row[18:27]=['Product B',1,868,*category,'商品','指定なし','採用',False]
    return register(port,entry,dict(kind=kind,date='2026-01-03',merchant='Owner corrected shop',amount=1368,payment='現金'))


def review_only_plan(runtime,entry):
    plan=dict(schema='receipt-hosted-review-only-plan-v1',entries=[deepcopy(entry)])
    plan['digest']=p.digest(plan['entries'])
    whole=deepcopy(runtime.owner.store.value);whole[KEY]['review_only_plan']=plan
    runtime.owner.store.save(whole)
    return plan


def test_explicit_plan_stages_once_and_existing_pending_worker_returns_manual_result(monkeypatch):
    runtime,transport,ai,port,db,args,_,entry,_,_=manual_rig(monkeypatch)
    initial=deepcopy(db.rows);plan=review_only_plan(runtime,entry)
    assert runtime.process_pending()==0 and runtime.last_staged_count==1
    state=deepcopy(runtime.owner.store.value)
    assert restored(runtime,transport,args).process_pending()==0
    assert runtime.owner.store.value==state and len(port.state['cases'])==2
    rid=manual_register(port,entry)
    assert restored(runtime,transport,args).process_pending()==1
    assert port.read(rid)['row'][7]=='検証済み・未記帳'
    assert runtime.owner.store.value[KEY]['review_only_plan']==plan
    assert restored(runtime,transport,args).process_pending()==0 and len(port.state['cases'])==2
    assert db.rows==initial and db.calls==ai.analyze_receipt.call_count==0


def test_two_case_plan_preserves_both_sources_and_histories_without_reminting(monkeypatch):
    from app.receipt_review_migration import prepare_manual
    from app.receipt_reimport_production import target_snapshot
    from app import receipt_legacy_posting as legacy
    runtime,transport,ai,port,db,args,_,first,_,case=manual_rig(monkeypatch)
    second=deepcopy(case);sid='synthetic-second-legacy';iid='receipt:'+sid
    second['legacy_id']=iid
    e=second['evidence'];e['current_source'].update(source_id=sid,sha256=sha256(b'second original').hexdigest())
    e['review_row'][0]=iid;e['import_rows'][0][0]=iid;e['import_rows'][0][3]=sid
    second['evidence_digest']=p.digest(e)
    imported=e['import_rows'][0]
    db.rows['レシート'].append(['R-'+sid,imported[4],imported[5],imported[6],imported[7],
        'https://drive.google.com/file/d/'+sid+'/view','要確認','old-time',imported[11]])
    db.rows['取込データ'].append(deepcopy(imported));db.rows['要確認'].append(deepcopy(e['review_row'])+['']*5)
    before=target_snapshot(legacy.planner(legacy.ConfirmationView(db,db)).tables(),sid)
    entry=prepare_manual(second,before,db.categories(),ownership=[])
    plan=review_only_plan(runtime,first);plan['entries'].append(entry);plan['digest']=p.digest(plan['entries'])
    whole=deepcopy(runtime.owner.store.value);whole[KEY]['review_only_plan']=deepcopy(plan);runtime.owner.store.save(whole)
    initial=deepcopy(db.rows)
    assert runtime.process_pending()==0 and runtime.last_staged_count==2
    assert {r[0] for r in port.state['ui']}=={first['case_id'],entry['case_id']} and len(port.state['cases'])==3
    assert {r['native_ref']['key'] for r in runtime.owner.read()['requests'].values()}=={case['legacy_id'],iid}
    assert runtime.owner.read()['review_only_plan']==plan
    assert restored(runtime,transport,args).process_pending()==0 and len(port.state['cases'])==3
    assert db.rows==initial and db.calls==ai.analyze_receipt.call_count==0


def bootstrap_rig(monkeypatch):
    from types import SimpleNamespace
    from app import receipt_hosted as h,receipt_confirmation_production as preflight,receipt_hosted_review as review,receipt_purpose_owner as purposes
    runtime,transport,ai,port,db,args,parent,entry,service,_=manual_rig(monkeypatch)
    plan=review_only_plan(runtime,entry)
    whole=deepcopy(runtime.owner.store.value);whole.pop(KEY)
    whole['manifest']['owner_email']='owner@synthetic.invalid'
    from app.receipt_reimport_production import digest as manifest_digest
    runtime.owner.store.expected_digest=manifest_digest(whole['manifest'])
    runtime.owner.store.save(whole)
    transport.binding=SimpleNamespace(file_id='synthetic-native-state')
    port.bootstrap_transport=transport
    port.state['config']=dict(owner_email=whole['manifest']['owner_email'])
    settings=SimpleNamespace(spreadsheet_id='synthetic-sheet',receipt_drive_folder_id='synthetic-folder')
    env=dict(GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(dict(review_only_plan=plan)))
    monkeypatch.setattr(h,'production_authority',lambda *a:runtime.writer.authority)
    monkeypatch.setattr(preflight,'open_context',lambda *a,**kw:(settings,runtime.owner.store,db,Mock()))
    monkeypatch.setattr(review,'open_review',lambda *a:port)
    monkeypatch.setattr(purposes,'open_services',lambda *a:runtime.purpose_services)
    pdf=Mock(return_value=True);monkeypatch.setattr(h,'pdf_source_unowned',pdf)
    return runtime,transport,ai,port,db,args,parent,entry,service,settings,env,pdf


def test_initial_namespace_is_installed_by_existing_cloud_parent_once_without_resetting_native_history(monkeypatch):
    from app.receipt_hosted import ensure_review_namespace
    runtime,transport,ai,port,db,args,_,entry,_,settings,env,_=bootstrap_rig(monkeypatch)
    before=deepcopy(runtime.owner.store.value);rows=deepcopy(db.rows);writes=transport.writes
    assert ensure_review_namespace(settings,env) is True
    assert transport.writes==writes+1 and {k:v for k,v in runtime.owner.store.value.items() if k!=KEY}==before
    assert runtime.owner.read()['financial_write_enabled'] is False and not runtime.owner.read()['requests']
    assert not port.state.get('ui') and db.rows==rows and db.calls==ai.analyze_receipt.call_count==0
    writes=transport.writes
    assert ensure_review_namespace(settings,env) is False and transport.writes==writes
    assert restored(runtime,transport,args).process_pending()==0 and len(port.state['ui'])==1
    assert db.rows==rows and db.calls==ai.analyze_receipt.call_count==0


@pytest.mark.parametrize('change',['parent','runner','workflow','stale_sha','source','pdf_owner','pending_ui','old_unknown','existing_empty_namespace','existing_stop'])
def test_initial_namespace_never_resets_unknown_state_or_bypasses_existing_authority(monkeypatch,change):
    from app.receipt_hosted import ensure_review_namespace
    runtime,transport,ai,port,db,_,_,_,service,settings,env,pdf=bootstrap_rig(monkeypatch)
    if change=='parent':runtime.writer.authority.env['RECEIPT_PARENT_ATTEMPT']='revoked'
    if change=='runner':runtime.writer.authority.env['RUNNER_ENVIRONMENT']='self-hosted'
    if change=='workflow':runtime.writer.authority.env['WORKFLOW_REF']='another-workflow'
    if change=='stale_sha':runtime.writer.authority.env['KAKEIBO_VALIDATED_MAIN_SHA']='c'*40
    if change=='source':service['verify'].side_effect=lambda _:dict(version='8')
    if change=='pdf_owner':pdf.return_value=False
    if change=='pending_ui':port.pending=Mock(return_value=['unreconciled-old-request'])
    if change=='old_unknown':next(iter(runtime.owner.store.value['records'].values()))['phase']='requested'
    if change in {'existing_empty_namespace','existing_stop'}:
        runtime.owner.store.value[KEY]=dict(schema=KEY,enabled=True,financial_write_enabled=False,records={},requests={},stopped=change=='existing_stop')
    before=deepcopy(runtime.owner.store.value);writes=transport.writes
    with pytest.raises(StateError):ensure_review_namespace(settings,env)
    assert runtime.owner.store.value==before and transport.writes==writes and not port.state.get('ui')
    assert db.calls==ai.analyze_receipt.call_count==0


def test_initial_namespace_unknown_write_stays_behind_the_original_parent_fence(monkeypatch):
    from app.receipt_hosted import ensure_review_namespace
    runtime,transport,ai,_,db,_,parent,_,_,settings,env,_=bootstrap_rig(monkeypatch)
    transport.fail_before=True;writes=transport.writes
    with pytest.raises(StateError):ensure_review_namespace(settings,env)
    assert transport.writes==writes+1 and KEY not in runtime.owner.store.value
    parent.fail('receipts')  # Existing outer production runner, no new recovery path.
    with pytest.raises(StateError):ensure_review_namespace(settings,env)
    assert transport.writes==writes+1 and db.calls==ai.analyze_receipt.call_count==0


def test_existing_google_credential_refresh_never_transmits_private_review_plan():
    from types import SimpleNamespace
    from google.oauth2.credentials import Credentials
    calls=[]
    info=dict(client_id='synthetic-client',client_secret='synthetic-secret',refresh_token='synthetic-refresh',
        token_uri='https://oauth2.googleapis.com/token',scopes=['https://www.googleapis.com/auth/drive.readonly'],
        review_only_plan=dict(private_case='synthetic-PRIVATE-case',owner_note='synthetic-PRIVATE-note'))
    credentials=Credentials.from_authorized_user_info(info)
    def request(url,method,body,headers,**kwargs):
        assert url=='https://oauth2.googleapis.com/token' and method=='POST'
        calls.append(body.decode() if isinstance(body,bytes) else body)
        return SimpleNamespace(status=200,headers={},data=json.dumps(dict(access_token='synthetic-access',expires_in=3600,token_type='Bearer')).encode())
    credentials.refresh(request)
    assert len(calls)==1 and 'synthetic-refresh' in calls[0]
    assert 'review_only_plan' not in calls[0] and 'PRIVATE' not in calls[0]


@pytest.mark.parametrize('change',['digest','schema','empty','duplicate','bad_source','financial_flag','financial_factory','stopped','intake_unknown'])
def test_review_only_plan_does_not_reset_fences_or_grant_financial_authority(monkeypatch,change):
    runtime,transport,ai,port,db,args,_,entry,_,_=manual_rig(monkeypatch)
    plan=review_only_plan(runtime,entry);whole=deepcopy(runtime.owner.store.value)
    if change=='digest':whole[KEY]['review_only_plan']['digest']='f'*64
    if change=='schema':whole[KEY]['review_only_plan']['schema']='other'
    if change=='empty':whole[KEY]['review_only_plan']['entries']=[]
    if change=='duplicate':whole[KEY]['review_only_plan']['entries']*=2
    if change=='bad_source':whole[KEY]['review_only_plan']['entries'][0]['source']['version']='8'
    if change=='financial_flag':whole[KEY]['financial_write_enabled']=True
    if change=='financial_factory':runtime.owner.financial_apply=True
    if change=='stopped':whole[KEY]['stopped']=True
    if change in {'empty','duplicate','bad_source'}:
        whole[KEY]['review_only_plan']['digest']=p.digest(whole[KEY]['review_only_plan']['entries'])
    runtime.owner.store.save(whole)
    if change=='intake_unknown':
        original=port.intake
        def lost(*a):original(*a);raise TimeoutError()
        port.intake=lost
        with pytest.raises(TimeoutError):runtime.process_pending()
        before=deepcopy(runtime.owner.store.value)
        with pytest.raises(StateError,match='unknown_no_retry'):restored(runtime,transport,args).process_pending()
        assert runtime.owner.store.value==before
    else:
        with pytest.raises(StateError):runtime.process_pending()
        assert not port.state.get('ui')
    assert db.calls==ai.analyze_receipt.call_count==0


def test_review_only_receipt_preflight_and_real_source_skip_legacy_ai_and_finance(monkeypatch,tmp_path):
    from types import SimpleNamespace
    from app import receipt_confirmation_production as preflight,production_source as source,receipt_hosted
    runtime,_,ai,port,db,_,_,entry,_,_=manual_rig(monkeypatch)
    review_only_plan(runtime,entry);before=deepcopy((runtime.owner.store.value,db.rows))
    settings=SimpleNamespace(spreadsheet_id='synthetic-sheet',validate=Mock())
    path=tmp_path/'existing-scan-plan.json'
    env=dict(RECEIPT_SCAN_PLAN=str(path),RECEIPT_HOSTED_REVIEW_BINDING='existing-owner-binding')
    monkeypatch.setattr(preflight,'open_context',lambda *a:(settings,runtime.owner.store,db,Mock()))
    monkeypatch.setattr(preflight,'ReceiptConfirmation',Mock(side_effect=AssertionError('legacy writer/render')))
    result=preflight.execute(env,True)
    assert result['written']==0 and json.loads(path.read_bytes())==dict(sources=[],multipage_sources=[],hosted_receipts=True,review_only=True)
    assert (runtime.owner.store.value,db.rows)==before
    monkeypatch.setenv('RECEIPT_CONFIRMATION_BINDING','existing-bound-receipt-store')
    for key,value in env.items():monkeypatch.setenv(key,value)
    monkeypatch.setattr(source,'SheetsDB',Mock(return_value=SimpleNamespace(sid='synthetic-sheet',svc=Mock())))
    monkeypatch.setattr(source,'read_only_sheets_service',Mock(return_value=object()))
    monkeypatch.setattr(source,'make_receipt_pipeline',Mock(side_effect=AssertionError('AI factory')))
    monkeypatch.setattr(source,'process_inbox',Mock(side_effect=AssertionError('new original scan')))
    def opened(settings,pipeline,sources,env):
        assert pipeline.ai is None and pipeline._gemini_factory is None and sources==[]
        with pytest.raises(StateError):pipeline.db.append_raw('支出明細',[['forbidden']])
        return runtime
    monkeypatch.setattr(receipt_hosted,'open_pipeline',opened)
    result=source.receipts(settings,apply=True)
    assert result['needs_review']==1 and result['review']==result['written']==0
    manual_register(port,entry)
    result=source.receipts(settings,apply=True)
    assert result['review']==1 and result['written']==0
    assert db.rows==before[1] and db.calls==ai.analyze_receipt.call_count==0
    # A changed marker cannot return the owner-approved review-only namespace
    # to the ordinary AI/intake path.
    payload=json.loads(path.read_bytes());payload['review_only']=False
    path.write_text(json.dumps(payload))
    monkeypatch.setattr(source,'make_receipt_pipeline',lambda *a:SimpleNamespace())
    with pytest.raises(Exception):source.receipts(settings,apply=True)
    assert db.rows==before[1] and db.calls==ai.analyze_receipt.call_count==0


@pytest.mark.parametrize('change',['no_temp_plan','no_binding','unknown'])
def test_review_only_preflight_never_falls_back_to_legacy_writers(monkeypatch,tmp_path,change):
    from types import SimpleNamespace
    from app import receipt_confirmation_production as preflight
    runtime,_,ai,_,db,_,_,entry,_,_=manual_rig(monkeypatch)
    review_only_plan(runtime,entry)
    if change=='unknown':runtime.owner.store.value[KEY]['stopped']=True
    path=tmp_path/'existing-scan-plan.json';env=dict(RECEIPT_SCAN_PLAN=str(path),RECEIPT_HOSTED_REVIEW_BINDING='existing-bound-owner')
    if change=='no_temp_plan':env.pop('RECEIPT_SCAN_PLAN')
    if change=='no_binding':env.pop('RECEIPT_HOSTED_REVIEW_BINDING')
    monkeypatch.setattr(preflight,'open_context',lambda *a:(SimpleNamespace(),runtime.owner.store,db,Mock()))
    monkeypatch.setattr(preflight,'ReceiptConfirmation',Mock(side_effect=AssertionError('legacy fallback')))
    with pytest.raises(StateError):preflight.execute(env,True)
    assert not path.exists() and db.calls==ai.analyze_receipt.call_count==0


@pytest.mark.parametrize('classification,kind,category',[
    ('normal','一般（非医療）',('食費','食品')),('unknown','一般（非医療）',('食費','食品')),
    ('sensitive_unknown','医療',('医療・保険','病院')),('medical','医療',('医療・保険','病院'))])
def test_missing_candidates_blank_manual_one_registration_uses_native_plan_without_ai_or_finance(monkeypatch,classification,kind,category):
    from app.receipt_legacy_posting import manual_plan
    runtime,transport,ai,port,db,args,_,entry,_,case=manual_rig(monkeypatch,classification)
    initial=deepcopy(db.rows);evidence=deepcopy(case['evidence'])
    assert all(p.make_row(entry)[9+n*9:14+n*9]==['']*5 for n in range(8))
    runtime.stage_native(entry)
    rid=manual_register(port,entry,kind=kind,category=category)
    frozen=deepcopy(port.read(rid));snapshot=json.loads(frozen['row'][5])
    validation=manual_plan(entry,p.validate_snapshot(snapshot,entry),db,db)
    assert validation['historical_analysis_hash']==case['evidence']['import_rows'][0][10]
    assert validation['manual_snapshot_digest']!=validation['historical_analysis_hash']
    assert validation['parsed']['date']=='2026-01-03' and validation['parsed']['merchant']=='Owner corrected shop'
    expenses=[r for title,r in validation['native_plan'] if title=='支出明細']
    assert [r[3:5] for r in expenses]==[['Product A',500],['Product B',868]]
    result=restored(runtime,transport,args).register(rid)
    assert result['state']=='検証済み・未記帳' and result['financial_write_count']==0
    assert json.loads(port.read(rid)['row'][8])==result and port.read(rid)['row'][:7]==frozen['row'][:7]
    assert db.rows==initial and db.calls==ai.analyze_receipt.call_count==0 and case['evidence']==evidence
    assert json.loads(entry['native_snapshot_json'])['evidence']==evidence
    with pytest.raises(StateError):restored(runtime,transport,args).register(rid)


@pytest.mark.parametrize('change',['blank','total','category','quantity','adjustment','unknown_kind','medical_to_general','medical_category'])
def test_manual_invalid_input_preserves_draft_and_history_without_posting(monkeypatch,change):
    classification='medical' if change=='medical_to_general' else 'unknown'
    runtime,transport,ai,port,db,args,_,entry,_,_=manual_rig(monkeypatch,classification)
    before=deepcopy(db.rows);runtime.stage_native(entry)
    row=port.state['ui'][0]
    if change=='blank':rid=register(port,entry,dict(kind='一般（非医療）'))
    else:
        # Edit before freezing the single registration event.
        row[9:18]=['Product A',1,500,'食費','食品','商品','指定なし','採用',False]
        row[18:27]=['Product B',1,868,'食費','食品','商品','指定なし','採用',False]
        if change=='total':row[20]=867
        if change=='category':row[12]='不存在'
        if change=='quantity':row[10]=0
        if change=='adjustment':row[9]='差額調整'
        rid=register(port,entry,dict(kind='判断不可' if change=='unknown_kind' else '医療' if change=='medical_category' else '一般（非医療）'))
    frozen=deepcopy(port.read(rid)['row'][:7]);live=deepcopy(port.state['ui'][0][9:81])
    result=runtime.register(rid)
    assert result['state']=='保留' and result['financial_write_count']==0
    assert port.read(rid)['row'][:7]==frozen and port.state['ui'][0][9:81]==live
    assert len(port.state['cases'])==3 and port.state['ui'][0][8].startswith('ready:')
    assert db.rows==before and db.calls==ai.analyze_receipt.call_count==0


@pytest.mark.parametrize('change',['revision','old_judgment','old_import','owner_unknown','pdf_unknown','state_unknown'])
def test_manual_fresh_original_ledger_and_unknown_fences_are_independent(monkeypatch,change):
    runtime,transport,ai,port,db,args,_,entry,service,_=manual_rig(monkeypatch)
    runtime.stage_native(entry);rid=manual_register(port,entry);before=deepcopy(db.rows)
    if change=='revision':service['verify'].side_effect=lambda _:dict(version='8')
    if change=='old_judgment':db.rows['要確認'][1][11]='保留'
    if change=='old_import':db.rows['取込データ'][1][10]='b'*64
    if change=='owner_unknown':service['owner_check'].return_value=False
    if change=='pdf_unknown':runtime.pdf_owner_check=lambda _:False
    if change=='state_unknown':service['owner_check'].side_effect=StateError('synthetic_state_unknown')
    if change in {'owner_unknown','pdf_unknown','state_unknown'}:
        with pytest.raises(StateError):runtime.register(rid)
        assert json.loads(port.read(rid)['row'][8])['financial_write_count'] is None
        with pytest.raises(StateError,match='unknown_no_retry'):restored(runtime,transport,args)
    else:
        result=runtime.register(rid)
        assert result['state']=='保留' and result['financial_write_count']==0 and len(port.state['cases'])==2
    assert db.calls==ai.analyze_receipt.call_count==0


def test_manual_actual_script_decoder_matches_python_and_rejects_cross_case_edit(monkeypatch):
    from test_receipt_hosted_connection import script
    runtime,_,_,port,_,_,_,entry,_,_=manual_rig(monkeypatch)
    runtime.stage_native(entry);rid=manual_register(port,entry)
    snapshot=json.loads(port.read(rid)['row'][5]);row=deepcopy(port.state['ui'][0])
    actual=script([dict(action='snapshot',row=row,entry=entry)])
    assert actual['errors']==[] and actual['outputs'][0]==snapshot==p.snapshot_from_row(row,entry)
    row[81]='wrong-case'
    assert script([dict(action='snapshot',row=row,entry=entry)])['errors']==['review_purpose_row_binding_invalid']


def test_manual_registration_rejects_stable_but_new_original_version_before_snapshot_write(monkeypatch):
    from test_receipt_hosted_connection import script
    runtime,_,ai,port,db,_,_,entry,_,_=manual_rig(monkeypatch)
    runtime.stage_native(entry)
    row=port.state['ui'][0];row[8]='register:'+entry['request_id']
    before=deepcopy(port.state)
    response=script([dict(action='register',request_id=entry['request_id'])],**port.state,
                    drive_current_version='8',drive_bytes=list(RAW),http_ports=True)
    assert response['errors']==['review_source_mismatch'] and response['writes']==0
    assert response['requests']==before['requests'] and response['ui']==before['ui']
    assert db.calls==ai.analyze_receipt.call_count==0


def test_manual_exclusions_gaps_external_tax_and_discount_use_existing_item_allocation(monkeypatch):
    from app.receipt_legacy_posting import manual_plan
    runtime,_,ai,port,db,_,_,entry,_,_=manual_rig(monkeypatch)
    runtime.stage_native(entry);row=port.state['ui'][0]
    row[9:18]=['Product A',1,1200,'食費','食品','商品','指定なし','採用',False]
    row[18:27]=['Excluded draft',1,999,'食費','食品','商品','指定なし','除外',False]
    row[27:36]=['外税',1,200,'食費','食品','外税','商品1','採用',False]
    row[36:45]=['値引き',1,-32,'食費','食品','値引き','商品1','採用',False]
    rid=register(port,entry,dict(kind='一般（非医療）'))
    inputs=p.validate_snapshot(json.loads(port.read(rid)['row'][5]),entry)
    plan=manual_plan(entry,inputs,db,db)
    assert [i['amount'] for i in plan['parsed']['items']]==[1200,200,-32]
    assert 'Excluded draft' in inputs['items'] and len(inputs['items'])==72
    assert runtime.register(rid)['state']=='検証済み・未記帳' and db.calls==ai.analyze_receipt.call_count==0


def test_manual_existing_payment_duplicate_is_held_without_nonce_rearm_or_additional_expense(monkeypatch):
    runtime,transport,ai,port,db,args,parent,entry,_,_=manual_rig(monkeypatch)
    runtime.stage_native(entry)
    expense=deepcopy(db.rows['支出明細'][1]);expense[0]='synthetic-paypay-existing'
    expense[1]='2026-01-03';expense[4]=1368;expense[9]='';expense[10]='paypay:synthetic-payment'
    db.rows['支出明細'].append(expense);before=deepcopy(db.rows);parent_before=deepcopy(parent.value)
    rid=manual_register(port,entry);frozen=deepcopy(port.read(rid)['row'][:7])
    result=runtime.register(rid)
    assert result['state']=='保留' and result['issues']==['existing_receipt_duplicate'] and result['financial_write_count']==0
    assert port.read(rid)['row'][:7]==frozen and len(port.state['cases'])==2
    assert port.state['ui'][0][8]=='register:'+rid
    assert db.rows==before and db.calls==ai.analyze_receipt.call_count==0 and parent.value==parent_before
    with pytest.raises(StateError):restored(runtime,transport,args).register(rid)


def eight_product_tax_draft(monkeypatch):
    result=manual_rig(monkeypatch)
    runtime,_,_,port,_,_,_,entry,_,_=result
    runtime.stage_native(entry)
    row=port.state['ui'][0]
    for n in range(8):
        row[9+n*9:18+n*9]=[f'Synthetic product {n+1}',1,125,'食費','食品','商品','指定なし','採用',False]
    row[7]='原本の外税：税抜1000円／税率8%／税額80円／税込1080円。'
    row[96]='税別'
    return result,row


@pytest.mark.parametrize('rate,tax',[(8,80),(10,100)])
def test_eight_products_and_explicit_printed_tax_use_one_frozen_request_without_finance(monkeypatch,rate,tax):
    from app.receipt_legacy_posting import manual_plan
    (runtime,transport,ai,port,db,args,parent,entry,_,case),row=eight_product_tax_draft(monkeypatch)
    before=deepcopy((db.rows,parent.value,case['evidence']))
    row[11]=128  # Fractional tax rounds down; line amounts are not allocated.
    row[7]=f'原本の外税：税抜1003円／税率{rate}%／税額{tax}円／税込{1003+tax}円。'
    rid=register(port,entry,dict(kind='一般（非医療）',amount=1003+tax))
    frozen=deepcopy(port.read(rid)['row'][:7])
    inputs=p.validate_snapshot(json.loads(frozen[5]),entry)
    plan=manual_plan(entry,inputs,db,db)
    assert [i['amount'] for i in plan['parsed']['items']]==[128]+[125]*7+[tax]
    assert len([r for title,r in plan['native_plan'] if title=='支出明細'])==9
    result=restored(runtime,transport,args).register(rid)
    assert result['state']=='検証済み・未記帳' and result['financial_write_count']==0 and result['posting_authority'] is False
    assert port.read(rid)['row'][:7]==frozen and port.state['ui'][0][7]==inputs['note']
    assert (db.rows,parent.value,case['evidence'])==before and db.calls==ai.analyze_receipt.call_count==0
    with pytest.raises(StateError):restored(runtime,transport,args).register(rid)


@pytest.mark.parametrize('change',['missing','malformed','duplicate','net','tax','gross','rate','mixed',
    'explicit_tax','discount','excluded','inclusive','medical','unknown','total','target'])
def test_printed_tax_overflow_never_guesses_allocates_or_double_counts(monkeypatch,change):
    (runtime,_,ai,port,db,_,_,entry,_,_),row=eight_product_tax_draft(monkeypatch)
    if change=='missing':row[7]='原本の税額を未確認'
    elif change=='malformed':row[7]=row[7].replace('80円','80.0円')
    elif change=='duplicate':row[7]+=row[7]
    elif change=='net':row[7]=row[7].replace('1000円','999円')
    elif change=='tax':row[7]=row[7].replace('80円／','79円／')
    elif change=='gross':row[7]=row[7].replace('1080円','1081円')
    elif change=='rate':row[7]=row[7].replace('8%','5%')
    elif change=='mixed':row[12:14]=['医療・保険','病院']
    elif change=='explicit_tax':row[14]='外税'
    elif change=='discount':row[14]='値引き';row[11]=-125
    elif change=='excluded':row[16]='除外'
    elif change=='inclusive':row[96]='税込'
    elif change=='target':row[15]='商品2'
    before=deepcopy(db.rows)
    rid=register(port,entry,dict(kind='医療' if change=='medical' else '判断不可' if change=='unknown' else '一般（非医療）',
        amount=1081 if change=='total' else 1080))
    result=runtime.register(rid)
    assert result['state']=='保留' and result['financial_write_count']==0
    assert db.rows==before and db.calls==ai.analyze_receipt.call_count==0


@pytest.mark.parametrize('change',['revision','old_judgment','owner_unknown','review_link','recommendation','old_guard_result'])
def test_printed_tax_does_not_replace_fresh_source_old_judgment_or_owner_guards(monkeypatch,change):
    (runtime,transport,ai,port,db,args,parent,entry,service,_),row=eight_product_tax_draft(monkeypatch)
    rid=register(port,entry,dict(kind='一般（非医療）',amount=1080))
    if change=='revision':service['verify'].side_effect=lambda _:dict(version='8')
    elif change=='old_judgment':db.rows['要確認'][1][11]='保留'
    elif change in {'review_link','recommendation','old_guard_result'}:
        # A restored CORE refresh/guard can legitimately change generated old
        # display cells. That still cannot silently replace the frozen proof.
        db.rows['要確認'][1][{'review_link':7,'recommendation':9,'old_guard_result':16}[change]]='Synthetic regenerated display'
    else:service['owner_check'].return_value=False
    before=deepcopy(db.rows)
    parent_before=deepcopy(parent.value)
    if change=='owner_unknown':
        with pytest.raises(StateError):runtime.register(rid)
        with pytest.raises(StateError,match='unknown_no_retry'):restored(runtime,transport,args)
    else:assert runtime.register(rid)['state']=='保留'
    assert db.rows==before and db.calls==ai.analyze_receipt.call_count==0
    assert parent.value==parent_before


@pytest.mark.parametrize('change',['candidate','analysis','wrong_source','missing_version','ledger_expense','owner','judgment','permanent_hold'])
def test_manual_preparation_never_remints_ambiguous_evidence_or_existing_ownership(monkeypatch,change):
    from app.receipt_review_migration import prepare_manual
    runtime,_,_,_,db,_,_,entry,_,case=manual_rig(monkeypatch)
    proof=json.loads(entry['native_snapshot_json']);before=proof['before'];ownership=[]
    if change=='candidate':case['evidence']['candidate_rows']=[['still exists']]
    if change=='analysis':case['evidence']['analysis']={'parsed':{}}
    if change=='wrong_source':case['evidence']['current_source']['source_id']='another-source'
    if change=='missing_version':case['evidence']['current_source']['version']=''
    if change=='ledger_expense':before['expense_rows']=[['existing-expense']]
    if change=='owner':ownership=[dict(source=entry['source'],state='UNKNOWN')]
    if change=='judgment':before['review_rows'][0][11]='保留'
    if change=='permanent_hold':case['reasons'].append('permanent_fence')
    case['evidence_digest']=p.digest(case['evidence'])
    with pytest.raises((StateError,ValueError)):prepare_manual(case,before,db.categories(),ownership=ownership)


@pytest.mark.parametrize('kind',['correction','medical','money'])
def test_native_one_registration_reuses_existing_owner_validator_and_same_result_without_writes(monkeypatch,kind):
    runtime,transport,ai,port,accounting,args,_,entry,service,before=rig(monkeypatch,kind)
    initial=before()
    runtime.stage_native(entry)
    staged=restored(runtime,transport,args).owner.read()['requests'][entry['request_id']]
    assert staged['state']=='draft' and staged['native_ref']==entry['native_ref']
    values=({'amount':120} if kind=='correction' else {'action':'保留'} if kind=='money' else
        dict(date='2026-01-02',merchant='Synthetic clinic',amount=100,category='医療・保険｜病院',payment='現金'))
    rid=register(port,entry,values)
    result=restored(runtime,transport,args).register(rid)
    assert result['state']=='検証済み・未記帳' and result['purpose']==entry['purpose'] and result['financial_write_count']==0
    assert json.loads(port.read(rid)['row'][8])==result
    assert before()==initial and accounting.calls==ai.analyze_receipt.call_count==0
    final=restored(runtime,transport,args)
    assert final.owner.read()['requests'][rid]['state']=='complete'
    with pytest.raises(StateError,match='registration_binding'):final.register(rid)
    assert accounting.calls==0


@pytest.mark.parametrize('operation',['intake','claim','finish'])
def test_unknown_native_transport_keeps_google_fence_and_never_retries(monkeypatch,operation):
    runtime,transport,ai,port,accounting,args,_,entry,_,before=rig(monkeypatch)
    initial=before()
    original=getattr(port,operation)
    def lost(*a,**kw):
        original(*a,**kw)
        raise TimeoutError('synthetic lost response')
    if operation=='intake':
        setattr(port,operation,lost)
        with pytest.raises(TimeoutError):runtime.stage_native(entry)
    else:
        runtime.stage_native(entry);rid=register(port,entry,dict(amount=120))
        setattr(port,operation,lost)
        with pytest.raises(TimeoutError):runtime.register(rid)
    with pytest.raises(StateError,match='unknown_no_retry'):restored(runtime,transport,args)
    assert before()==initial and accounting.calls==ai.analyze_receipt.call_count==0


def test_native_schema_upgrade_denial_precedes_google_reservation(monkeypatch):
    runtime,_,_,port,_,_,_,entry,_,_=rig(monkeypatch)
    port.state['ui_width']=98
    before=deepcopy(runtime.owner.store.value)
    with pytest.raises(StateError,match='upgrade_required'):runtime.stage_native(entry)
    assert runtime.owner.store.value==before and port.calls==['status']


def test_unknown_native_state_is_not_relabelled_as_zero_write_completion(monkeypatch):
    runtime,transport,_,port,_,args,_,entry,service,_=rig(monkeypatch)
    runtime.stage_native(entry);rid=register(port,entry,dict(amount=120))
    service.store.read=Mock(side_effect=StateError('native_transport_unknown'))
    with pytest.raises(StateError,match='native_transport_unknown'):runtime.register(rid)
    displayed=port.read(rid)['row']
    assert displayed[7]=='結果不明・照合待ち' and json.loads(displayed[8])['financial_write_count'] is None
    with pytest.raises(StateError,match='unknown_no_retry'):restored(runtime,transport,args)


def test_medical_native_owner_blocks_general_ai_reownership(monkeypatch):
    runtime,_,ai,_,_,_,_,entry,_,_=rig(monkeypatch,'medical')
    runtime.stage_native(entry)
    with pytest.raises(StateError,match='historical_owner_conflict'):runtime.process_bytes(RAW,'image/png',SID)
    assert ai.analyze_receipt.call_count==0


def test_pdf_native_projection_keeps_page_and_unit_but_does_not_fabricate_drive_version_or_authority():
    from test_pdf_intake_runner import rig
    runner,key,uid,db=rig('unknown')
    before=deepcopy(runner.store.load())
    page=make_pdf_case(runner.store,'pdf_metadata',key)
    unit=make_pdf_case(runner.store,'pdf_accounting',uid)
    grouping=make_pdf_case(runner.store,'pdf_structure',before['pages'][key]['page']['source']['source_file_id'])
    assert all(e['source'] is None and e['hold_reason'] and p.make_row(e)[8]=='' for e in (page,unit,grouping))
    assert json.loads(unit['native_snapshot_json'])['unit_id']==uid
    assert 'complete_page_inventory_required' in grouping['hold_reason']
    assert runner.store.load()==before and db.writes==[]


def test_native_validation_rejection_keeps_draft_history_and_rearms_only_next_nonce(monkeypatch):
    runtime,transport,_,port,_,args,_,entry,_,before=rig(monkeypatch,'medical')
    initial=before();runtime.stage_native(entry)
    rid=register(port,entry,dict(merchant='Partly entered clinic'))
    frozen=port.read(rid)['row'][:7]
    result=runtime.register(rid)
    assert result['state']=='保留' and result['financial_write_count']==0
    replacement=json.loads(port.state['cases'][-1][4])
    assert replacement['request_id']!=rid and replacement['native_ref']==entry['native_ref']
    assert port.state['ui'][0][100]=='Partly entered clinic' and port.read(rid)['row'][:7]==frozen
    old_result=deepcopy(port.read(rid))
    second=register(port,replacement,dict(date='2026-01-02',amount=100,category='医療・保険｜病院',payment='現金'))
    assert restored(runtime,transport,args).register(second)['state']=='検証済み・未記帳'
    assert port.read(rid)==old_result and before()==initial


def test_medical_observation_reads_google_again_instead_of_using_old_service_cache(monkeypatch):
    runtime,transport,_,port,_,args,_,entry,service,_=rig(monkeypatch,'medical')
    runtime.stage_native(entry)
    fresh=restored(runtime,transport,args)
    value=deepcopy(fresh.owner.store.value)
    value['confirmation_items'][entry['native_ref']['key']]['inputs'][-1]='Concurrent native note'
    fresh.owner.store.save(value)
    # service still holds its original cached ReimportStore.
    assert service.items[entry['native_ref']['key']]['inputs'][-1]==''
    rid=register(port,entry,dict(date='2026-01-02',merchant='Synthetic clinic',amount=100,category='医療・保険｜病院'))
    result=restored(runtime,transport,args).register(rid)
    assert result['issues']==['native_snapshot_changed'] and port.calls.count('rearm')==0
    assert fresh.owner.store.value['confirmation_items'][entry['native_ref']['key']]['inputs'][-1]=='Concurrent native note'


def test_medical_same_bytes_with_new_drive_version_cannot_bypass_exact_registration_binding(monkeypatch):
    runtime,transport,ai,port,accounting,args,parent,entry,service,before=rig(monkeypatch,'medical')
    runtime.stage_native(entry)
    rid=register(port,entry,dict(date='2026-01-02',merchant='Synthetic clinic',amount=100,category='医療・保険｜病院'))
    initial=before();saved=deepcopy(port.read(rid)['row'][:7]);parent_before=deepcopy(parent.value)
    # The legacy verifier accepts the same bytes after metadata changes. The
    # unified native adapter must separately keep the approved exact version.
    service.verify_source.side_effect=lambda source,folder:dict(version='2')
    result=restored(runtime,transport,args).register(rid)
    assert result['issues']==['native_snapshot_changed'] and result['financial_write_count']==0
    assert port.read(rid)['row'][:7]==saved and port.calls.count('rearm')==0
    assert before()==initial and parent.value==parent_before and accounting.calls==ai.analyze_receipt.call_count==0


def test_lost_native_rearm_reply_does_not_clear_started_fence_or_repeat_intake(monkeypatch):
    runtime,transport,_,port,_,args,_,entry,_,_=rig(monkeypatch,'medical')
    runtime.stage_native(entry);rid=register(port,entry)
    rearm=port.rearm
    def lost(*a,**kw):rearm(*a,**kw);raise TimeoutError('synthetic rearm response loss')
    port.rearm=lost
    with pytest.raises(TimeoutError):runtime.register(rid)
    assert port.calls.count('rearm')==1 and port.calls.count('intake')==1
    with pytest.raises(StateError,match='unknown_no_retry'):restored(runtime,transport,args)


def test_unmapped_legacy_hold_keeps_raw_evidence_and_never_becomes_registration(monkeypatch):
    from app.receipt_purpose_owner import make_legacy_hold
    from app.receipt_review_migration import prepare
    from test_receipt_review_migration import fixture
    value=fixture();value.update(analyses={},current_sources={},candidate_rows=[])
    case=prepare(value)['cases'][0]
    entry=make_legacy_hold(case)
    assert entry['source'] is None and json.loads(entry['native_snapshot_json'])==case['evidence']
    runtime,_,ai,port,accounting,_,_,_,_,_=rig(monkeypatch)
    runtime.purpose_services=NativePurposeServices(legacy_reader=lambda key:deepcopy(case['evidence']))
    assert runtime.stage_native(entry)['status']=='held'
    assert port.state['ui'][0][7]==case['evidence']['review_row'][15]
    assert port.state['ui'][0][8]=='' and port.state['ui'][0][111].startswith('LEGACY_UNMAPPED_HOLD')
    before=deepcopy(runtime.owner.store.value)
    with pytest.raises(StateError,match='display_only_hold'):register(port,entry)
    assert runtime.owner.store.value==before and accounting.calls==ai.analyze_receipt.call_count==0


def test_legacy_original_reference_mismatch_is_not_hidden_by_hold_projection():
    from app.receipt_purpose_owner import make_legacy_hold
    from app.receipt_review_migration import prepare
    from test_receipt_review_migration import fixture
    value=fixture();value.update(analyses={},current_sources={},candidate_rows=[])
    value['review_rows'][0][6]='https://drive.google.com/file/d/another-original-source/view'
    case=prepare(value)['cases'][0]
    with pytest.raises(StateError,match='original_reference_mismatch'):make_legacy_hold(case)


def test_ordinary_and_native_share_same_tab_without_transferring_inputs_or_requests(monkeypatch):
    runtime,transport,ai,port,accounting,args,_,native_entry,_,_=rig(monkeypatch)
    runtime.stage_native(native_entry)
    ai.analyze_receipt.return_value.items[0].amount=80
    assert runtime.process_bytes(RAW,'image/png',SID)['status']=='needs_review'
    normal_entry=json.loads(port.state['cases'][-1][4])
    normal=next(r for r in port.state['ui'] if r[0]==normal_entry['case_id'])
    assert len(normal)==112 and normal[98:]==['ACCOUNTING_POST']+['']*13
    native_before=deepcopy(next(r for r in port.state['ui'] if r[0]==native_entry['case_id']))
    normal[8]='register:'+normal_entry['request_id'];normal[11]=100;normal[4:6]=[100,0]
    # Complete-row sorting must not route either request by its row number.
    port.state['ui'].reverse()
    port.call(dict(action='register',request_id=normal_entry['request_id']))
    assert runtime.register(normal_entry['request_id'])['state']=='検証済み・未記帳'
    assert next(r for r in port.state['ui'] if r[0]==native_entry['case_id'])==native_before
    rid=register(port,native_entry,dict(amount=125))
    assert restored(runtime,transport,args).register(rid)['purpose']=='TRANSACTION_CORRECTION'
    assert port.read(normal_entry['request_id'])['entry']==normal_entry
    assert accounting.calls==0 and ai.analyze_receipt.call_count==1


def test_production_native_factories_are_lazy_and_keep_financial_transport_read_only(monkeypatch):
    from types import SimpleNamespace
    from app import google_clients, sheets
    from app.receipt_purpose_owner import open_services
    runtime,_,_,_,_,_,_,_,service,_=rig(monkeypatch,'medical')
    underlying=service.db;underlying.sid='synthetic-sheet';underlying.svc=object()
    connect=Mock(return_value=underlying.svc)
    monkeypatch.setattr(google_clients,'read_only_sheets_service',connect)
    monkeypatch.setattr(sheets,'SheetsDB',lambda *args,**kwargs:underlying)
    settings=SimpleNamespace(spreadsheet_id='synthetic-sheet')
    services=open_services(settings,runtime.owner.store,service.verify_source,
        dict(REVIEW_PURPOSE_WRITE_ENABLED='true',UNIFIED_RECEIPT_WRITE_ENABLED='true'))
    connect.assert_not_called()
    fresh=services._medical_current();connect.assert_called_once()
    before=deepcopy((runtime.owner.store.value,underlying.rows,underlying.writes))
    with pytest.raises(StateError,match='financial_write_forbidden'):fresh.db.append_raw('支出明細',[])
    with pytest.raises(StateError,match='native_write_forbidden'):fresh.store.save(fresh.store.value)
    assert (runtime.owner.store.value,underlying.rows,underlying.writes)==before


@pytest.mark.parametrize('kind',['medical','correction','money'])
def test_existing_native_pending_is_display_only_and_cannot_mint_another_request(monkeypatch,kind):
    runtime,_,ai,port,accounting,_,_,entry,service,_=rig(monkeypatch,kind)
    key=entry['native_ref']['key']
    if kind=='medical':
        value=deepcopy(service.store.value);value['confirmation_items'][key]['status']='pending';service.store.save(value)
        entry=p.make_medical_case(service,key)
    elif kind=='correction':
        service.prepare('REQ-'+'a'*32,key,dict(amount=120))
        entry=p.make_correction_case(service,key)
    else:
        service.prepare('REQ-'+'a'*32,key,'hold')
        entry=p.make_money_case(service,key,{'保留':dict(action='hold',related_id='',expense_ids=[])})
    assert entry['hold_reason']=='native_pending_unknown_no_retry'
    assert '再送禁止' in p.make_row(entry)[111]
    runtime.stage_native(entry)
    with pytest.raises(StateError,match='display_only_hold'):register(port,entry)
    assert accounting.calls==ai.analyze_receipt.call_count==0


def test_new_native_intent_after_stage_is_unknown_not_a_rearmable_input_error(monkeypatch):
    runtime,transport,_,port,accounting,args,_,entry,service,_=rig(monkeypatch)
    runtime.stage_native(entry)
    service.prepare('REQ-'+'a'*32,entry['native_ref']['key'],dict(amount=130))
    rid=register(port,entry,dict(amount=125))
    with pytest.raises(StateError,match='native_unknown_no_retry'):runtime.register(rid)
    displayed=port.read(rid)['row']
    assert displayed[7]=='結果不明・照合待ち' and json.loads(displayed[8])['financial_write_count'] is None
    assert port.calls.count('rearm')==0 and accounting.calls==0
    assert service._requests()['requests']['REQ-'+'a'*32]['state']=='queued'
    with pytest.raises(StateError,match='unknown_no_retry'):restored(runtime,transport,args)
