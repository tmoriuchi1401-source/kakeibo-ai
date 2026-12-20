"""Multiple native PDF originals, the existing writer, and exact fake-ledger readback."""
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock
import pytest

from app import pdf_intake_production as production
from app.pdf_intake_registry import RegistryStore
from app.pdf_intake_runner import observe_source,whole_source_ai
from app.receipt_work_window import WorkWindow
from app.drive_run_state import StateError
from test_pdf_intake_runner import rig
from test_pdf_intake_registry import Memory
from test_pdf_intake_authority import page,RAW


def many(monkeypatch,fail_after=None,*,first_kind='unknown'):
    combined=RegistryStore(Memory(),'anchor');plans=[];units=[];runner=db=None
    for i in range(3):
        sid='syntheticPDFSource'+str(i)
        current,key,uid,ledger=rig(first_kind if i==0 else 'normal',source_id=sid,
                                    amounts=(250+i*30,480+i*70))
        value=current.store.load()['pages'][key]
        value['analysis']=dict(manifest=deepcopy(value['units'][uid]['candidate']['manifest']),
                               payload_hash='a'*64,analyzed_at='2026-10-07 10:00:00')
        value['status']='units_observed'
        combined.register(value['page'])
        state=combined.load();state['pages'][key]=value;state['generation']+=1;combined.save(state)
        for number in (1,3):
            k=combined.register(page(number,classification='normal',source_id=sid))
            state=combined.load();state['pages'][k]['status']='intentionally_skipped';state['generation']+=1;combined.save(state)
        plans.append(dict(source_id=sid,page_count=3,sha256=value['page']['source']['source_content_hash']))
        units.append((key,uid))
        if runner is None:runner,db=current,ledger
    runner.store=combined;runner.db=db;runner.unit_limit=None;db.fail_after=fail_after
    runner.analyze=Mock(side_effect=AssertionError('Saved analysis must not be sent again'))
    root=SimpleNamespace(value={'receipt_hosted_v1':{'requests':{}}},payload=b'unchanged-root',
                         transport=SimpleNamespace(read=lambda:b'unchanged-root'))
    runtime=SimpleNamespace(owner=SimpleNamespace(store=root,read=lambda:dict(financial_write_enabled=True)),
                            native_apply=True,writer=SimpleNamespace(authority=SimpleNamespace(check=Mock())),_fresh=Mock())
    projection=SimpleNamespace(pending=Mock(),unit=Mock(),hide_pending=Mock(),hide=Mock(),flush=lambda:0,
                               deferred=0,legacy_held=0,budget_deferred=0)
    monkeypatch.setattr('app.receipt_scan_pdf_reviews.UnifiedPDFProjection',lambda *a,**k:projection)
    monkeypatch.setattr('app.receipt_source_identity.pdf_original',lambda root,source:source)
    monkeypatch.setattr('app.receipt_normal_pdf_posting.link_existing_unit',lambda *a:None)
    monkeypatch.setattr('app.receipt_work_window.advance',Mock())
    monkeypatch.setattr(production,'page_count',lambda raw:3)
    monkeypatch.setattr(production,'monotonic',lambda:0)
    context=SimpleNamespace(store=combined,runner=lambda _:runner,source=lambda _:RAW,process_started=0,
                            work_window=WorkWindow({},db=db,clock=lambda:0))
    return context,runtime,runner,db,plans,units,projection


def test_hold_then_two_normal_pdfs_post_in_one_window_and_replay_zero(monkeypatch):
    context,runtime,runner,db,plans,units,projection=many(monkeypatch)
    held=deepcopy(context.store.load()['pages'][units[0][0]])
    result=production.process(context,None,plans,apply=True,financial_write=True,unified_runtime=runtime)
    assert result['written']==2 and len(db.writes)==6
    assert context.store.load()['pages'][units[0][0]]==held
    assert all(context.store.load()['pages'][k]['units'][u]['intent']['status']=='complete'for k,u in units[1:])
    assert sum(r[4]for r in db.data['支出明細'])==1760
    before=deepcopy(db.data)
    again=production.process(context,None,plans,apply=True,financial_write=True,unified_runtime=runtime)
    assert again['written']==0 and db.data==before and len(db.writes)==6
    runner.analyze.assert_not_called()


