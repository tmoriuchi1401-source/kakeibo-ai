"""Old fixed requests and normal inbox coexist without grants or live IO."""
from copy import deepcopy
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app import receipt_normal_scope as scope
from app.drive_run_state import StateError
from app.page_receipt_model import digest
from app.receipt_hosted import KEY, ReceiptOwner
from app.receipt_purpose_owner import review_source_folder
from app.receipt_reimport_production import digest as manifest_digest
from test_receipt_purpose_owner import manual_rig, manual_register, review_only_plan
from test_receipt_shared_sources import fixture, ACTOR
from test_receipt_hosted import RAW


def rig(monkeypatch,*,columns=False,capacity=100):
    runtime, transport, ai, port, db, args, parent, entry, _, _ = manual_rig(monkeypatch)
    if columns:
        from test_receipt_column_layout import ColumnScriptReview
        port=ColumnScriptReview(capacity);runtime.review=port;args['review']=port
    plan = review_only_plan(runtime, entry)
    runtime.process_pending()
    if columns:
        port.register_case(entry,dict(kind='一般（非医療）',date='2026-01-03',merchant='Owner corrected shop',amount=1368,payment='現金'),
            {0:['Product A',1.5,500,'食費','食品','商品','指定なし','採用',False],
             1:['Product B',1,868,'食費','食品','商品','指定なし','採用',False]})
    else:manual_register(port, entry)
    runtime.register(entry['request_id'])
    whole = deepcopy(runtime.owner.store.value)
    owner = 'owner@synthetic.invalid'
    whole['manifest'].update(owner_email=owner, folder_id='synthetic-folder-b')
    before = dict(script_id='synthetic-script-b', deployment_id='synthetic-deployment', owner_email=owner,
                  spreadsheet_id='synthetic-sheet-b', folder_id=whole['manifest']['folder_id'])
    after = dict(before, folder_id='synthetic-normal-inbox')
    old = {entry['request_id']: deepcopy(whole[KEY]['requests'][entry['request_id']])}
    config = dict(schema=scope.SCHEMA, approval_reference='Synthetic approval only',
                  manifest_digest=digest(whole['manifest']), legacy_plan_digest=plan['digest'],
                  legacy_requests_digest=digest(old), before_binding=before, after_binding=after,
                  native_file_id='synthetic-native-file',owner_quiescence_confirmed=True,evidence={k:'a'*64 for k in scope.EVIDENCE})
    from app.receipt_review_column_cutover import pack_archive
    record = dict(phase='complete', config=config, legacy_plan=deepcopy(plan),
                  before_observation_digest='b'*64,before_script_peers_digest='c'*64,legacy_requests_packed=pack_archive(dict(requests_json=json.dumps(old,sort_keys=True,separators=(',',':'),ensure_ascii=True))),
                  readback=dict(binding=deepcopy(after), legacy_requests_digest=digest(old),
                                legacy_plan_digest=plan['digest'], observations_digest='b'*64,script_peers_digest='c'*64,verified=True, financial_write_count=0))
    whole[KEY].pop('review_only_plan')
    whole[scope.HISTORY] = {digest(config): record}
    # Reuse the actual existing Script's private store pointer and its reader.
    _, shared, *_ = fixture()
    shared['actor_email'] = owner
    for binding in shared['bindings']:
        for permission in binding['metadata']['permissions']:
            if permission['emailAddress'] == ACTOR:
                permission['emailAddress'] = owner
    shared.pop('digest'); shared['digest'] = digest(shared)
    whole['receipt_shared_source_bindings_v1'] = shared
    runtime.owner.store.expected_digest = manifest_digest(whole['manifest'])
    runtime.owner.store.save(whole)
    transport.binding = SimpleNamespace(file_id='synthetic-native-file')
    port.bootstrap_transport = transport
    port.state['config'] = dict(enabled=True, folder_id=after['folder_id'], owner_email=owner,
        repository='tmoriuchi1401-source/kakeibo-ai', script_id=after['script_id'], spreadsheet_id=after['spreadsheet_id'])
    port.state.setdefault('properties', {})['RECEIPT_REVIEW_CONFIG_JSON'] = json.dumps(port.state['config'], separators=(',', ':'))
    port.state.setdefault('properties', {})['RECEIPT_REVIEW_SHARED_SOURCES_JSON'] = json.dumps(dict(
        schema='receipt_shared_source_bindings_v1', native_file_id=transport.binding.file_id, digest=shared['digest']))
    source = entry['source']
    port.state['drive_metadata_by_id'] = {source['source_id']: dict(id=source['source_id'],
        version=source['version'], mimeType=source['mime_type'], trashed=False,
        parents=[before['folder_id']], owners=[dict(emailAddress=owner)])}
    port.state['drive_bytes_by_id'] = {source['source_id']: list(RAW)}
    settings = SimpleNamespace(spreadsheet_id=whole['manifest']['spreadsheet_id'],
                               receipt_drive_folder_id=after['folder_id'])
    return runtime, transport, ai, port, db, parent, entry, settings, record


