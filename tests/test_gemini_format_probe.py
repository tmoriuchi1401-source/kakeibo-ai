from copy import deepcopy
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock
import base64,json,socket
from pathlib import Path
import pytest,yaml
from PIL import Image
from google.genai.errors import APIError
from app import gemini_format_probe as probe

ROOT=Path(__file__).resolve().parents[1]

def response():
    return SimpleNamespace(output_text=json.dumps(dict(receipts=[dict(bbox=[0,0,1000,1000],item_boxes=[],
        receipt=dict(date='2000-01-02',merchant='TEST STORE 1',total=300,items=[
            dict(name='TEST APPLE',amount=100,major_category='食費',minor_category='食料品'),
            dict(name='TEST MILK',amount=200,major_category='食費',minor_category='食料品')]))],
        separation_complete=True,mixed_page_kind_suspected=False,cross_page_continuation_suspected=False)))

def test_C_only_decodes_fixed_PDF_without_network_or_Gemini(monkeypatch):
    def forbidden(*_a,**_kw):raise AssertionError('network_forbidden')
    monkeypatch.setattr(socket.socket,'connect',forbidden)
    value=probe.local_control()
    assert len(value['images'])==2 and value['text']==probe.FIRST_PAGE_TEXT
    assert 'TEST APPLE'in value['text']and '300'in value['text']
    for image in value['images']:
        with Image.open(BytesIO(image))as decoded:assert decoded.mode=='RGB'and not decoded.info


def test_local_mock_template_is_excluded_from_API_attempt_counters():
    from app import receipt_timing as timing
    rows=[];observer=timing.Observer('synthetic',emit=rows.append)
    token=timing._ACTIVE.set(observer)
    try:
        assert probe.template()['model']==probe.MODEL
        assert observer.gemini_attempts==0 and rows==[]
        assert timing._ACTIVE.get()is observer
    finally:timing._ACTIVE.reset(token)

def test_controls_use_fresh_clients_same_model_prompt_schema_and_no_writes(monkeypatch,capsys):
    sample=probe.local_control();captured=probe.template();requests=[];clients=[]
    def factory():
        index=len(clients)
        def create(**kwargs):requests.append((index,deepcopy(kwargs)));return response()
        client=SimpleNamespace(interactions=SimpleNamespace(create=create),close=Mock());clients.append(client);return client
    def native(client,*,emit):
        for image in sample['images']:
            kwargs=deepcopy(captured);kwargs['input'][1]['data']=base64.b64encode(image).decode()
            client.interactions.create(**kwargs)
        emit(json.dumps(dict(financial_writes=0,original_operations=0,outcome='valid')));return 0
    monkeypatch.setattr(probe.native,'run',native)
    messages=[]
    assert probe.run(factory,emit=messages.append,sleep=Mock())==0
    assert len(clients)==5 and len(requests)==6
    assert all(c.close.call_count==1 for c in clients)
    assert {v['model']for _,v in requests}=={probe.MODEL}
    assert all(v['response_format']==captured['response_format']and v['input'][0]==captured['input'][0]for _,v in requests)
    assert requests[0][1]['input'][1]==dict(type='text',text=probe.FIRST_PAGE_TEXT)
    assert requests[2][1]['input'][1]['mime_type']=='image/jpeg'
    assert requests[3][1]['input'][1]['data']==requests[4][1]['input'][1]['data']
    assert all('financial_writes=0'in x for x in messages)
    text='\n'.join(messages)+capsys.readouterr().err
    assert 'TEST APPLE'not in text and 'TEST STORE'not in text and 'data='not in text

@pytest.mark.parametrize('status',[401,403,429])
def test_auth_and_quota_stop_without_replaying_or_exposing_body(monkeypatch,status,capsys):
    create=Mock(side_effect=APIError(status,{'error':{'message':'PRIVATE_BODY owner@example.invalid'}}))
    client=SimpleNamespace(interactions=SimpleNamespace(create=create),close=Mock());factory=Mock(return_value=client);messages=[]
    assert probe.run(factory,emit=messages.append,sleep=Mock())==1
    assert factory.call_count==create.call_count==client.close.call_count==1
    assert 'PRIVATE_BODY'not in '\n'.join(messages)+capsys.readouterr().err
    assert 'owner@example.invalid'not in '\n'.join(messages)