def test_unknown_financial_response_stops_before_the_next_original(monkeypatch):
    context,runtime,runner,db,plans,units,_=many(monkeypatch,fail_after=1)
    with pytest.raises(StateError,match='registered_reconciliation_required'):
        production.process(context,None,plans,apply=True,financial_write=True,unified_runtime=runtime)
    assert len(db.writes)==1
    last=context.store.load()['pages'][units[2][0]]['units'][units[2][1]]
    assert last['intent']is None


@pytest.mark.parametrize('elapsed,expected', [(400,2),(660,2),(660.001,0)])
def test_late_saved_posting_uses_completion_reserve_not_blanket_300_seconds(monkeypatch,elapsed,expected):
    context,runtime,runner,db,plans,units,_=many(monkeypatch)
    monkeypatch.setattr(production,'monotonic',lambda:elapsed)
    context.work_window=WorkWindow({'RECEIPT_WORK_WINDOW_START':'0'},clock=lambda:elapsed)
    result=production.process(context,None,plans,apply=True,financial_write=True,unified_runtime=runtime)
    assert result['written']==expected and len(db.writes)==3*expected
    assert all(context.store.load()['pages'][k]['units'][u]['readback']for k,u in units[1:])is bool(expected)
    runner.analyze.assert_not_called()


def test_started_late_write_completes_readback_before_deferring_next_original(monkeypatch):
    context,runtime,runner,db,plans,units,_=many(monkeypatch)
    now=[659]
    monkeypatch.setattr(production,'monotonic',lambda:now[0])
    context.work_window=WorkWindow({'RECEIPT_WORK_WINDOW_START':'0'},clock=lambda:now[0])
    append=db.append_raw
    def slow(title,rows):
        append(title,rows)
        now[0]=841  # Admission is not cancellation or permission to abandon intent.
    db.append_raw=slow
    result=production.process(context,None,plans,apply=True,financial_write=True,unified_runtime=runtime)
    assert result['written']==1 and len(db.writes)==3
    first=context.store.load()['pages'][units[1][0]]['units'][units[1][1]]
    assert first['intent']['status']=='complete' and first['readback']
    assert context.store.load()['pages'][units[2][0]]['units'][units[2][1]]['intent']is None


def test_all_originals_finish_accounting_before_any_exception_projection(monkeypatch):
    from app.receipt_hosted import HostedReceiptPipeline
    context,runtime,runner,db,plans,units,projection=many(monkeypatch)
    runtime.defer_pdf_projection=True;runtime.work_window=context.work_window
    projection.flush=Mock(side_effect=lambda:0 if len(db.writes)==6 else pytest.fail('Exception display preceded later accounting'))
    for plan in plans:
        production.process(context,None,[plan],apply=True,financial_write=True,unified_runtime=runtime)
    assert len(db.writes)==6 and len(runtime.pending_pdf_projections)==3
    projection.flush.assert_not_called()
    counts=HostedReceiptPipeline.flush_pdf_projections(runtime)
    assert counts['unified_cases']==0 and projection.flush.call_count==3
    assert not runtime.pending_pdf_projections


def test_saved_units_without_legacy_analysis_marker_never_repeat_ai_or_completed_write(monkeypatch):
    context,runtime,runner,db,plans,units,_=many(monkeypatch)
    state=context.store.load()
    for key,uid in units:state['pages'][key]['analysis']={}
    state['generation']+=1;context.store.save(state)
    result=production.process(context,None,plans,apply=True,financial_write=True,unified_runtime=runtime)
    assert result['written']==2 and len(db.writes)==6
    before=deepcopy((context.store.load(),db.data))
    again=production.process(context,None,plans,apply=True,financial_write=True,unified_runtime=runtime)
    assert again['written']==0 and (context.store.load(),db.data)==before and len(db.writes)==6
    runner.analyze.assert_not_called()