def script_verify(port, rid):
    return port.call(dict(action='registration_status', request_id=rid, verify_source=True))


def test_completed_archive_keeps_old_case_uuid_inputs_and_source_checks_in_both_readers(monkeypatch):
    runtime, _, ai, port, db, parent, entry, settings, record = rig(monkeypatch)
    ui = lambda: {k: deepcopy(port.state[k]) for k in ('cases', 'requests', 'ui', 'properties')}
    before = deepcopy((runtime.owner.store.value, ui(), db.rows, parent.value))
    state = ReceiptOwner(runtime.owner.store).read()
    assert digest({entry['request_id']: state['requests'][entry['request_id']]}) == record['config']['legacy_requests_digest']
    assert review_source_folder(settings, runtime.owner.store, {}) == settings.receipt_drive_folder_id
    assert review_source_folder(settings, runtime.owner.store, {}, entry['source']) == record['config']['before_binding']['folder_id']
    assert script_verify(port, entry['request_id'])['source_verified'] is True
    assert (runtime.owner.store.value, ui(), db.rows, parent.value) == before
    assert db.calls == ai.analyze_receipt.call_count == 0


def test_archive_does_not_extend_legacy_scope_to_new_sources_or_stale_temporary_configuration(monkeypatch):
    runtime, _, _, _, _, _, entry, settings, record = rig(monkeypatch)
    new = dict(entry['source'], source_id='new-unrelated-source', sha256='e'*64)
    assert review_source_folder(settings, runtime.owner.store, {}, new) == settings.receipt_drive_folder_id
    stale = dict(GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(dict(review_only_plan=record['legacy_plan'])))
    with pytest.raises(StateError, match='plan_changed'):
        review_source_folder(settings, runtime.owner.store, stale)
    for field in ('version', 'sha256', 'mime_type', 'classification', 'source_id'):
        changed = dict(entry['source']); changed[field] = 'different'
        with pytest.raises(StateError):
            review_source_folder(settings, runtime.owner.store, {}, changed)


@pytest.mark.parametrize('intake_application',[False,True])
def test_actual_pipeline_factory_uses_normal_receiver_and_retains_exact_old_source_scope(monkeypatch,intake_application):
    from app import receipt_hosted as hosted
    runtime, _, ai, port, db, _, entry, settings, record = rig(monkeypatch)
    verify = Mock()
    monkeypatch.setattr('app.production_flow.verify_execution_boundary', Mock())
    monkeypatch.setattr('app.receipt_confirmation_production.open_context',
        lambda *_args, **_kwargs: (settings, runtime.owner.store, db, verify))
    opened = Mock(return_value=port)
    monkeypatch.setattr('app.receipt_hosted_review.open_review', opened)
    monkeypatch.setattr(hosted, 'production_authority', lambda *_: runtime.writer.authority)
    monkeypatch.setattr('app.receipt_purpose_owner.open_services', lambda *_: runtime.purpose_services)
    env = dict(RUNNER_ENVIRONMENT='github-hosted', RUNNER_OS='Linux')
    from app.receipt_intake_application import KEY as intake_key,SCHEMA as intake_schema
    config=dict(schema=intake_schema,approval_reference='Synthetic metadata configuration') if intake_application else None
    if config:env['GOOGLE_RECEIPT_OWNER_TOKEN_JSON']=json.dumps({intake_key:config})
    actual = hosted.open_pipeline(settings, runtime.pipeline, [], env)
    assert actual.legacy_migration is False and actual.native_apply is False
    assert actual.intake_application==config
    assert opened.call_args.args[-1] == settings.receipt_drive_folder_id
    assert actual.verify_source(entry['source']) is True
    assert verify.call_args.args[-1] == record['config']['before_binding']['folder_id']
    new = dict(entry['source'], source_id='new-unrelated-source', sha256='e'*64)
    assert actual.verify_source(new) is True
    assert verify.call_args.args[-1] == settings.receipt_drive_folder_id
    assert db.calls == ai.analyze_receipt.call_count == 0


@pytest.mark.parametrize('change', ['started', 'empty', 'key', 'plan', 'manifest', 'request',
    'native_request', 'readback', 'folder', 'principal', 'live_plan', 'invalid_financial', 'stopped','malformed_posting','null_posting'])
