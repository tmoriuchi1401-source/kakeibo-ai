"""Existing hosted/column/native flow; inbox, AI and finance remain unreachable."""
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock
import json

import pytest

from app import receipt_pending_only as only
from app.drive_run_state import StateError
from test_daily_history_correction import connected


def env():
    return dict(RECEIPT_EXISTING_REVIEW_ONLY='true', GITHUB_EVENT_NAME='workflow_dispatch',
        GITHUB_RUN_ATTEMPT='1', GITHUB_ACTOR='owner', GITHUB_TRIGGERING_ACTOR='owner',
        GITHUB_REPOSITORY='owner/repo', MANUAL_SCOPE='drive_receipts', MANUAL_MODE='apply',
        RECEIPT_HOSTED_REVIEW_BINDING='existing-bound-review', RECEIPT_CONFIRMATION_BINDING='existing-native-binding',
        GOOGLE_RECEIPT_OWNER_TOKEN_JSON='{}')


def scan():
    return dict(sources=[], multipage_sources=[], hosted_receipts=True, existing_review_only=True)


def wire(monkeypatch):
    runtime, transport, ai, port, accounting, service, before, view, grid, form = connected(monkeypatch)
    runtime.history_selection = view
    from app import google_clients, sheets, receipt_hosted
    readonly = object()
    monkeypatch.setattr(google_clients, 'read_only_sheets_service', lambda: readonly)
    monkeypatch.setattr(sheets, 'SheetsDB', lambda sid, service: SimpleNamespace(sid=sid, svc=service))
    def existing(settings, pipeline, sources, request_env):
        from app.receipt_hosted_writer import ReadOnlyFinancialDB
        assert isinstance(pipeline.db, ReadOnlyFinancialDB)
        assert pipeline.db.svc is readonly and sources == []
        with pytest.raises(StateError):
            pipeline.db.append('支出明細', [['unreachable synthetic write']])
        return runtime
    monkeypatch.setattr(receipt_hosted, 'open_pipeline', existing)
    return runtime, transport, ai, port, accounting, service, before, grid


def test_real_history_selection_column_registration_and_validator_without_inbox_or_finance(monkeypatch):
    runtime, transport, ai, port, accounting, service, before, grid = wire(monkeypatch)
    native_before = before(); drafts = deepcopy(grid.data)
    settings = SimpleNamespace(spreadsheet_id='source')
    first = only.run(settings, env(), scan(), apply=True)
    assert first == dict(found=0, written=0, needs_review=1, review=0, failure=0, financial_write_count=0)
    entry = json.loads(port.state['cases'][1][4]); case_uuid = entry['request_id']
    assert all(grid.data[k] == v for k, v in drafts.items())
    port.register_case(entry, dict(merchant='corrected synthetic merchant'))
    result = only.run(settings, env(), scan(), apply=True)
    assert result['review'] == 1 and result['written'] == result['financial_write_count'] == 0
    assert len(port.state['cases']) == 2 and list(runtime.owner.read()['requests']) == [case_uuid]
    finished = json.loads(port.read(case_uuid)['row'][8])
    assert finished['state'] == '検証済み・未記帳' and finished['issues'] == []
    assert finished['financial_write_count'] == 0
    assert before() == native_before and not service.db.calls
    assert accounting.calls == ai.analyze_receipt.call_count == 0


def test_existing_mode_does_not_stage_unrelated_originals_or_followups(monkeypatch):
    runtime, _, _, _, _, _, _, _=wire(monkeypatch)
    from app import receipt_intake_application
    followup=Mock(side_effect=AssertionError('new source followup forbidden'))
    monkeypatch.setattr(receipt_intake_application,'stage_followups',followup)
    original=runtime.purpose_services._get
    def service(name):
        assert name!='sources', 'unrelated source admission must not run'
        return original(name)
    monkeypatch.setattr(runtime.purpose_services,'_get',service)
    assert only.run(SimpleNamespace(spreadsheet_id='source'),env(),scan(),apply=True)['written']==0
    followup.assert_not_called()


@pytest.mark.parametrize('field,value', [('GITHUB_EVENT_NAME','schedule'), ('GITHUB_RUN_ATTEMPT','2'),
    ('GITHUB_ACTOR','other'), ('GITHUB_TRIGGERING_ACTOR','other'), ('MANUAL_SCOPE','core'),
    ('MANUAL_MODE','preview'), ('RUNNER_DEBUG','1'), ('RECEIPT_HOSTED_REVIEW_BINDING',''),
    ('RECEIPT_CONFIRMATION_BINDING',''),
    ('RECEIPT_EXISTING_REVIEW_ONLY','unknown'), ('RECEIPT_REVIEW_ONLY_PARENT_SHA256','a'*64),
    ('CARD_EXPENSE_REQUEST','synthetic target'), ('BANK_FIXED_BACKFILL_PLAN','synthetic plan')])
