"""Synthetic real adapter/checkpoint/parser; no network, images or owner writes."""
from copy import deepcopy
from hashlib import sha256
import json
from types import SimpleNamespace
import pytest
from app import pdf_saved_analysis_revision as revision
from app.drive_run_state import StateError
from app.gemini_probe import synthetic_image
from app.page_receipt_ai import GeminiPageReceipts,fresh_render_proof
from app.page_receipt_model import PageUnit
from app.pdf_intake_runner import PageIntake,whole_source_ai
from test_pdf_intake_runner import DB,CATEGORIES
from test_pdf_intake_authority import page,RAW
from test_pdf_saved_analysis_revision import setup


def rig(monkeypatch,send_override=None):
    store,key,old,_,_=setup()
    for n in range(1,old['page']['source']['page_count']+1):
        if n!=old['page']['page_number']:store.register(page(n,classification='normal'))
    payload=synthetic_image();calls=[]
    wire=dict(receipts=[dict(bbox=[0,0,1000,1000],item_boxes=[],receipt=dict(date='2026-10-07',merchant='Synthetic shop 0',total=730,
        items=[dict(name='Milk',amount=250,major_category='食費',minor_category='食料品',confidence=.99),
               dict(name='Detergent',amount=480,major_category='日用品',minor_category='洗剤',confidence=.99)]))],
        separation_complete=True,mixed_page_kind_suspected=False,cross_page_continuation_suspected=False)
    def send(**kwargs):
        calls.append(kwargs)
        if send_override:send_override(len(calls))
        return SimpleNamespace(output_text=json.dumps(wire))
    runner=PageIntake(store,lambda _:RAW,DB(),None,
        lambda permission:GeminiPageReceipts(SimpleNamespace(interactions=SimpleNamespace(create=send)),'synthetic',permission,retry_reads=True),analysis_clock=lambda:10000)
    runner.gate=lambda:SimpleNamespace(authorize=lambda *_:None)
    monkeypatch.setattr('app.page_receipt_ai.authorize_payload',lambda p,png,**_:dict(basis='automatic_normal',exact_classification='normal',payload_sha256=sha256(png).hexdigest()))
    monkeypatch.setattr('app.page_receipt_readonly.unit_observations',lambda *_:({},{}))
    def local_render(readonly,sid,n,**kwargs):
        p=PageUnit.model_validate(runner.current_page(sid,n))
        report=dict(page_number=n,source_content_hash=p.source.source_content_hash,stable_page_identity=p.stable_page_identity)
        return readonly._analyze(p,payload,report,None,fresh_render_proof(p,RAW,p.page_number,p.source.page_count,payload))
    monkeypatch.setattr('app.page_receipt_readonly.ReadonlyPageReceipts.run',local_render)
    return runner,key,old,calls


def test_saved_legacy_result_gets_one_new_revision_then_real_validator_and_no_more_sends(monkeypatch):
    runner,key,old,calls=rig(monkeypatch)
    assert runner.analyze(key)['status']=='analysis_revalidation_complete'
    saved=runner.store.load()['pages'][key]
    assert len(calls)==2 and saved['units']==old['units']and saved['analysis']==old['analysis']
    uid=next(iter(saved['units']));validation=revision.evaluate_unit(saved,uid,CATEGORIES)
    assert validation['status']=='ready_to_confirm'and validation['parsed']['total']==730
    assert all(i['quantity']is None for i in validation['parsed']['items'])
    before=runner.store.payload
    assert runner.analyze(key)['status']==old['status']and len(calls)==2 and runner.store.payload==before
    assert not runner.db.writes


def test_unknown_second_send_preserves_first_returned_reading_and_blocks_source_ai(monkeypatch):
    def fail(n):
        if n==2:raise TimeoutError()
    runner,key,old,calls=rig(monkeypatch,fail)
    runner.analyze(key);saved=runner.store.load()['pages'][key]
    assert revision.unanswered(saved)and len(saved[revision.KEY]['checkpoint']['readings'])==1 and len(calls)==2
    before=runner.store.payload
    runner.analyze(key)
    assert runner.store.payload==before and len(calls)==2 and saved['units']==old['units']
    with pytest.raises(StateError,match='whole_source_privacy'):whole_source_ai(runner.store,saved['page'])
    assert revision.evaluate_unit(saved,next(iter(saved['units'])),CATEGORIES)['status']=='needs_review'


def test_known_503_resumes_from_first_returned_reading_after_backoff(monkeypatch):
    from test_gemini_read_retry import error
    def fail(n):
        if n==2:raise error()
    runner,key,old,calls=rig(monkeypatch,fail)
    runner.analyze(key);saved=runner.store.load()['pages'][key];value=saved[revision.KEY]
    assert value['phase']=='backoff'and value['checkpoint']['pending']is None and len(calls)==2
    assert not revision.due(saved,10000)
    runner.analysis_clock=lambda:value['failure']['retry_after']
    answer=runner.analyze(key)
    assert answer['status']=='analysis_revalidation_complete'and answer['gemini_calls']==1 and answer['gemini_cached_responses']==1
    assert len(calls)==3 and runner.store.load()['pages'][key]['units']==old['units']and not runner.db.writes


