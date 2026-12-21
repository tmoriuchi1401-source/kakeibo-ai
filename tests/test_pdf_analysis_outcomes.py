from copy import deepcopy
from types import SimpleNamespace
import pytest
from app.drive_run_state import StateError
from app.pdf_intake_registry import RegistryStore
from app.pdf_intake_runner import PageIntake,whole_source_ai
from app.pdf_analysis_outcomes import due,KEY,RETRY_KEY
from test_pdf_intake_registry import Memory
from test_pdf_intake_authority import page,RAW
from test_pdf_intake_runner import DB


def setup(monkeypatch,report,*,source_id='new-pdf'):
    store=RegistryStore(Memory(),'anchor');first=page(classification='normal',source_id=source_id)
    keys=[store.register(page(n,classification='normal',source_id=source_id))for n in range(1,first['source']['page_count']+1)]
    now=[10000];calls=[]
    runner=PageIntake(store,lambda _:RAW,DB(),None,lambda permission:SimpleNamespace(permission=permission),analysis_clock=lambda:now[0])
    runner.gate=lambda:SimpleNamespace(authorize=lambda *_:None)
    monkeypatch.setattr('app.page_receipt_ai.authorize_payload',lambda *a,**k:{'payload_sha256':'synthetic'})
    def run(readonly,*args,**kwargs):
        from app.page_receipt_model import PageUnit
        assert store.load()['pages'][keys[0]]['status']!='analysis_started'
        readonly.analyzer.permission(PageUnit.model_validate(first),b'synthetic')
        assert store.load()['pages'][keys[0]]['status']=='analysis_started'
        calls.append(1);return deepcopy(report)
    monkeypatch.setattr('app.page_receipt_readonly.ReadonlyPageReceipts.run',run)
    return runner,keys,now,calls


def error(cause):
    r=dict(status='analysis_failed',gemini_calls=1,gemini_responses=0,
           analysis_diagnostic=dict(failure_kind='gemini_api',failure_stage='api',http_status=503))
    if cause=='schema':r.update(gemini_responses=1,analysis_diagnostic=dict(failure_kind='response_schema',failure_stage='response_schema'))
    if cause=='segmentation':r.update(status='receipt_segmentation_review',gemini_calls=2,gemini_responses=2,analysis_diagnostic={})
    if cause=='unknown':r.update(analysis_diagnostic=dict(failure_kind='response_processing',failure_stage='api'))
    return r


@pytest.mark.parametrize('cause',['schema','segmentation','invalid_json','adapter_response'])
def test_completed_rejection_keeps_exact_reservation_without_unknown_or_replay(monkeypatch,cause):
    report=error('schema'if cause in {'invalid_json','adapter_response'}else cause)
    if cause in {'invalid_json','adapter_response'}:report['analysis_diagnostic']['failure_kind']='response_processing'if cause=='invalid_json'else'adapter_contract'
    runner,keys,now,calls=setup(monkeypatch,report);before=deepcopy(runner.store.load())
    runner.analyze(keys[0]);after=runner.store.load();record=after['pages'][keys[0]]
    assert record['status']=='analysis_review'and not record['analysis']and not record['units']
    reserved=deepcopy(before['pages'][keys[0]]);reserved['status']='analysis_started'
    assert record[KEY][0]['reservation']==reserved
    assert all(after['pages'][k]==before['pages'][k]for k in keys[1:])
    whole_source_ai(runner.store,after['pages'][keys[1]]['page'])
    runner.analyze(keys[0]);assert len(calls)==1 and runner.db.writes==[]


def test_known_spatial_rejection_gets_one_new_policy_evaluation_without_rewriting_history(monkeypatch):
    report=error('segmentation');report['reason_codes']=['item_outside_receipt','receipt_positions_changed']
    runner,keys,now,calls=setup(monkeypatch,report)
    runner.analyze(keys[0]);old=deepcopy(runner.store.load()['pages'][keys[0]])
    assert due(old,now[0]) and len(calls)==1
    from app.pdf_analysis_outcomes import SEGMENTATION_POLICY_VERSION
    report['segmentation_policy_version']=SEGMENTATION_POLICY_VERSION
    # The same completed rejection now records that the new policy ran.
    runner.analyze(keys[0]);after=runner.store.load()['pages'][keys[0]]
    assert after[KEY][0]==old[KEY][0] and len(after[KEY])==2
    assert after[KEY][-1]['diagnostics']['segmentation_policy_version']==SEGMENTATION_POLICY_VERSION
    assert not due(after,now[0])
    runner.analyze(keys[0]);assert len(calls)==2 and runner.db.writes==[]


