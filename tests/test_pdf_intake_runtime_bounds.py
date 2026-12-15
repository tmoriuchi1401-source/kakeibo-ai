from copy import deepcopy
from types import SimpleNamespace
import pytest

from app.drive_run_state import StateError
from app.pdf_intake_runner import observe_source
from app.pdf_intake_registry import RegistryStore
from test_pdf_intake_registry import Memory
from test_pdf_intake_authority import RAW, page


def registered():
    store=RegistryStore(Memory(),'anchor')
    keys=[store.register(page(n,classification='normal')) for n in range(1,4)]
    return store,keys


@pytest.mark.parametrize('change',['none','ledger','acl'])
def test_ownership_lookup_preserves_native_binding_without_relaxing_intake_folder_gate(monkeypatch,change):
    import json
    from unittest.mock import Mock
    from app import pdf_intake_production as production,google_clients,settings as settings_module
    from app.page_receipt_model import digest
    store,keys=registered();initial=(store.io.raw,store.io.tag,store.io.writes)
    owner,sa='owner@synthetic.invalid','service@synthetic.invalid'
    config=dict(schema=production.CONFIG_SCHEMA,spreadsheet_id='synthetic-main-book',origin='unused-no-remote-connection',
        registry=dict(file_id='synthetic-registry',folder_id='synthetic-state-folder',inbox_id='synthetic-pdf-inbox',processed_id='synthetic-pdf-processed',owner_digest=digest(owner)))
    metadata=dict(id='synthetic-config',mimeType='application/json',parents=['synthetic-state-folder'],owners=[dict(emailAddress=owner)],
        permissions=[dict(type='user',role='owner',emailAddress=owner),dict(type='user',role='writer',emailAddress=sa)])
    if change=='ledger':config['spreadsheet_id']='another-ledger'
    if change=='acl':metadata['permissions'].append(dict(type='anyone',role='reader'))
    api=Mock();api.files().get().execute.return_value=metadata
    monkeypatch.setattr(settings_module,'service_account_source',lambda:(None,dict(client_email=sa)))
    monkeypatch.setattr(google_clients,'read_only_drive_service',lambda:api)
    monkeypatch.setattr(google_clients,'download_drive_file',lambda *a:json.dumps(config).encode())
    io=store.io;io.anchor='anchor'
    def existing_io(config,info,*,writable):
        assert writable is False and info['client_email']==sa
        return io
    constructor=Mock(side_effect=existing_io);monkeypatch.setattr(production,'DriveRegistryIO',constructor)
    monkeypatch.setattr('app.pdf_intake_proof_client.ProofClient',Mock(side_effect=AssertionError('remote authority')))
    settings=SimpleNamespace(spreadsheet_id='synthetic-main-book',receipt_drive_folder_id='synthetic-other-inbox',processed_drive_folder_id='synthetic-other-processed')
    env=dict(PDF_INTAKE_CONFIG_FILE_ID='synthetic-config')
    if change!='none':
        with pytest.raises(StateError):production.open_ownership_registry(env,settings)
        constructor.assert_not_called()
    else:
        # Source intake still rejects the exact same folder mismatch.
        with pytest.raises(StateError,match='folder_binding_changed'):production.Context(env,settings,object(),writable=False,remote_proof=False)
        constructor.assert_not_called()
        observed=production.open_ownership_registry(env,settings)
        assert observed.load()==store.load() and set(observed.load()['pages'])==set(keys)
        constructor.assert_called_once()
    assert (io.raw,io.tag,io.writes)==initial


def test_production_context_constructs_real_runner_without_ai_or_write(monkeypatch):
    from app.pdf_intake_production import Context
    from app.pdf_intake_runner import PageIntake
    import app.utils as utils
    store,keys=registered();before=store.io.raw,store.io.tag,store.io.writes
    context=Context.__new__(Context)
    context.store=store;context.db=object();context.proof=object()
    monkeypatch.setattr(utils,'now_jst_string',lambda:'2026-10-10 21:00:00')
    runner=context.runner(SimpleNamespace(gemini_api_key='',normal_receipt_gemini_model='unused'))
    assert isinstance(runner,PageIntake)
    assert runner.clock()=='2026-10-10 21:00:00'
    assert runner.unit_limit==1 and runner.written==0
    assert runner.source.__self__ is context
    assert (store.io.raw,store.io.tag,store.io.writes)==before


def test_unchanged_complete_registration_replay_does_not_ocr_or_write(monkeypatch):
    import app.pdf_intake_production as production
    monkeypatch.setattr(production,'page_count',lambda _:3)
    store,keys=registered();before=store.io.raw,store.io.tag,store.io.writes
    assert observe_source(RAW,'new-pdf',store,reuse_complete=True,
                          observer=lambda *_:pytest.fail('no redundant OCR'))==keys
    assert (store.io.raw,store.io.tag,store.io.writes)==before
    with pytest.raises(StateError,match='source_changed'):
        observe_source(b'changed','new-pdf',store,reuse_complete=True)


def test_incomplete_registration_cannot_skip_privacy_observation(monkeypatch):
    import app.pdf_intake_production as production
    monkeypatch.setattr(production,'page_count',lambda _:3)
    store,_=registered();value=store.load();value['pages'].pop(next(iter(value['pages'])))
    value['generation']+=1;store.save(value)
    with pytest.raises(RuntimeError,match='observer reached'):
        observe_source(RAW,'new-pdf',store,reuse_complete=True,
                       observer=lambda *_:(_ for _ in ()).throw(RuntimeError('observer reached')))