def test_incomplete_or_altered_archive_fences_owner_and_script_before_source_read(monkeypatch, change):
    runtime, _, ai, port, db, _, entry, settings, record = rig(monkeypatch)
    value = deepcopy(runtime.owner.store.value)
    archive = value[scope.HISTORY]; key = next(iter(archive)); r = archive[key]
    if change == 'started': r['phase'] = 'started'
    if change == 'empty': archive.clear()
    if change == 'key': archive['0'*64] = archive.pop(key)
    if change == 'plan': r['legacy_plan']['entries'][0]['source']['version'] = '99'
    if change == 'manifest': value['manifest']['folder_id'] = 'different-historical-folder'
    if change == 'request': value[KEY]['requests'][entry['request_id']]['entry_digest'] = '0'*64
    if change == 'native_request': value[KEY]['requests'][entry['request_id']]['snapshot_digest'] = '0'*64
    if change == 'readback': r['readback']['verified'] = False
    if change == 'folder': r['config']['after_binding']['folder_id'] = r['config']['before_binding']['folder_id']
    if change == 'principal': r['config']['after_binding']['owner_email'] = 'other@synthetic.invalid'
    if change == 'live_plan': value[KEY]['review_only_plan'] = record['legacy_plan']
    if change == 'invalid_financial': value[KEY]['financial_write_enabled'] = 'true'
    if change == 'stopped': value[KEY]['stopped'] = True
    if change == 'malformed_posting': value[KEY]['requests'][entry['request_id']]['posting']=dict(schema='arbitrary',phase='complete')
    if change == 'null_posting': value[KEY]['requests'][entry['request_id']]['posting']=None
    if change not in {'empty', 'key'}:
        # Recompute public digests so changed content reaches the inner checks.
        if change == 'request':
            selected = {entry['request_id']: value[KEY]['requests'][entry['request_id']]}
            r['config']['legacy_requests_digest'] = digest(selected)
            r['readback']['legacy_requests_digest'] = digest(selected)
            from app.receipt_review_column_cutover import pack_archive
            r['legacy_requests_packed']=pack_archive(dict(requests_json=json.dumps(selected,sort_keys=True,separators=(',',':'),ensure_ascii=True)))
        archive[digest(r['config'])] = archive.pop(key)
    runtime.owner.store.value = value
    # Do not let a storage double's schema validation mask the consumer checks.
    port.bootstrap_transport = SimpleNamespace(binding=SimpleNamespace(file_id='synthetic-native-file'),
        read=lambda: json.dumps(value).encode())
    pointer = json.loads(port.state['properties']['RECEIPT_REVIEW_SHARED_SOURCES_JSON'])
    pointer['native_file_id'] = port.bootstrap_transport.binding.file_id
    port.state['properties']['RECEIPT_REVIEW_SHARED_SOURCES_JSON'] = json.dumps(pointer)
    with pytest.raises(StateError): ReceiptOwner(runtime.owner.store).read()
    with pytest.raises(StateError): review_source_folder(settings, runtime.owner.store, {}, entry['source'])
    with pytest.raises(StateError): script_verify(port, entry['request_id'])
    assert db.calls == ai.analyze_receipt.call_count == 0


@pytest.mark.parametrize('change', ['folder', 'version', 'hash', 'owner'])
def test_changed_original_still_fails_even_with_a_valid_historical_archive(monkeypatch, change):
    runtime, _, ai, port, db, _, entry, _, _ = rig(monkeypatch)
    metadata = port.state['drive_metadata_by_id'][entry['source']['source_id']]
    if change == 'folder': metadata['parents'] = ['synthetic-normal-inbox']
    if change == 'version': metadata['version'] = '999'
    if change == 'owner': metadata['owners'] = [dict(emailAddress='other@synthetic.invalid')]
    if change == 'hash': port.state['drive_bytes_by_id'][entry['source']['source_id']] = list(b'Changed synthetic bytes')
    with pytest.raises(StateError, match='source_mismatch'): script_verify(port, entry['request_id'])
    assert db.calls == ai.analyze_receipt.call_count == 0


def test_retained_request_base_allows_only_the_existing_separately_authorized_typed_posting_append(monkeypatch):
    from test_receipt_manual_posting import rig as posting_rig
    from app import receipt_manual_posting as posting
    from app.receipt_normal_cutover import approval_configuration,record,proof,peers
    runtime,native,plan,args,_,db,_,ai,_,_=posting_rig(monkeypatch)
    before=deepcopy(native.value);old_plan=deepcopy(before[KEY]['review_only_plan'])
    binding=dict(script_id='synthetic-script-b',deployment_id='synthetic-deployment',owner_email=before['manifest']['owner_email'],
        spreadsheet_id='synthetic-sheet-b',folder_id=before['manifest']['folder_id'])
    config=approval_configuration(native,binding,'synthetic-normal-inbox',{k:'a'*64 for k in scope.EVIDENCE},
        'Synthetic scope approval only',owner_quiescence_confirmed=True)
    archived=record(before,config,{},'complete',script_peers_digest='b'*64);archived['readback']=proof(archived)
    # Existing synthetic financial operator only. The scope reader is installed
    # after it, retaining the exact old base and its append-only typed history.
    assert posting.post(native,plan,**args)['written']==1
    writes=db.calls;value=deepcopy(native.value);value[KEY].pop('review_only_plan');value[scope.HISTORY]={digest(config):archived};native.save(value)
    assert scope.completed(native.value)['legacy_plan']==old_plan
    assert ReceiptOwner(native).read()['requests'][old_plan['entries'][0]['request_id']]['posting']['phase']=='complete'
    assert db.calls==writes and ai.analyze_receipt.call_count==0
    value=deepcopy(native.value);value[KEY]['requests'][old_plan['entries'][0]['request_id']]['result']['issues'].append('changed original result')
    native.save(value)
    with pytest.raises(StateError):ReceiptOwner(native).read()
