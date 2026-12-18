"""Actual PDF runner/Script handoff, without live IO or the old projection."""
from copy import deepcopy
import json
from types import SimpleNamespace
from unittest.mock import Mock
import pytest

from app import pdf_intake_production as production
from app.receipt_scan_pdf_reviews import UnifiedPDFProjection
from app.pdf_intake_runner import PageIntake
from app.drive_run_state import StateError
from app.page_receipt_model import digest
from test_receipt_pdf_review import setup_pdf,PDF_RAW
from test_receipt_column_layout import ColumnScriptReview


def rig(monkeypatch,classification='unknown'):
    runtime,transport,ai,old,accounting,args,parent,service,entry,db,metadata=setup_pdf(monkeypatch,'pdf_accounting',item_count=38,classification=classification)
    runtime.legacy_migration=False;args['legacy_migration']=False
    runtime.source_owner_check=Mock(return_value=False)
    service.read_categories=db.categories
    from app.receipt_reimport_production import digest as manifest_digest
    owner=metadata['owners'][0]['emailAddress']
    value=deepcopy(runtime.owner.store.value);value['manifest']['owner_email']=owner
    runtime.owner.store.expected_digest=manifest_digest(value['manifest']);runtime.owner.store.save(value)
    old.state['config']['owner_email']=owner
    monkeypatch.setattr('test_receipt_column_layout.RAW',PDF_RAW)
    port=ColumnScriptReview();port.state['config']=old.state['config']
    config=json.loads(port.state['properties']['RECEIPT_REVIEW_CONFIG_JSON']);config.update(old.state['config'])
    port.state['properties']['RECEIPT_REVIEW_CONFIG_JSON']=json.dumps(config)
    runtime.review=port;args['review']=port
    native=service.store.load();page_key=next(k for k,r in native['pages'].items() if r['units']);uid=next(iter(native['pages'][page_key]['units']))
    runner=PageIntake(service.store,lambda _:PDF_RAW,db,SimpleNamespace(verify=Mock(side_effect=AssertionError('no proof issuer'))),
        Mock(side_effect=AssertionError('no AI in handoff')))
    runner.analyze=Mock(return_value=dict(status='units_observed'))
    plans=[dict(source_id=metadata['id'],version=metadata['version'],sha256=metadata['sha256Checksum'],mime_type='application/pdf',page_count=3)]
    context=SimpleNamespace(store=service.store,config=dict(registry=service.config),source=lambda _:PDF_RAW,runner=lambda _:runner)
    monkeypatch.setattr(production,'page_count',lambda _:3)
    monkeypatch.setattr(production,'Projection',Mock(side_effect=AssertionError('old PDF Sheet must not be used')))
    monkeypatch.setattr(production,'archive_terminal',Mock(side_effect=AssertionError('no original action')))
    monkeypatch.setattr('app.sheets.SheetsReadPacer',lambda **_:Mock())
    return runtime,transport,ai,port,accounting,args,parent,service,db,metadata,page_key,uid,runner,plans,context


def test_native_exceptions_reach_same_columns_and_one_registration_without_old_ui(monkeypatch):
    runtime,_,ai,port,accounting,_,parent,service,db,_,key,uid,runner,plans,context=rig(monkeypatch)
    factory=Mock(return_value=context);monkeypatch.setattr(production,'Context',factory)
    before=deepcopy((service.store.load(),db.data,parent.value))
    result=runtime.process_multipage(None,plans,{})
    assert factory.call_args.kwargs==dict(writable=True,remote_proof=False)
    assert result['written']==0 and result['unified_cases']==2 and result['unified_deferred']==1
    assert len(port.state['column_grid'][0])==3 and port.calls.count('intake')==2
    staged=[json.loads(r[4]) for r in port.state['cases'][1:]]
    unit=next(e for e in staged if e['kind']=='pdf_accounting')
    view=json.loads(unit['native_snapshot_json'])['items_view']
    assert len(view['item_ids'])==38 and unit['native_ref']['key']==uid
    page=next(e for e in staged if e['kind']=='pdf_metadata')
    port.register_case(page,dict(action='種類を確認',kind='医療'))
    validation=runtime.register(page['request_id'])
    assert validation['state']=='検証済み・未記帳' and validation['financial_write_count']==0
    assert json.loads(port.read(page['request_id'])['row'][8])==validation
    old=deepcopy(runtime.owner.store.value['receipt_hosted_v1']['requests'])
    later=runtime.process_multipage(None,plans,{})
    assert later['unified_cases']==1 and port.calls.count('intake')==3
    assert all(runtime.owner.store.value['receipt_hosted_v1']['requests'][rid]==request for rid,request in old.items())
    assert (service.store.load(),db.data,parent.value)==before and not db.writes
    assert accounting.calls==ai.analyze_receipt.call_count==0


