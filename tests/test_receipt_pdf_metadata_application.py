"""Synthetic native metadata completion via actual column Script transport."""
from copy import deepcopy
import json
import pytest
from app.drive_run_state import StateError
from app.receipt_hosted import KEY,ReceiptOwner
from app.receipt_purpose_owner import make_pdf_case,check_request
from app.pdf_intake_authority import review_identity
from app import receipt_pdf_metadata_application as application
from test_receipt_normal_pdf_posting import setup as pdf_setup


def setup(monkeypatch,*,empty=True,enabled=True,kind='一般（非医療）',human=None):
    runtime,ui,_,service,db,ledger,ai,parent=pdf_setup(monkeypatch,shared=False)
    db.svc=None  # Existing read-only DB facade; no Google client in this fixture.
    key=next(k for k,r in service.store.load()['pages'].items() if r['units'])
    value=service.store.load();record=value['pages'][key]
    record['page'].update(automatic_classification='unknown',automatic_reason='privacy_unresolved',human_page_kind=human)
    record['page']['review_identity']=review_identity(record['page'])
    if empty:record.update(status='observed',units={},analysis={},authority={})
    value['generation']+=1;service.store.save(value)
    from app.receipt_purpose_owner import stage
    entry=make_pdf_case(service,'pdf_metadata',key);stage(runtime,entry,ordinary_question=True)
    ui.register_case(entry,dict(action='種類を確認',kind=kind))
    config=dict(schema=application.SCHEMA,approval_reference='Synthetic offline metadata only; no real approval')
    runtime.pdf_metadata_application=config if enabled else None
    value=deepcopy(runtime.owner.store.value);value[KEY]['financial_write_enabled']=False;runtime.owner.store.save(value)
    runtime.native_apply=runtime.owner.financial_apply=False
    opened=[]
    def runner(current,current_db,*,apply):
        from app.receipt_hosted_writer import ReadOnlyFinancialDB
        from app.pdf_intake_runner import PageIntake
        assert current is service and apply and type(current_db) is ReadOnlyFinancialDB
        def denied(*_):pytest.fail('No AI, proof, source bytes or financial writes for kind answers')
        opened.append(True)
        return PageIntake(current.store,denied,current_db,None,denied)
    monkeypatch.setattr('app.receipt_pdf_posting.open_runner',runner)
    return runtime,ui,entry,service,db,ledger,ai,parent,opened


@pytest.mark.parametrize('kind,expected',[('一般（非医療）','general_receipt'),('医療','medical'),('給与','payroll'),('判断不可','unknown')])
def test_one_registration_native_CAS_readback_same_case_without_AI_or_finance(monkeypatch,kind,expected):
    runtime,ui,entry,service,db,ledger,ai,parent,opened=setup(monkeypatch,kind=kind)
    before=deepcopy(service.store.load());accounting=deepcopy(db.data);root_parent=deepcopy(parent.value)
    answer=runtime.register(entry['request_id'])
    assert answer['state']=='検証済み・未記帳' and answer['financial_write_count']==0 and answer['posting_authority'] is False
    after=service.store.load();key=entry['native_ref']['key'];page=after['pages'][key]['page']
    assert page['human_page_kind']==expected and page['authority_revision']==before['pages'][key]['page']['authority_revision']+1
    assert page['source']==before['pages'][key]['page']['source'] and page['stable_page_identity']==before['pages'][key]['page']['stable_page_identity']
    assert page['automatic_classification']=='unknown' and after['pages'][key]['authority']=={}
    expected_registry=deepcopy(before);expected_registry['generation']+=1;expected_registry['pages'][key]['page']=page
    assert after==expected_registry and len(opened)==1
    request=runtime.owner.read()['requests'][entry['request_id']];check_request(request,entry['request_id'])
    assert request['application']['phase']=='complete' and json.loads(runtime.review.read(entry['request_id'])['row'][8])==answer
    native=deepcopy(after);root=runtime.owner.store.transport.read()
    with pytest.raises(StateError):runtime.register(entry['request_id'])
    assert service.store.load()==native and runtime.owner.store.transport.read()==root
    assert db.data==accounting and parent.value==root_parent and not db.writes and ledger.calls==ai.analyze_receipt.call_count==0


def test_default_off_preserves_validation_only_and_native_payload(monkeypatch):
    runtime,_,entry,service,db,ledger,ai,_,opened=setup(monkeypatch,enabled=False)
    before=deepcopy(service.store.load());answer=runtime.register(entry['request_id'])
    assert answer['financial_write_count']==0 and service.store.load()==before and not opened
    assert 'application' not in runtime.owner.read()['requests'][entry['request_id']]
    assert not db.writes and ledger.calls==ai.analyze_receipt.call_count==0


def test_existing_units_are_preserved_and_changed_kind_is_held(monkeypatch):
    runtime,_,entry,service,db,ledger,ai,_,opened=setup(monkeypatch,empty=False)
    before=deepcopy(service.store.load());answer=runtime.register(entry['request_id'])
    assert answer['state']=='保留' and answer['issues']==['native_validation_required']
    assert service.store.load()==before and not opened and not db.writes and ledger.calls==ai.analyze_receipt.call_count==0