def test_missing_small_category_and_payment_do_not_block_later_normal_originals(monkeypatch):
    from app.page_receipt_model import digest
    from app.receipt_item_review import card
    context,runtime,runner,db,plans,units,projection=many(monkeypatch,first_kind='normal')
    state=context.store.load();key,uid=units[0];unit=state['pages'][key]['units'][uid]
    record=unit['candidate']['record'];record['items'][0]['category']=''
    record.pop('digest');record['digest']=digest(record)
    unit['candidate']['view']=card(record,categories=db.categories());unit['status']='needs_human_completion'
    state['generation']+=1;context.store.save(state);before=deepcopy(context.store.load()['pages'][key])
    answer=production.process(context,None,plans,apply=True,financial_write=True,unified_runtime=runtime)
    assert answer['written']==2 and len(db.writes)==6
    assert context.store.load()['pages'][key]==before
    projection.unit.assert_any_call(key,uid)
    runner.analyze.assert_not_called()  # No payment-only or category-only extra AI.


def test_two_fresh_originals_reserve_analyze_post_and_read_back_in_same_window(monkeypatch):
    from app.pdf_intake_runner import PageIntake
    from app.page_receipt_model import PageUnit
    context,runtime,runner,db,plans,units,_=many(monkeypatch)
    templates={}
    state=context.store.load()
    for key,uid in units[1:]:
        templates[state['pages'][key]['page']['source']['source_file_id']]=deepcopy(state['pages'][key]['units'][uid])
        state['pages'][key].update(status='observed',analysis={},units={})
    state['generation']+=1;context.store.save(state)
    runner.analyze=PageIntake.analyze.__get__(runner)
    runner.analyzer_factory=lambda permission:SimpleNamespace(permission=permission)
    monkeypatch.setattr('app.page_receipt_ai.authorize_payload',lambda *a,**k:{'payload_sha256':'synthetic'})
    sent=[]
    def read(readonly,sid,number):
        p=next(r['page']for r in context.store.load()['pages'].values()
               if r['page']['source']['source_file_id']==sid and r['page']['page_number']==number)
        readonly.analyzer.permission(PageUnit.model_validate(p),b'synthetic-only')
        current=next(r for r in context.store.load()['pages'].values()if r['page']==p)
        assert current['status']=='analysis_started'  # Durable reservation precedes the response.
        sent.append((sid,number));u=templates[sid];uid=u['candidate']['record']['legacy']['identity']['receipt_unit_id']
        return dict(status='would_import',manifest=u['candidate']['manifest'],payload_sha256='b'*64,
                    completion_drafts=[dict(identity=dict(receipt_unit_id=uid),hard_issues=[])],
                    item_records=[u['candidate']['record']])
    monkeypatch.setattr('app.page_receipt_readonly.ReadonlyPageReceipts.run',read)
    answer=production.process(context,None,plans,apply=True,financial_write=True,unified_runtime=runtime)
    assert len(sent)==2 and len(set(sent))==2 and answer['written']==2 and len(db.writes)==6
    assert all(context.store.load()['pages'][key]['analysis']for key,_ in units[1:])
    assert all(context.store.load()['pages'][key]['units'][uid]['readback']for key,uid in units[1:])
    before=deepcopy(db.data)
    assert production.process(context,None,plans,apply=True,financial_write=True,unified_runtime=runtime)['written']==0
    assert len(sent)==2 and db.data==before and len(db.writes)==6