def test_saved_only_pass_does_not_observe_or_install_identity_for_non_actionable_hints(monkeypatch):
    from app.receipt_work_window import WorkWindow
    runtime,_,_,_,_,_,_,service,_,_,_,_,_,plans,context=rig(monkeypatch)
    root=deepcopy(runtime.owner.store.value);root.pop('receipt_source_identity_baselines_v1',None)
    runtime.owner.store.save(root)
    runtime.work_window=context.work_window=WorkWindow({},clock=lambda:0)
    runtime.identity_observer=Mock(side_effect=AssertionError('No saved work needs this original identity'))
    runtime._fresh=Mock(side_effect=AssertionError('No saved work needs this original read'))
    monkeypatch.setattr(production,'Context',lambda *_a,**_kw:context)
    before=deepcopy((runtime.owner.store.value,service.store.load()))
    answer=runtime.process_multipage(None,plans,{},work_kind='saved')
    assert answer.get('written',0)==0
    runtime.identity_observer.assert_not_called();runtime._fresh.assert_not_called()
    assert (runtime.owner.store.value,service.store.load())==before


def test_normal_ready_unit_waiting_for_financial_activation_is_not_an_exception(monkeypatch):
    runtime,_,_,port,_,_,_,service,db,_,key,uid,runner,plans,context=rig(monkeypatch,'normal')
    # Other pages are retained completed observations, outside this unit's test.
    native=service.store.load()
    for k,r in native['pages'].items():
        if k!=key:r['status']='intentionally_skipped'
    native['generation']+=1;service.store.save(native)
    runner.analyze=Mock(side_effect=lambda k,**_:dict(status='terminal' if k!=key else 'units_observed'))
    before=deepcopy((service.store.load(),db.data))
    result=production.process(context,None,plans,apply=True,financial_write=False,unified_runtime=runtime)
    assert result['written']==0 and result['unchanged']>=1
    assert not any(json.loads(r[4])['kind']=='pdf_accounting' for r in port.state.get('cases',[])[1:])
    assert (service.store.load(),db.data)==before and not db.writes


def test_projection_budget_defers_without_started_request_then_next_pass_stages_once(monkeypatch):
    runtime,_,_,port,_,_,_,service,_,_,key,uid,_,plans,context=rig(monkeypatch)
    projection=UnifiedPDFProjection(runtime,context,plans,deadline=120,clock=lambda:1)
    projection.unit(key,uid)
    old=deepcopy(runtime.owner.store.value);native=deepcopy(service.store.load())
    assert projection.flush()==0 and projection.deferred==1
    assert runtime.owner.store.value==old and service.store.load()==native and 'intake'not in port.calls
    projection.deadline=1000
    assert projection.flush()==1 and projection.deferred==0
    requests=deepcopy(runtime.owner.store.value['receipt_hosted_v1']['requests'])
    assert projection.flush()==0 and port.calls.count('intake')==1
    assert runtime.owner.store.value['receipt_hosted_v1']['requests']==requests and service.store.load()==native


@pytest.mark.parametrize('change',['financial','legacy_plan','authority','metadata','snapshot','source_plan','whole_owner','claimed'])
def test_changed_owner_source_or_native_blocks_before_first_intake(monkeypatch,change):
    runtime,_,_,port,_,_,_,service,db,metadata,key,uid,runner,plans,context=rig(monkeypatch)
    if change=='financial':runtime.native_apply=True
    elif change=='legacy_plan':runtime.legacy_migration=True
    elif change=='authority':runtime.writer.authority.env['RECEIPT_PARENT_ATTEMPT']='revoked'
    elif change=='metadata':metadata['version']='18'
    elif change=='snapshot':
        other=deepcopy(context.config);other['registry']['owner_digest']='0'*64;context.config=other
    elif change=='source_plan':plans[0]['sha256']='0'*64
    elif change=='whole_owner':runtime.source_owner_check.return_value=True
    elif change=='claimed':
        native=service.store.load();native['pages'][key]['units'][uid]['intent']={'request_id':'existing-uncertain'}
        native['generation']+=1;service.store.save(native)
    before=deepcopy((runtime.owner.store.value,service.store.load(),db.data))
    with pytest.raises(StateError):
        projection=UnifiedPDFProjection(runtime,context,plans);projection.unit(key,uid);projection.flush()
    assert (runtime.owner.store.value,service.store.load(),db.data)==before and port.calls.count('intake')==0