@pytest.mark.parametrize('fault',['write_before_delivery','write_after_delivery','finish_after_delivery','source_changed'])
def test_unknown_delivery_or_source_change_never_replays_native_save(monkeypatch,fault):
    runtime,_,entry,service,db,ledger,ai,_,opened=setup(monkeypatch);writes=[]
    replace=service.store.io.replace_versioned
    def uncertain(*args):
        writes.append(True)
        if fault=='write_before_delivery':raise TimeoutError()
        replace(*args)
        if fault=='write_after_delivery':raise TimeoutError()
    service.store.io.replace_versioned=uncertain
    if fault=='finish_after_delivery':
        finish=runtime.review.finish
        def lost(*args):finish(*args);raise TimeoutError()
        runtime.review.finish=lost
    if fault=='source_changed':
        metadata=service.read_metadata
        def changed(sid):
            answer=metadata(sid);answer['version']='999';return answer
        service.read_metadata=changed
    if fault=='source_changed':
        assert runtime.register(entry['request_id'])['state']=='保留'
        assert not writes and not opened
    else:
        with pytest.raises((StateError,TimeoutError)):runtime.register(entry['request_id'])
        with pytest.raises(StateError):ReceiptOwner(runtime.owner.store)
        assert len(writes)==1
    saved=deepcopy(service.store.load());count=len(writes)
    with pytest.raises(StateError):runtime.register(entry['request_id'])
    assert service.store.load()==saved and len(writes)==count and not db.writes and ledger.calls==ai.analyze_receipt.call_count==0


@pytest.mark.parametrize('chosen',['general_receipt','medical','payroll','unknown'])
def test_empty_kind_update_changes_only_three_page_attributes(monkeypatch,chosen):
    _,_,entry,service,*_=setup(monkeypatch);before=service.store.load()['pages'][entry['native_ref']['key']]
    after=application.change(before,chosen);expected=deepcopy(before)
    expected['page'].update(human_page_kind=chosen,authority_revision=before['page']['authority_revision']+1)
    expected['page']['review_identity']=review_identity(expected['page'])
    assert after==expected


def test_same_answer_never_changes_owned_units_analysis_or_native_generation(monkeypatch):
    runtime,_,entry,service,db,ledger,ai,_,opened=setup(monkeypatch,empty=False,human='general_receipt')
    before=deepcopy(service.store.load());answer=runtime.register(entry['request_id'])
    assert answer['state']=='検証済み・未記帳' and answer['financial_write_count']==0
    assert service.store.load()==before and not opened and not db.writes and ledger.calls==ai.analyze_receipt.call_count==0
    assert runtime.owner.read()['requests'][entry['request_id']]['application']['phase']=='complete'


def test_config_is_explicit_default_off_and_never_accepts_legacy_scope():
    assert application.configuration({}) is None
    with pytest.raises(StateError):application.checked_config(dict(schema=application.SCHEMA,approval_reference=''))
    with pytest.raises(StateError):application.configuration(dict(GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps({
        application.KEY:dict(schema=application.SCHEMA,approval_reference='synthetic'), 'review_pdf_posting':{}})))


def test_next_native_scan_recognizes_exact_completed_answer_without_reprojection(monkeypatch):
    from types import SimpleNamespace
    from app.receipt_scan_pdf_reviews import UnifiedPDFProjection
    runtime,ui,entry,service,db,ledger,ai,_,_=setup(monkeypatch)
    runtime.register(entry['request_id']);native=deepcopy(service.store.load())
    context=SimpleNamespace(store=service.store,config=dict(registry=service.config))
    source=entry['source'];plans=[dict(source,page_count=3)]
    projection=UnifiedPDFProjection(runtime,context,plans)
    projection.pending(entry['native_ref']['key'])
    root=runtime.owner.store.transport.read();calls=deepcopy(ui.calls)
    assert projection.flush()==0 and service.store.load()==native and runtime.owner.store.transport.read()==root
    assert ui.calls==calls and not db.writes and ledger.calls==ai.analyze_receipt.call_count==0
    # A different after-image must not be accepted as that completed answer.
    value=service.store.load();value['pages'][entry['native_ref']['key']]['page']['processing_status']='changed'
    value['generation']+=1;service.store.save(value)
    with pytest.raises(StateError):projection.flush()


def test_pending_native_unit_is_not_closed_by_an_unchanged_kind(monkeypatch):
    _,_,entry,service,*_=setup(monkeypatch,empty=False,human='general_receipt')
    before=service.store.load()['pages'][entry['native_ref']['key']]
    unit=next(iter(before['units'].values()));unit['intent']=dict(status='started')
    with pytest.raises(StateError,match='unknown_no_retry'):application.change(before,'general_receipt')


@pytest.mark.parametrize('sensitive',['medical','payroll'])
def test_prior_sensitive_kind_cannot_be_erased_via_unknown_then_general(monkeypatch,sensitive):
    _,_,entry,service,*_=setup(monkeypatch)
    before=service.store.load()['pages'][entry['native_ref']['key']]
    before['page']['human_page_kind']=sensitive;before['page']['review_identity']=review_identity(before['page'])
    for chosen in {'general_receipt','medical','payroll','unknown'}-{sensitive}:
        with pytest.raises(ValueError):application.change(before,chosen)
    assert application.change(before,sensitive)==before