def test_partial_local_observation_resumes_missing_pages_without_whole_source_ai(monkeypatch):
    from app.receipt_inbox_confirmation import resumable_pdf
    from app.receipt_pdf_units import PageObservation,PdfObservations
    from hashlib import sha256
    store=RegistryStore(Memory(),'anchor');calls=[]
    monkeypatch.setattr(production,'page_count',lambda _:3)
    def observer(raw,sid,*,page_numbers,can_observe):
        calls.append(set(page_numbers));number=min(page_numbers)
        observation=PageObservation(sid,sha256(raw).hexdigest(),number,'a'*64,'extracted','normal',
                                    'normal_receipt_evidence',observation_complete=True)
        return PdfObservations(sid,sha256(raw).hexdigest(),(observation,),status='observation_deferred')
    for expected in (1,2,3):
        keys=observe_source(RAW,'synthetic-resume',store,observer=observer,reuse_complete=True,
                            source_page_count=3,can_observe=lambda:True)
        assert len(keys)==expected
        if expected<3:
            with pytest.raises(StateError,match='whole_source_privacy_held'):
                whole_source_ai(store,store.load()['pages'][keys[0]]['page'])
            assert resumable_pdf(None,dict(source_id='synthetic-resume',sha256=sha256(RAW).hexdigest(),
                        mime_type='application/pdf'),store.load(),normal_automation=True)
    assert calls==[{1,2,3},{2,3},{3}]
    assert observe_source(RAW,'synthetic-resume',store,observer=lambda *_a,**_k:pytest.fail('no completed OCR replay'),
                reuse_complete=True,source_page_count=3,can_observe=lambda:True)==keys


@pytest.mark.parametrize('native_first',[False,True])
@pytest.mark.parametrize('exhausted',[True,False])
def test_regular_source_posts_saved_originals_before_new_ai_can_consume_budget(monkeypatch,tmp_path,native_first,exhausted):
    """Use the actual regular source entry and native writer, not a new runner."""
    import json
    from app import production_source as source
    from app.receipt_hosted import HostedReceiptPipeline
    from app.receipt_work_window import START_ENV
    def unexpected(error):raise error
    monkeypatch.setattr(source,'source_error_code',unexpected)
    context,runtime,runner,db,plans,units,projection=many(monkeypatch,first_kind='normal')
    now=[0]
    monkeypatch.setattr(production,'monotonic',lambda:now[0])
    monkeypatch.setattr('app.receipt_work_window.monotonic',lambda:now[0])
    context.work_window=WorkWindow({START_ENV:'0'},clock=lambda:now[0])
    # The first selected PDF needs a new AI read; the next two already have
    # independently usable saved results. A slow read must not precede them.
    state=context.store.load();state['pages'][units[0][0]].update(status='observed',analysis={},units={})
    state['generation']+=1;context.store.save(state)
    ai_writes_seen=[]
    def unavailable(*_a,**_k):
        ai_writes_seen.append(len(db.writes))
        now[0]=661 if exhausted else 100
        return dict(status='analysis_failed',units=0,hold_counts=dict(pdf_api_503=1))
    runner.analyze=Mock(side_effect=unavailable)
    runtime.process_pending=Mock(return_value=0)
    runtime.process_multipage=lambda settings,selected,env,**kwargs:production.process(
        context,settings,selected,apply=True,financial_write=True,unified_runtime=runtime,**kwargs)
    runtime.flush_pdf_projections=lambda:HostedReceiptPipeline.flush_pdf_projections(runtime)
    native=[dict(source_id='aaa-new-image',mime_type='image/png')] if native_first else []
    def process_native(*_a,**_kw):
        ai_writes_seen.append(len(db.writes))
        now[0]=661 if exhausted else 100
    monkeypatch.setattr(source,'process_inbox',process_native)
    monkeypatch.setattr(source,'SheetsDB',lambda *_a,**_kw:db)
    monkeypatch.setattr(source,'make_receipt_pipeline',lambda *_a:SimpleNamespace())
    monkeypatch.setattr('app.receipt_hosted.open_pipeline',lambda *_a,**_kw:runtime)
    monkeypatch.setattr('app.receipt_scan_questions.stage_queued',lambda *_a,**_kw:dict(staged=0,deferred=0))
    monkeypatch.setattr('app.expense_view.ExpenseViewPipeline',lambda *_a:SimpleNamespace(refresh=lambda:None))
    plan=tmp_path/'prepared.json';plan.write_text(json.dumps(dict(
        sources=native,multipage_sources=plans,hosted_receipts=True)))
    for name,value in dict(RECEIPT_INTAKE_LIMIT='all',RECEIPT_WORK_WINDOW_START='0',
            RECEIPT_SCAN_PLAN=str(plan),RECEIPT_CONFIRMATION_BINDING='synthetic',
            RECEIPT_HOSTED_REVIEW_BINDING='synthetic').items():monkeypatch.setenv(name,value)
    settings=SimpleNamespace(spreadsheet_id='synthetic',receipt_drive_folder_id='synthetic-inbox',
        processed_drive_folder_id='synthetic-processed',validate=lambda **_kw:None)
    result=source.receipts(settings,apply=True)
    assert result['written']==2 and result['failure']==0 and len(db.writes)==6
    assert ai_writes_seen==[6]*(2 if native_first and not exhausted else 1)
    assert all(context.store.load()['pages'][k]['units'][uid]['readback'] for k,uid in units[1:])
    assert context.store.load()['pages'][units[0][0]]['analysis']=={}
    assert runner.analyze.call_count==(0 if native_first and exhausted else 1)
    from app.receipt_work_window import advance
    cursor=[c.args[2]for c in advance.call_args_list if c.args[1]=='pdf']
    assert cursor[-1]==(native[0]['source_id']if native_first and exhausted else plans[0]['source_id'])