def test_old_projection_input_is_not_read_or_adopted_and_no_old_uuid_replayed(monkeypatch):
    runtime,_,_,port,_,_,_,service,db,_,key,uid,runner,plans,context=rig(monkeypatch)
    native=service.store.load();native['pages'][key]['units'][uid]['candidate']['ui_projected']=True
    native['generation']+=1;service.store.save(native)
    runner.post_manual=Mock(side_effect=AssertionError('old input must not be consumed'))
    projection=UnifiedPDFProjection(runtime,context,plans);projection.unit(key,uid)
    before=deepcopy((runtime.owner.store.value,service.store.load(),db.data))
    assert projection.flush()==0 and projection.legacy_held==1
    assert (runtime.owner.store.value,service.store.load(),db.data)==before and port.calls.count('intake')==0
    result=production.process(context,None,plans,apply=True,financial_write=False,unified_runtime=runtime)
    assert result['legacy_projection_held']==1 and not runner.post_manual.called


def test_stale_existing_structure_case_is_held_without_rearming_or_blocking_other_case(monkeypatch):
    runtime,_,ai,port,accounting,_,parent,service,db,_,key,uid,runner,plans,context=rig(monkeypatch,'normal')
    from app.receipt_purpose_owner import make_pdf_case,stage
    sid=plans[0]['source_id'];entry=make_pdf_case(service,'pdf_structure',sid)
    stage(runtime,entry,ordinary_question=True)
    state=runtime.owner.read();rid=entry['request_id'];state['requests'][rid]['native_ref']['snapshot_digest']='f'*64
    runtime.owner.save(state)
    old=deepcopy(runtime.owner.store.value['receipt_hosted_v1']['requests'][rid])
    native=deepcopy(service.store.load());financial=deepcopy(db.data);before_parent=deepcopy(parent.value)
    projection=UnifiedPDFProjection(runtime,context,plans)
    projection.targets.add(('pdf_structure',sid));projection.unit(key,uid)
    assert projection.flush()==1 and projection.legacy_held==1
    assert runtime.owner.store.value['receipt_hosted_v1']['requests'][rid]==old
    assert service.store.load()==native and db.data==financial and parent.value==before_parent
    assert not db.writes and ai.analyze_receipt.call_count==accounting.calls==0
    assert len(runtime.owner.store.value['receipt_hosted_v1']['requests'])==2


def test_lost_intake_response_keeps_started_and_does_not_resend(monkeypatch):
    runtime,_,_,port,_,_,_,service,db,_,key,uid,runner,plans,context=rig(monkeypatch)
    projection=UnifiedPDFProjection(runtime,context,plans);projection.unit(key,uid)
    intake=port.intake
    def lost(*args):intake(*args);raise TimeoutError()
    port.intake=lost
    with pytest.raises(TimeoutError):projection.flush()
    assert port.calls.count('intake')==1
    assert next(iter(runtime.owner.store.value['receipt_hosted_v1']['requests'].values()))['state']=='started'
    with pytest.raises(StateError):projection.flush()
    assert port.calls.count('intake')==1 and not db.writes


def test_unknown_AI_original_is_display_only_without_rereservation_or_old_input_loss(monkeypatch):
    runtime,_,ai,port,accounting,_,parent,service,db,_,key,uid,runner,plans,context=rig(monkeypatch,'normal')
    native=service.store.load()
    unknown=next(k for k,r in native['pages'].items()if not r['units'])
    native['pages'][unknown]['status']='analysis_started';native['generation']+=1;service.store.save(native)
    runner.analyze=Mock(side_effect=AssertionError('unknown AI original must not be reanalyzed'))
    before=deepcopy((service.store.load(),db.data,parent.value))
    result=production.process(context,None,plans,apply=True,financial_write=False,unified_runtime=runtime)
    assert result['failure']==result['written']==0 and result['unified_cases']==1
    entry=json.loads(port.state['cases'][-1][4])
    assert entry['kind']=='pdf_structure'and entry['hold_reason']=='native_pending_unknown_no_retry'
    assert not runner.analyze.called and (service.store.load(),db.data,parent.value)==before
    assert ai.analyze_receipt.call_count==accounting.calls==0 and not db.writes
    saved=deepcopy(runtime.owner.store.value['receipt_hosted_v1']['requests'])
    assert production.process(context,None,plans,apply=True,financial_write=False,unified_runtime=runtime)['unified_cases']==0
    assert runtime.owner.store.value['receipt_hosted_v1']['requests']==saved and (service.store.load(),db.data,parent.value)==before