def test_owner_scope_attempt_and_operation_boundaries(field, value):
    with pytest.raises(StateError):
        only.requested(dict(env(), **{field:value}))


@pytest.mark.parametrize('key', ['review_only_plan','review_normal_cutover','review_manual_posting',
    'review_pdf_posting','review_column_cutover','review_source_binding_installation'])
def test_legacy_or_competing_configuration_never_falls_through(key):
    with pytest.raises(StateError):
        only.requested(dict(env(), GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps({key:{}})))


@pytest.mark.parametrize('change', ['source','multipage','marker','hosted','extra','missing','flag'])
def test_changed_empty_plan_is_rejected_before_any_client_or_runtime(monkeypatch, change):
    from app import google_clients, receipt_hosted
    client=Mock(side_effect=AssertionError('client must not open'))
    opener=Mock(side_effect=AssertionError('runtime must not open'))
    monkeypatch.setattr(google_clients,'read_only_sheets_service',client)
    monkeypatch.setattr(receipt_hosted,'open_pipeline',opener)
    value=scan();request=env()
    if change=='source':value['sources']=[{'source_id':'synthetic new inbox source'}]
    if change=='multipage':value['multipage_sources']=[{}]
    if change=='marker':value['existing_review_only']=False
    if change=='hosted':value['hosted_receipts']=False
    if change=='extra':value['review_only']=True
    if change=='missing':value.pop('existing_review_only')
    if change=='flag':request.pop(only.FLAG)
    with pytest.raises(StateError):only.run(object(),request,value,apply=True)
    client.assert_not_called();opener.assert_not_called()


@pytest.mark.parametrize('change', ['native_apply','legacy','financial'])
def test_financial_or_legacy_runtime_stops_before_staging(monkeypatch, change):
    runtime, transport, ai, port, accounting, _, before, _=wire(monkeypatch)
    if change=='native_apply':runtime.native_apply=True
    if change=='legacy':runtime.legacy_migration=True
    if change=='financial':runtime.owner.store.value['receipt_hosted_v1']['financial_write_enabled']=True
    saved=transport.read();original=before()
    with pytest.raises(StateError):only.run(SimpleNamespace(spreadsheet_id='source'),env(),scan(),apply=True)
    assert transport.read()==saved and before()==original and not port.calls
    assert accounting.calls==ai.analyze_receipt.call_count==0


def test_lost_existing_intake_keeps_started_fence_without_resend(monkeypatch):
    runtime, transport, ai, port, accounting, _, before, _=wire(monkeypatch)
    port.lost_after_write=True;original=before();settings=SimpleNamespace(spreadsheet_id='source')
    with pytest.raises(StateError):only.run(settings,env(),scan(),apply=True)
    saved=transport.read();cases=deepcopy(port.state['cases'])
    with pytest.raises(StateError):only.run(settings,env(),scan(),apply=True)
    assert transport.read()==saved and port.state['cases']==cases and port.calls.count('intake')==1
    assert before()==original and accounting.calls==ai.analyze_receipt.call_count==0


def test_parent_prepares_empty_scan_without_sending_owner_to_confirmation_child(monkeypatch, tmp_path):
    from app import production_flow as flow
    request=env();request['RUNNER_TEMP']=str(tmp_path)
    calls=[]
    def child(args, **kwargs):
        assert args[-2:]==['receipts','apply']
        assert json.loads(__import__('pathlib').Path(kwargs['env']['RECEIPT_SCAN_PLAN']).read_text())==scan()
        calls.append(args)
        return SimpleNamespace(returncode=0,stdout=json.dumps(dict(found=0,written=0,needs_review=0,unchanged=0,failure=0)),stderr='')
    monkeypatch.setattr(flow.subprocess,'run',child)
    result=flow.invoke('receipts',apply=True,env=request)
    assert len(calls)==1 and result['written']==0


def test_production_source_selects_only_existing_mode_before_ordinary_clients(monkeypatch, tmp_path):
    from app import production_source as source
    request=env();path=tmp_path/'scan.json';path.write_text(json.dumps(scan()))
    request['RECEIPT_SCAN_PLAN']=str(path)
    for key,value in request.items():monkeypatch.setenv(key,value)
    for name in ['SheetsDB','make_receipt_pipeline','process_inbox','download_drive_file','evaluate_receipt_privacy']:
        monkeypatch.setattr(source,name,Mock(side_effect=AssertionError('ordinary route must be unreachable')))
    called=Mock(return_value={'written':0});monkeypatch.setattr(only,'run',called)
    assert source.receipts(SimpleNamespace(validate=lambda **_:None),apply=True)=={'written':0}
    called.assert_called_once()


def test_default_does_not_parse_or_activate_any_new_path():
    assert only.requested({'GOOGLE_RECEIPT_OWNER_TOKEN_JSON':'opaque non-selected value'}) is False