@pytest.mark.parametrize('elapsed',[241,301])
def test_mixed_pdfs_resume_durable_page_successors_without_starvation(monkeypatch,elapsed):
    import json
    from app.receipt_work_window import advance,rotate,progress,START_ENV
    context,runtime,runner,db,plans,units,_=many(monkeypatch,first_kind='normal')
    monkeypatch.setattr('app.receipt_work_window.advance',advance)
    root=runtime.owner.store
    def save(value,*,preserve_hosted):
        assert preserve_hosted
        root.value=deepcopy(value);root.payload=json.dumps(value,sort_keys=True).encode()
    root.save=save;root.transport.read=lambda:root.payload
    state=context.store.load()
    for record in state['pages'].values():record.update(status='observed',analysis={},units={})
    state['generation']+=1;context.store.save(state)
    before=deepcopy(state);now=[0];tried=[]
    monkeypatch.setattr(production,'monotonic',lambda:now[0])
    def unavailable(key,**_kw):
        tried.append(key);now[0]=elapsed
        return dict(status='analysis_failed',units=0,hold_counts=dict(pdf_api_503=1))
    runner.analyze=Mock(side_effect=unavailable)
    for attempt in range(9):
        # A new process sees only the durable continuation, with no in-memory
        # ordering carried over from the preceding daily attempt.
        root.value=json.loads(root.payload) if root.payload!=b'unchanged-root' else root.value
        now[0]=0;context.work_window=WorkWindow({START_ENV:'0'},clock=lambda:now[0])
        ordered=rotate(plans,progress(root.value)['pdf'],key=lambda s:s['source_id'])
        for plan in ordered:
            production.process(context,None,[plan],apply=True,financial_write=True,
                               unified_runtime=runtime,work_kind='remaining')
        assert len(tried)==attempt+1
        page=context.store.load()['pages'][tried[-1]]['page']
        sid=page['source']['source_file_id']
        cursor=progress(root.value)
        assert cursor['pdf']==sid and cursor['pages'][sid]==tried[-1]
    assert len(set(tried))==9  # Every eligible page of every original gets a turn.
    assert [before['pages'][key]['page']['source']['source_file_id']for key in tried]==[
        plan['source_id']for _ in range(3)for plan in plans]
    assert context.store.load()==before and not db.writes