@pytest.mark.parametrize("limit",[1,3])
def test_bounded_analysis_rotates_without_privacy_upgrade_or_write(monkeypatch,limit):
    import app.pdf_intake_production as production
    monkeypatch.setattr(production,'MAX_NEW_PAGE_ANALYSES',limit)
    store,keys=registered();before=deepcopy(store.load());calls=[]
    runner=SimpleNamespace(written=0,unit_limit=3,analyze=lambda key:calls.append(key))
    context=SimpleNamespace(store=store,source=lambda _:RAW,runner=lambda _:runner)
    monkeypatch.setattr(production,'Projection',lambda _:SimpleNamespace(pending=lambda _:None))
    monkeypatch.setattr(production,'page_count',lambda _:3)
    monkeypatch.setattr(production,'monotonic',lambda:0)
    plans=[{'source_id':'new-pdf','sha256':page()['source']['source_content_hash'],'page_count':3}]
    monkeypatch.setattr(production,'time',lambda:0)
    first=production.process(context,None,plans,apply=False)
    monkeypatch.setattr(production,'time',lambda:10800)
    second=production.process(context,None,plans,apply=False)
    assert len(calls)==2*limit
    if limit==1:assert calls[0]!=calls[1]
    else:assert set(calls[:3])==set(calls[3:])==set(keys)
    assert first.get('deferred',0)==second.get('deferred',0)==3-limit
    assert store.load()==before


def test_unknown_without_permission_never_consumes_normal_analysis_slot(monkeypatch):
    import app.pdf_intake_production as production
    store=RegistryStore(Memory(),'anchor');unknown=store.register(page(1));normal=store.register(page(2,classification='normal'))
    store.register(page(3,classification='medical'));calls=[]
    runner=SimpleNamespace(written=0,unit_limit=3,analyze=lambda key:calls.append(key))
    context=SimpleNamespace(store=store,source=lambda _:RAW,runner=lambda _:runner)
    monkeypatch.setattr(production,'Projection',lambda _:SimpleNamespace(pending=lambda _:None))
    monkeypatch.setattr(production,'page_count',lambda _:3)
    monkeypatch.setattr(production,'monotonic',lambda:0)
    production.process(context,None,[{'source_id':'new-pdf','sha256':page()['source']['source_content_hash'],'page_count':3}],apply=False)
    assert normal in calls and unknown in calls
    assert store.load()['pages'][unknown]['authority']=={}


def test_saved_ready_unit_posts_first_and_avoids_new_ai_after_unit_limit(monkeypatch):
    from app import pdf_intake_production as production
    from test_pdf_intake_runner import rig
    runner,key,uid,db=rig();sid=runner.store.load()['pages'][key]['page']['source']['source_file_id']
    for number in (1,3):runner.store.register(page(number,classification='normal',source_id=sid))
    state=runner.store.load();state['pages'][key]['analysis']=dict(
        manifest=deepcopy(state['pages'][key]['units'][uid]['candidate']['manifest']),
        payload_hash='a'*64,analyzed_at=runner.clock())
    state['pages'][key]['status']='units_observed';state['generation']+=1;runner.store.save(state)
    load=runner.store.load
    def unparsed_first():
        value=load();value['pages']=dict(sorted(value['pages'].items(),key=lambda pair:bool(pair[1]['analysis'])))
        return value
    monkeypatch.setattr(runner.store,'load',unparsed_first)
    runner.unit_limit=1;runner.gate=lambda:SimpleNamespace(authorize=lambda *_:None)
    analyze=runner.analyze;entered=[]
    def cached_only(current):
        entered.append(current)
        assert current==key,'new AI must not precede the saved validated Unit'
        return analyze(current)
    runner.analyze=cached_only
    context=SimpleNamespace(store=runner.store,source=lambda _:RAW,runner=lambda _:runner)
    monkeypatch.setattr(production,'Projection',lambda _:SimpleNamespace(hide_pending=lambda *_:None,hide=lambda *_:None))
    monkeypatch.setattr(production,'page_count',lambda _:3)
    monkeypatch.setattr(production,'monotonic',lambda:0)
    plan=dict(source_id=sid,sha256=page()['source']['source_content_hash'],page_count=3)
    counts=production.process(context,None,[plan],apply=True,financial_write=True)
    assert counts['written']==1 and counts['deferred']==2 and entered==[key]
    assert len(db.writes)==3
    before=deepcopy(db.data)
    assert runner.post_normal(key,uid,apply=True)['replay']
    assert db.data==before and len(db.writes)==3


def test_expired_context_defers_before_source_analysis_or_posting_then_next_pass_resumes(monkeypatch):
    from unittest.mock import Mock
    from app import pdf_intake_production as production
    store,keys=registered();before=deepcopy(store.load());calls=[]
    runner=SimpleNamespace(written=0,unit_limit=1,analyze=lambda key:calls.append(key))
    source=Mock(return_value=RAW)
    context=SimpleNamespace(store=store,source=source,runner=lambda _:runner,process_started=0)
    monkeypatch.setattr(production,'Projection',lambda _:SimpleNamespace(pending=lambda _:None))
    monkeypatch.setattr(production,'page_count',lambda _:3)
    plans=[dict(source_id='new-pdf',sha256=page()['source']['source_content_hash'],page_count=3)]
    monkeypatch.setattr(production,'monotonic',lambda:301)
    answer=production.process(context,None,plans,apply=False)
    assert answer['deferred']==answer['pdf_budget_deferred']==1 and answer['failure']==0 and not calls
    from app.production_run import COUNT_KEYS
    assert 'pdf_budget_deferred'in COUNT_KEYS
    source.assert_not_called();assert store.load()==before
    context.process_started=301
    production.process(context,None,plans,apply=False)
    assert len(calls)==1 and store.load()==before