@pytest.mark.parametrize('reason',['cross_page_continuation','mixed_page_kind','receipt_count_changed','separation_incomplete',None])
def test_ambiguous_or_missing_old_segmentation_evidence_never_rearms(reason,monkeypatch):
    report=error('segmentation')
    if reason:report['reason_codes']=['item_outside_receipt',reason]
    runner,keys,now,calls=setup(monkeypatch,report);runner.analyze(keys[0])
    assert not due(runner.store.load()['pages'][keys[0]],now[0])
    runner.analyze(keys[0]);assert len(calls)==1 and runner.db.writes==[]


def test_spatial_policy_never_rearms_unknown_or_completed_or_future_retry(monkeypatch):
    report=error('segmentation');report['reason_codes']=['receipt_positions_changed']
    runner,keys,now,calls=setup(monkeypatch,report);runner.analyze(keys[0])
    saved=runner.store.load()['pages'][keys[0]];assert due(saved,now[0])
    for field,value in [('status','analysis_started'),('analysis',{'already':'saved'}),('units',{'already':'owned'}),
                        (RETRY_KEY,{'retry_after':now[0]+1})]:
        held=deepcopy(saved);held[field]=value;assert not due(held,now[0])
    from app.pdf_analysis_outcomes import MAX_ATTEMPTS
    held=deepcopy(saved);held[KEY]*=MAX_ATTEMPTS;assert not due(held,now[0])


def test_three_prior_completed_spatial_rejections_get_only_one_revised_policy_attempt(monkeypatch):
    from app.pdf_analysis_outcomes import SEGMENTATION_POLICY_VERSION
    report=error('segmentation');report['reason_codes']=['receipt_positions_changed']
    runner,keys,now,calls=setup(monkeypatch,report)
    for _ in range(3):runner.analyze(keys[0])
    old=deepcopy(runner.store.load()['pages'][keys[0]])
    assert len(old[KEY])==3 and due(old,now[0])
    report['segmentation_policy_version']=SEGMENTATION_POLICY_VERSION
    runner.analyze(keys[0]);after=runner.store.load()['pages'][keys[0]]
    assert after[KEY][:3]==old[KEY] and len(after[KEY])==4 and not due(after,now[0])
    runner.analyze(keys[0]);assert len(calls)==4 and not runner.db.writes


def test_new_policy_success_is_saved_then_posted_without_another_ai_call_or_duplicate(monkeypatch):
    from app.page_receipt_model import PageUnit,build_receipt_units
    from app.page_receipt_readonly import standalone_page_readings
    from app.general_receipt_completion import drafts_for_page
    from app.receipt_item_review import prepare
    from test_standalone_receipt_page import readings
    from test_pdf_intake_runner import CATEGORIES
    report=error('segmentation');report['reason_codes']=['item_outside_receipt']
    runner,keys,now,calls=setup(monkeypatch,report,source_id='newPDFSourceFile01');runner.analyze(keys[0])
    old=deepcopy(runner.store.load()['pages'][keys[0]])
    p=PageUnit.model_validate(old['page']);pair=standalone_page_readings(readings(),CATEGORIES)
    result=build_receipt_units(p,*pair,CATEGORIES)
    manifest={k:result[k]for k in ('page_key','segmentation_digest')}
    manifest.update(source=p.source.model_dump(),page_number=p.page_number,stable_page_identity=p.stable_page_identity,
        units=[{k:u[k]for k in ('receipt_unit_id','receipt_index','parent_page_identity','bbox','accounting_status')}for u in result['units']])
    draft=drafts_for_page(p,manifest,*pair,categories=CATEGORIES)[0]
    report.clear();report.update(status='would_import',manifest=manifest,payload_sha256='b'*64,
        completion_drafts=[draft],item_records=[prepare(draft,CATEGORIES)])
    runner.analyze(keys[0]);saved=deepcopy(runner.store.load()['pages'][keys[0]])
    assert saved[KEY]==old[KEY] and saved['analysis'] and len(calls)==2
    runner.analyze(keys[0]);assert runner.store.load()['pages'][keys[0]]==saved and len(calls)==2
    uid=next(iter(saved['units']))
    assert runner.post_normal(keys[0],uid,apply=True)['status']=='imported'
    accounting=deepcopy(runner.db.data)
    assert runner.post_normal(keys[0],uid,apply=True)['replay']
    assert runner.db.data==accounting and len(runner.db.writes)==3 and len(calls)==2