def test_drive_read_deferral_keeps_prior_cursors_and_allows_independent_pdf(monkeypatch):
    from app.pdf_intake_registry import DriveReadDeferred
    context,runtime,runner,db,plans,units,_=many(monkeypatch,first_kind='normal')
    from app.receipt_work_window import advance
    state=context.store.load()
    for key,_ in units:state['pages'][key].update(status='observed',analysis={},units={})
    state['generation']+=1;context.store.save(state)
    context.store.io.mutation_attempted=False
    before=deepcopy(context.store.load())
    runner.analyze=Mock(return_value=dict(status='analysis_failed',units=0,hold_counts=dict(pdf_api_503=1)))
    def read(sid):
        if sid==plans[1]['source_id']:raise DriveReadDeferred(503)
        return RAW
    context.source=read
    results=[]
    for plan in plans:
        results.append(production.process(context,None,[plan],apply=True,financial_write=True,
                       unified_runtime=runtime,work_kind='remaining'))
    assert results[1]==dict(deferred=1,pdf_drive_read_deferred=1)
    assert runner.analyze.call_count==2 and not db.writes
    assert [c.args[2]for c in advance.call_args_list if c.args[1]=='pdf']==[
        plans[0]['source_id'],plans[2]['source_id']]
    assert [c.args[2]for c in advance.call_args_list if c.args[1]=='page']==[units[0][0],units[2][0]]
    assert context.store.load()==before


def test_circuit_skips_and_nonfinancial_reviews_do_not_reset_admitted_ai_cursors(monkeypatch):
    from app.page_receipt_model import digest
    from app.receipt_item_review import card
    context,runtime,runner,db,plans,units,_=many(monkeypatch,first_kind='normal')
    from app.receipt_work_window import advance
    state=context.store.load()
    for key,uid in units[:2]:state['pages'][key].update(status='observed',analysis={},units={})
    key,uid=units[2];unit=state['pages'][key]['units'][uid]
    record=unit['candidate']['record'];record['items'][0]['category']=''
    record.pop('digest');record['digest']=digest(record)
    unit['candidate']['view']=card(record,categories=db.categories());unit['status']='needs_human_completion'
    state['generation']+=1;context.store.save(state)
    failed=[False]
    def unavailable(*_a,**_kw):
        failed[0]=True
        return dict(status='analysis_failed',units=0,hold_counts=dict(pdf_api_503=1))
    runner.analyze=Mock(side_effect=unavailable)
    monkeypatch.setattr('app.pdf_analysis_outcomes.circuit_open',lambda *_:failed[0])
    for plan in plans:
        production.process(context,None,[plan],apply=True,financial_write=True,unified_runtime=runtime,work_kind='remaining')
    assert runner.analyze.call_count==1 and not db.writes
    assert [c.args[2]for c in advance.call_args_list if c.args[1]=='pdf']==[plans[0]['source_id']]
    assert [c.args[2]for c in advance.call_args_list if c.args[1]=='page']==[units[0][0]]


@pytest.mark.parametrize('kind',['invalid','saved','remaining',None,[]])
def test_work_selection_rejects_invalid_or_non_normal_calls_before_context(kind):
    from app.receipt_hosted import HostedReceiptPipeline
    # No owner, source, registry or IO exists: reject before constructing any.
    with pytest.raises(StateError,match='work_kind_invalid'):
        HostedReceiptPipeline.process_multipage(SimpleNamespace(),None,[],{},work_kind=kind)


@pytest.mark.parametrize('change',['bytes','page_count','identity','privacy'])
def test_cached_plan_is_only_a_hint_and_rechecks_before_any_first_source_write(monkeypatch,change):
    context,runtime,runner,db,plans,units,_=many(monkeypatch,first_kind='normal')
    sid=plans[0]['source_id'];key,uid=units[0]
    if change=='bytes':context.source=lambda source_id:b'changed source bytes' if source_id==sid else RAW
    elif change=='page_count':plans[0]['page_count']=2
    elif change=='identity':
        def fresh(original):
            if original['source_id']==sid:raise StateError('receipt_hosted_source_changed')
        runtime._fresh=fresh
    else:
        # Preserve the sealed observation/identity; the native privacy-change
        # fence is a valid registry update, not a forged replacement page.
        state=context.store.load();state['pages'][key]['status']='privacy_observation_changed'
        state['generation']+=1;context.store.save(state)
    before=deepcopy(context.store.load()['pages'][key])
    result=production.process(context,None,plans,apply=True,financial_write=True,
        unified_runtime=runtime,work_kind='saved')
    assert result['written']==2 and len(db.writes)==6
    assert context.store.load()['pages'][key]==before and before['units'][uid]['intent']is None
    runner.analyze.assert_not_called()
