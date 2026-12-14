from copy import deepcopy
from types import SimpleNamespace
import pytest
from app.drive_run_state import StateError
from app.pdf_intake_registry import RegistryStore
from app.pdf_intake_runner import PageIntake,whole_source_ai
from app.pdf_analysis_outcomes import due,KEY
from test_pdf_intake_registry import Memory
from test_pdf_intake_authority import page,RAW
from test_pdf_intake_runner import DB


def setup(monkeypatch,report):
    store=RegistryStore(Memory(),'anchor');first=page(classification='normal')
    keys=[store.register(page(n,classification='normal'))for n in range(1,first['source']['page_count']+1)]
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


def test_503_backoff_and_attempt_cap_do_not_fence_other_safe_pages(monkeypatch):
    runner,keys,now,calls=setup(monkeypatch,error('503'));runner.analyze(keys[0])
    first=deepcopy(runner.store.load()['pages'][keys[0]])
    assert first['status']=='analysis_failed'and not due(first,now[0])
    whole_source_ai(runner.store,runner.store.load()['pages'][keys[1]]['page'])
    runner.analyze(keys[0]);assert len(calls)==1
    now[0]+=3600;runner.analyze(keys[0]);second=runner.store.load()['pages'][keys[0]]
    assert second[KEY][0]==first[KEY][0]and len(second[KEY])==2
    now[0]+=86400;assert not due(second,now[0]);runner.analyze(keys[0])
    assert len(calls)==2 and runner.db.writes==[]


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