def test_503_compares_independent_cases_with_bounded_wire_budget(monkeypatch,capsys):
    captured=probe.template();sample=probe.local_control();calls=[];clients=[]
    def factory():
        def create(**kwargs):calls.append(kwargs);raise APIError(503,{'error':{'message':'PRIVATE_BODY'}})
        c=SimpleNamespace(interactions=SimpleNamespace(create=create),close=Mock());clients.append(c);return c
    def native(client,*,emit):
        kwargs=deepcopy(captured);kwargs['input'][1]['data']=base64.b64encode(sample['images'][0]).decode()
        for _ in range(20):
            try:client.interactions.create(**kwargs)
            except APIError:continue
        raise AssertionError('budget_did_not_stop')
    monkeypatch.setattr(probe.native,'run',native);messages=[]
    assert probe.run(factory,emit=messages.append,sleep=Mock())==1
    assert len(clients)==5 and len(calls)==probe.MAX_WIRE_CALLS==10
    assert all(c.close.call_count==1 for c in clients)
    assert any('outcome=budget_deferred'in x for x in messages)
    assert 'PRIVATE_BODY'not in '\n'.join(messages)+capsys.readouterr().err

def test_existing_workflow_keeps_same_model_API_key_only_and_original_timeout():
    root=yaml.load((ROOT/'.github/workflows/gemini-availability.yml').read_text(encoding='utf8'),Loader=yaml.BaseLoader)
    production=yaml.load((ROOT/'.github/workflows/kakeibo-production.yml').read_text(encoding='utf8'),Loader=yaml.BaseLoader)
    job=root['jobs']['probe'];assert job['timeout-minutes']=='15'
    assert root['on']['workflow_dispatch']['inputs']['compare_formats']['default']=='false'
    assert job['if'].find('KAKEIBO_VALIDATED_MAIN_SHA')>=0
    assert root['concurrency']['group']=='kakeibo-production'and root['concurrency']['cancel-in-progress']=='false'
    assert production['jobs']['production']['env']['NORMAL_RECEIPT_GEMINI_MODEL']==probe.MODEL
    refs=[str(v)for step in job['steps']for v in step.get('env',{}).values()if 'secrets.'in str(v)]
    assert refs==['${{ secrets.GEMINI_API_KEY }}']
    assert 'GOOGLE_SERVICE_ACCOUNT_JSON'not in str(job)and 'RECEIPT_HOSTED_REVIEW_BINDING'not in str(job)


def test_ordinary_pdf_control_continues_existing_page_limit_without_replaying_saved_page():
    from app.gemini_pdf_probe import _bounded_passes
    state={'pages':{'one':{'analysis':None},'two':{'analysis':None}}}
    context=SimpleNamespace(store=SimpleNamespace(load=lambda:deepcopy(state)))
    calls=[]
    def process(context,settings,plans,*,apply,financial_write):
        assert apply is financial_write is False
        key=next(k for k,v in state['pages'].items()if not v['analysis'])
        calls.append(key);state['pages'][key]['analysis']={'saved':True}
        return {'written':0,'failure':0}
    assert _bounded_passes(context,{},process)=={'written':0,'failure':0}
    assert calls==['one','two']


def test_ordinary_pdf_control_stops_on_no_progress_and_rejects_saved_mutation():
    from app.gemini_pdf_probe import _bounded_passes
    state={'pages':{'one':{'analysis':None},'two':{'analysis':None}}}
    context=SimpleNamespace(store=SimpleNamespace(load=lambda:deepcopy(state)))
    process=Mock(return_value={'written':0,'failure':0})
    _bounded_passes(context,{},process)
    assert process.call_count==1
    state['pages']['one']['analysis']={'saved':True}
    def corrupt(*args,**kwargs):
        state['pages']['one']['analysis']={'saved':False}
        return {'written':0}
    with pytest.raises(AssertionError,match='synthetic_saved_analysis_changed'):
        _bounded_passes(context,{},corrupt)