def test_unknown_original_does_not_consume_analysis_slots_or_stop_another_original(monkeypatch):
    from hashlib import sha256
    state={'generation':1,'pages':{}}
    sources=[dict(source_id=s,version='1',sha256=sha256(s.encode()).hexdigest(),mime_type='application/pdf',page_count=3)for s in ('synthetic-first-source','synthetic-second-source')]
    for source in sources:
        for number in range(1,4):
            key=source['source_id']+':'+str(number)
            state['pages'][key]=dict(page=dict(source=dict(source_file_id=source['source_id']),automatic_classification='normal',observation_complete=True,clearly_sensitive=False),
                status='analysis_started'if source==sources[0]and number==1 else'observed',analysis=None if source==sources[0]else{'retained':True},authority={},units={})
    calls=[];runner=SimpleNamespace(written=0,unit_limit=3,analyze=lambda key,**_:calls.append(key))
    store=SimpleNamespace(load=lambda:deepcopy(state));projection=SimpleNamespace(pending=Mock(),flush=lambda:0,deferred=0,legacy_held=0,budget_deferred=0)
    monkeypatch.setattr('app.receipt_scan_pdf_reviews.UnifiedPDFProjection',lambda *_args,**_kwargs:projection)
    monkeypatch.setattr(production,'page_count',lambda _:3)
    runtime=SimpleNamespace(owner=SimpleNamespace(read=lambda:{'financial_write_enabled':False},store=SimpleNamespace(value={})),native_apply=False)
    context=SimpleNamespace(store=store,runner=lambda _:runner,source=lambda sid:sid.encode())
    before=deepcopy(state);result=production.process(context,None,sources,apply=True,financial_write=False,unified_runtime=runtime)
    assert len(calls)==3 and all(k.startswith('synthetic-second-source:')for k in calls)
    assert state==before and result['written']==0

def test_fixed_owner_cohort_reuses_saved_result_without_touching_unknown_page(monkeypatch):
    from app.receipt_inbox_confirmation import SCHEMA,checked
    from app.pdf_intake_authority import review_identity
    runtime,_,ai,port,accounting,_,parent,service,db,metadata,key,uid,runner,plans,context=rig(monkeypatch,'normal')
    native=service.store.load()
    for record in native['pages'].values():
        page=record['page'];page['automatic_classification']='normal';page['automatic_reason']='normal_receipt_evidence'
        page['review_identity']=review_identity(page)
    unknown=next(k for k,r in native['pages'].items()if not r['units'])
    native['pages'][unknown]['status']='analysis_started'
    native['pages'][key]['analysis']={'analyzed_at':'2026-12-01T00:00:00+00:00'}
    native['generation']+=1;service.store.save(native)
    source=plans[0]
    context.inbox_confirmation=checked(dict(schema=SCHEMA,reference='synthetic-owner-declaration',folder_id='synthetic-current-inbox',
        sources={source['source_id']:dict(version=source['version'],sha256=source['sha256'],size=len(PDF_RAW),
            mime_type='application/pdf',page_hashes=[],intake=None)}))
    before=deepcopy((service.store.load(),db.data,parent.value))
    runner.analyze=Mock(return_value=dict(status='units_observed'))
    result=production.process(context,None,plans,apply=True,financial_write=False,unified_runtime=runtime)
    assert [call.args[0]for call in runner.analyze.call_args_list]==[key]
    assert result['written']==result['failure']==0
    assert (service.store.load(),db.data,parent.value)==before
    assert not runner.analyzer_factory.called and ai.analyze_receipt.call_count==accounting.calls==0
    assert any(json.loads(row[4])['hold_reason']=='native_pending_unknown_no_retry'for row in port.state['cases'][1:])