def test_returned_503_is_next_run_retryable_and_bounded_without_growing_history(monkeypatch):
    runner,keys,now,calls=setup(monkeypatch,error('503'));runner.analyze(keys[0])
    first=deepcopy(runner.store.load()['pages'][keys[0]])
    assert first['status']=='analysis_failed'and not due(first,now[0])
    whole_source_ai(runner.store,runner.store.load()['pages'][keys[1]]['page'])
    runner.analyze(keys[0]);assert len(calls)==1
    for attempt in range(2,6):
        now[0]=runner.store.load()['pages'][keys[0]][RETRY_KEY]['retry_after']
        runner.analyze(keys[0]);record=runner.store.load()['pages'][keys[0]]
        assert record[RETRY_KEY]['attempts']==attempt and not due(record,now[0])
        assert KEY not in record # fixed-size current cursor, no growing journal
    assert len(calls)==5 and runner.db.writes==[]


def test_old_exhausted_503_reservations_remain_exact_and_become_due(monkeypatch):
    from app.pdf_analysis_outcomes import finish_known
    runner,keys,now,calls=setup(monkeypatch,error('503'))
    state=runner.store.load();record=state['pages'][keys[0]];record['status']='analysis_started'
    record=finish_known(record,'api_503',1000,calls=1,responses=0)
    record['status']='analysis_started'
    record=finish_known(record,'api_503',5000,calls=1,responses=0)
    old=deepcopy(record[KEY]);state['pages'][keys[0]]=record;state['generation']+=1;runner.store.save(state)
    assert due(record,10000)
    runner.analyze(keys[0]);after=runner.store.load()['pages'][keys[0]]
    assert after[KEY]==old and after[RETRY_KEY]['attempts']==3
    assert len(calls)==1 and runner.db.writes==[]


def test_retry_after_and_two_failures_pause_only_new_ai_until_cooldown(monkeypatch):
    from app.pdf_analysis_outcomes import circuit_open,finish_transient
    runner,keys,now,calls=setup(monkeypatch,error('503'));state=runner.store.load()
    report=error('503');report['analysis_diagnostic']['retry_after_seconds']=20000
    for key in keys[:2]:
        state['pages'][key]['status']='analysis_started'
        state['pages'][key]=finish_transient(state['pages'][key],report,now[0])
        assert state['pages'][key][RETRY_KEY]['retry_after']>=now[0]+20000
    assert circuit_open(state['pages'].values(),now[0])
    assert not circuit_open(state['pages'].values(),now[0]+20001)
    # Actual processing still enters an already-saved analysis while new AI
    # is deferred. No financial append or projection can occur in preview.
    state['pages'][keys[1]]['analysis']={'payload_hash':'a'*64}
    state['pages'][keys[1]]['status']='units_observed'
    # A second failed source supplies the circuit signal independently.
    extra=deepcopy(state['pages'][keys[0]])
    from app.page_receipt_model import stable_page,SourceRef
    from app.pdf_intake_authority import page_key,review_identity
    extra['page']['source']['source_file_id']='other-synthetic'
    extra['page']['stable_page_identity']=stable_page(SourceRef.model_validate(extra['page']['source']),1)
    extra['page']['review_identity']=review_identity(extra['page'])
    state['pages'][page_key(extra['page'])]=extra
    state['generation']+=1;runner.store.save(state)
    import app.pdf_intake_production as production
    entered=[]
    live=SimpleNamespace(written=0,unit_limit=3,analyze=lambda key:entered.append(key)or{'status':'saved','units':0})
    context=SimpleNamespace(store=runner.store,source=lambda _:RAW,runner=lambda _:live)
    monkeypatch.setattr(production,'Projection',lambda _:SimpleNamespace())
    monkeypatch.setattr(production,'page_count',lambda _:3)
    monkeypatch.setattr(production,'time',lambda:now[0])
    plan=dict(source_id=state['pages'][keys[0]]['page']['source']['source_file_id'],sha256=state['pages'][keys[0]]['page']['source']['source_content_hash'],page_count=3)
    counts=production.process(context,None,[plan],apply=False,financial_write=False)
    assert keys[1] in entered and keys[2] not in entered and counts['deferred']==1
    assert runner.db.writes==[]