def test_revision_is_used_by_same_uuid_owner_dryrun_writer_readback_and_replay(monkeypatch):
    from test_receipt_normal_candidate import execution_rig
    from test_pdf_saved_analysis_result import report
    from app.page_receipt_model import PageReceiptExtraction,digest
    from app import pdf_saved_analysis_result as result,receipt_normal_candidate as candidate
    from app.page_receipt_ai import response_wire_schema
    runtime,bridge,entry,service,db,_,ai,_,runner=execution_rig(monkeypatch)
    registry=service.store.load();uid=entry['native_ref']['key'];key=next(k for k,r in registry['pages'].items()if uid in r['units'])
    # The older writer fixture omitted the saved Page analysis metadata. Its
    # native Unit and already frozen UI binding remain exactly as staged.
    registry['pages'][key]['analysis']=dict(manifest=deepcopy(registry['pages'][key]['units'][uid]['candidate']['manifest']),payload_hash='b'*64)
    registry['pages'][key]['status']='units_observed';registry['generation']+=1;service.store.save(registry)
    old=deepcopy(registry['pages'][key]);p=PageUnit.model_validate(old['page'])
    parsed=deepcopy(old['units'][uid]['candidate']['record']['legacy']['parsed'])
    for item in parsed['items']:item.update(quantity=None,amount=item['amount']+1,confidence=.99)
    parsed['total']=sum(i['amount']for i in parsed['items'])
    reading=PageReceiptExtraction.model_validate(dict(receipts=[dict(bbox=dict(left=0,top=0,right=1,bottom=1),item_boxes=[],receipt=parsed)],
        separation_complete=True,mixed_page_kind_suspected=False,cross_page_continuation_suspected=False))
    fresh=report(p,reading,reading);binding=dict(page=p.model_dump(),payload_sha256='c'*64,model='synthetic',prompt_digest='a'*64,
        schema=response_wire_schema(),parser='wire-quantity-null-v1')
    checkpoint=revision.Checkpoint(service.store,key,registry['pages'][key]);checkpoint.bind(binding)
    checkpoint.reserve(0);checkpoint.received(0,reading);checkpoint.reserve(1);checkpoint.received(1,reading);checkpoint.complete(fresh)
    saved=service.store.load()['pages'][key]
    assert saved['units']==old['units']and saved['analysis']==old['analysis']
    before=deepcopy((runtime.owner.store.value,bridge.state,service.store.load(),db.data))
    preview=candidate.complete(runtime,runner,entry['request_id'],apply=False)
    assert preview['status']=='ready_to_write'and preview['plan']['total']==parsed['total']==404
    assert (runtime.owner.store.value,bridge.state,service.store.load(),db.data)==before and not db.writes
    answer=candidate.complete(runtime,runner,entry['request_id'],apply=True)
    assert answer['state']=='記帳済み'and answer['exact_readback']is True
    assert len(db.writes)==3 and len(db.data['支出明細'])==4 and sum(r[4]for r in db.data['支出明細'])==404
    posted=service.store.load()['pages'][key]
    assert posted['units'][uid]['candidate']==old['units'][uid]['candidate']and posted[revision.KEY]==saved[revision.KEY]
    evaluated=revision.evaluate_unit(saved,uid,db.categories())['parsed']
    assert runtime.owner.read()['requests'][entry['request_id']]['automatic']['parsed']==evaluated
    after=deepcopy((runtime.owner.store.value,bridge.state,service.store.load(),db.data))
    with pytest.raises(StateError):candidate.complete(runtime,runner,entry['request_id'],apply=True)
    assert (runtime.owner.store.value,bridge.state,service.store.load(),db.data)==after and len(db.writes)==3 and ai.analyze_receipt.call_count==0


def test_work_window_does_not_bypass_due_saved_analysis_or_use_write_time_reserve(monkeypatch):
    from test_receipt_all_pdf_work import many
    from app import pdf_intake_production as production
    from app.receipt_work_window import WorkWindow
    context,runtime,runner,db,plans,units,_=many(monkeypatch,first_kind='normal')
    target=units[0][0];target_page=context.store.load()['pages'][target]['page']
    monkeypatch.setattr(revision,'due',lambda r,now:r['page']==target_page)
    runner.analyze.side_effect=None;runner.analyze.return_value=dict(status='analysis_revalidation_complete',units=1)
    production.process(context,None,plans[:1],apply=True,financial_write=True,unified_runtime=runtime,work_kind='remaining')
    runner.analyze.assert_called_once();assert runner.analyze.call_args.args==(target,)
    assert len(db.writes)==3
    # A saved page that now needs AI cannot inherit the shorter write reserve.
    context,runtime,runner,db,plans,units,_=many(monkeypatch,first_kind='normal')
    target_page=context.store.load()['pages'][units[0][0]]['page']
    monkeypatch.setattr(production,'monotonic',lambda:660)
    context.work_window=WorkWindow({'RECEIPT_WORK_WINDOW_START':'0'},clock=lambda:660)
    production.process(context,None,plans[:1],apply=True,financial_write=True,unified_runtime=runtime,work_kind='remaining')
    runner.analyze.assert_not_called();assert not db.writes