def test_unknown_delivery_keeps_original_fence_and_blocks_other_page(monkeypatch):
    runner,keys,now,calls=setup(monkeypatch,error('unknown'));runner.analyze(keys[0])
    state=deepcopy(runner.store.load());assert state['pages'][keys[0]]['status']=='analysis_started'
    assert KEY not in state['pages'][keys[0]]
    with pytest.raises(StateError):runner.analyze(keys[0])
    with pytest.raises(StateError):whole_source_ai(runner.store,state['pages'][keys[1]]['page'])
    assert runner.store.load()==state and len(calls)==1 and runner.db.writes==[]


@pytest.mark.parametrize('stage',['render_failed','ocr_blocked'])
def test_local_preflight_failure_before_send_never_creates_unknown_reservation(monkeypatch,stage):
    runner,keys,now,calls=setup(monkeypatch,{})
    before=deepcopy(runner.store.load())
    if stage=='ocr_blocked':monkeypatch.setattr('app.page_receipt_ai.authorize_payload',lambda *a,**k:(_ for _ in ()).throw(StateError('synthetic_ocr_incomplete')))
    def local_failure(readonly,*a,**k):
        # Actual source/render/privacy work precedes analyzer.permission.
        if stage=='ocr_blocked':
            from app.page_receipt_model import PageUnit
            with pytest.raises(StateError):readonly.analyzer.permission(PageUnit.model_validate(before['pages'][keys[0]]['page']),b'synthetic')
        return dict(status='privacy_blocked',gemini_calls=0,gemini_responses=0,reason=stage)
    monkeypatch.setattr('app.page_receipt_readonly.ReadonlyPageReceipts.run',local_failure)
    runner.analyze(keys[0]);runner.analyze(keys[0])
    assert runner.store.load()==before and calls==[]and runner.db.writes==[]


def test_plain_embedded_text_is_not_positive_sensitive_evidence():
    from app.receipt_inbox_confirmation import embedded_kind
    from app.medical_receipt_privacy import classify_receipt_text
    assert embedded_kind(classify_receipt_text('Page 1'),'Page 1')is None
    assert embedded_kind(classify_receipt_text('病院 診療 患者番号'),'病院 診療 患者番号')=='medical'
    assert embedded_kind(classify_receipt_text('保険'),'保険')=='sensitive_unknown'


def test_real_sdk_single_reading_makes_one_wire_request(monkeypatch):
    import httpx
    from google import genai
    from app.gemini_ai import GeminiAI
    factory=genai.Client;sent=[]
    def handle(request):
        sent.append(request)
        return httpx.Response(503,json={'error':{'code':'service_unavailable','message':'synthetic'}})
    with httpx.Client(transport=httpx.MockTransport(handle))as transport:
        def client(**kwargs):
            kwargs['http_options']['httpx_client']=transport
            return factory(**kwargs)
        monkeypatch.setattr(genai,'Client',client)
        ai=GeminiAI('synthetic-key','gemini-3.5-flash-lite',request_attempts=1)
        with pytest.raises(Exception):ai.client.interactions.create(model=ai.model,input='synthetic')
        assert len(sent)==1 and sent[0].url.path=='/v1/interactions'
        ai.client.close()


@pytest.mark.parametrize('sensitive',[False,True])
def test_bounded_local_reread_separates_missing_ocr_from_positive_evidence(monkeypatch,sensitive):
    from app import receipt_pdf_units as pdf
    from app.pdf_bounded_rendering import WorkBudget
    calls=[]
    monkeypatch.setattr(pdf,'_render_png',lambda *a:b'synthetic-pixels')
    def gate(payload,known,*,observation):
        calls.append(known)
        if len(calls)==1:
            observation.update(failed=not sensitive,sensitive='medical'if sensitive else None,
                               clearly_sensitive=sensitive,hints=None)
            return SimpleNamespace(classification='medical'if sensitive else'sensitive_unknown',
                extraction_status='extracted'if sensitive else'extraction_failed',reason_code='medical_strong_signal'if sensitive else'ocr_or_text_extraction_failed'),False
        observation.update(failed=False,sensitive=None,clearly_sensitive=False,hints=None)
        return SimpleNamespace(classification='normal',extraction_status='extracted',reason_code='normal_receipt_evidence'),True
    monkeypatch.setattr(pdf,'_checked_gate',gate)
    result=pdf._observe_page(SimpleNamespace(get_size=lambda:(100,100)),'Page 1','synthetic-source','a'*64,1,None,WorkBudget())
    assert len(calls)==2 and result.observation_complete
    assert result.classification==('medical'if sensitive else'normal')
    assert result.clearly_sensitive is sensitive
