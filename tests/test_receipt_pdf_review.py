"""Actual Script registration + native PDF reader; no real/private inputs."""
from copy import deepcopy
import json

import pytest

from app.drive_run_state import StateError
from app.page_receipt_model import digest
from app.receipt_pdf_review import PDFReviews
from app.receipt_purpose_owner import NativePurposeServices, make_pdf_case
from test_receipt_purpose_owner import rig, register
from test_receipt_hosted import restored
from test_pdf_intake_runner import rig as pdf_rig
from test_pdf_intake_authority import page
from test_pdf_intake_authority import RAW as PDF_RAW


def setup_pdf(monkeypatch, kind='pdf_metadata',item_count=None,classification='unknown'):
    runtime, transport, ai, port, accounting, args, parent, _, _, _ = rig(monkeypatch)
    runner, key, uid, db = pdf_rig(classification,item_count=item_count)
    source = runner.store.load()['pages'][key]['page']['source']
    # Complete the same source inventory, without observing originals or AI.
    for number in (1, 3):
        runner.store.register(page(number, source_id=source['source_file_id']))
    config = dict(inbox_id='historical-pdf-inbox', processed_id='historical-pdf-processed',
                  owner_digest=digest('synthetic-owner@example.invalid'))
    metadata = dict(id=source['source_file_id'], mimeType='application/pdf', parents=[config['inbox_id']],
                    version='17', size='123', trashed=False, sha256Checksum=source['source_content_hash'],
                    owners=[dict(emailAddress='synthetic-owner@example.invalid')])
    # Actual receiver hashes the fetched original, rather than trusting the
    # new Python adapter or a stale image-only fixture's bytes/folder.
    monkeypatch.setattr('test_receipt_hosted_connection.RAW', PDF_RAW)
    port.state['config'] = dict(folder_id=config['inbox_id'], owner_email=metadata['owners'][0]['emailAddress'])
    service = PDFReviews(runner.store, lambda _: deepcopy(metadata), config)
    native_key = source['source_file_id'] if kind == 'pdf_structure' else uid if kind == 'pdf_accounting' else key
    entry = make_pdf_case(service, kind, native_key)
    runtime.purpose_services = NativePurposeServices(pdf=service)
    args['purpose_services'] = runtime.purpose_services
    return runtime, transport, ai, port, accounting, args, parent, service, entry, db, metadata


@pytest.mark.parametrize('kind,values', [
    ('pdf_metadata', dict(action='種類を確認', kind='医療')),
    ('pdf_metadata', dict(action='種類を確認', kind='一般（非医療）')),
    ('pdf_structure', dict(partition='[[1,2],[3]]')),
])
def test_same_script_one_registration_validates_exact_page_source_and_never_grants_ai_or_write(monkeypatch, kind, values):
    runtime, transport, ai, port, accounting, args, parent, service, entry, db, _ = setup_pdf(monkeypatch, kind)
    assert entry['source']['version'] == '17' and not entry['hold_reason']
    before = deepcopy((service.store.load(), db.data, parent.value))
    runtime.stage_native(entry)
    rid = register(port, entry, values)
    frozen = deepcopy(port.read(rid))
    result = restored(runtime, transport, args).register(rid)
    assert result['state'] == '検証済み・未記帳' and result['financial_write_count'] == 0
    assert result['posting_authority'] is False
    assert port.read(rid)['row'][:7] == frozen['row'][:7]
    assert (service.store.load(), db.data, parent.value) == before
    assert accounting.calls == ai.analyze_receipt.call_count == len(db.writes) == 0
    with pytest.raises(StateError, match='registration_binding'):
        restored(runtime, transport, args).register(rid)
    assert port.calls.count('claim') == 1


@pytest.mark.parametrize('change', ['version', 'checksum', 'owner', 'parent', 'missing_checksum'])
def test_changed_original_never_becomes_an_editable_case(monkeypatch, change):
    runtime, _, _, port, _, _, _, service, entry, _, metadata = setup_pdf(monkeypatch)
    if change == 'version':
        # A newer original cannot be silently adopted by an existing entry.
        metadata['version'] = '18'
        with pytest.raises(StateError, match='source_changed'):runtime.stage_native(entry)
    else:
        if change == 'checksum':metadata['sha256Checksum'] = '0' * 64
        if change == 'owner':metadata['owners'][0]['emailAddress'] = 'other@example.invalid'
        if change == 'parent':metadata['parents'] = ['unrelated-inbox']
        if change == 'missing_checksum':metadata.pop('sha256Checksum')
        if change == 'owner':
            held = make_pdf_case(service, 'pdf_metadata', entry['native_ref']['key'])
            assert held['source'] is None and 'registration_owner_binding_required' in held['hold_reason']
            with pytest.raises(StateError, match='source_changed'):runtime.stage_native(entry)
        else:
            with pytest.raises(StateError, match='source_changed'):
                make_pdf_case(service, 'pdf_metadata', entry['native_ref']['key'])
    assert port.calls.count('intake') == 0 and not runtime.owner.read()['requests']


def test_metadata_race_and_lost_response_do_not_create_authority_or_repeat_claim(monkeypatch):
    runtime, transport, _, port, _, args, parent, service, entry, db, metadata = setup_pdf(monkeypatch)
    runtime.stage_native(entry)
    rid = register(port, entry, dict(action='種類を確認', kind='一般（非医療）'))
    before = deepcopy((service.store.load(), db.data, parent.value))
    service.read_metadata = lambda _: (_ for _ in ()).throw(TimeoutError())
    with pytest.raises(TimeoutError):runtime.register(rid)
    row = port.read(rid)['row']
    assert row[7] == '結果不明・照合待ち' and json.loads(row[8])['financial_write_count'] is None
    with pytest.raises(StateError, match='unknown_no_retry'):restored(runtime, transport, args)
    assert port.calls.count('claim') == 1
    assert (service.store.load(), db.data, parent.value) == before


@pytest.mark.parametrize('raw', ['[[1,2]]', '[[1,2],[2,3]]', '[[2,1],[3]]', '[[true,2,3]]', '[1,2,3]', ''])
def test_incomplete_or_reordered_grouping_preserves_snapshot_and_requests_correction(monkeypatch, raw):
    runtime, transport, _, port, _, args, _, service, entry, db, _ = setup_pdf(monkeypatch, 'pdf_structure')
    before = deepcopy(service.store.load());runtime.stage_native(entry)
    rid = register(port, entry, dict(partition=raw))
    result = restored(runtime, transport, args).register(rid)
    assert result['issues'] == ['native_validation_required']
    assert service.store.load() == before and not db.writes
    assert port.read(rid)['row'][5] and port.calls.count('rearm') == 1


def test_unit_accounting_does_not_use_scalar_total_or_metadata_success_as_posting_proof(monkeypatch):
    runtime, _, _, port, _, _, _, service, entry, db, _ = setup_pdf(monkeypatch, 'pdf_accounting')
    assert entry['source']['version'] == '17' and 'unit_item_connection_required' in entry['hold_reason']
    runtime.stage_native(entry)
    with pytest.raises(StateError, match='display_only_hold'):register(port, entry, dict(amount=730))
    assert not db.writes and all(unit['posting_authority'] is None for record in service.store.load()['pages'].values()
                                 for unit in record['units'].values())


def test_native_pdf_factory_reads_ownership_without_constructing_current_inbox_or_cloud_context(monkeypatch):
    from app.receipt_purpose_owner import open_services
    from types import SimpleNamespace
    sentinel = SimpleNamespace();calls = []
    monkeypatch.setattr('app.receipt_pdf_review.open_reviews', lambda env, settings: calls.append((env, settings)) or sentinel)
    def forbidden(*args, **kwargs):pytest.fail('read-only review must not admit a PDF or open Cloud authority')
    monkeypatch.setattr('app.pdf_intake_production.Context', forbidden)
    settings = SimpleNamespace(receipt_drive_folder_id='current-normal-inbox')
    env = dict(PDF_INTAKE_CONFIG_FILE_ID='existing-private-config')
    services = open_services(settings, object(), forbidden, env)
    assert services._get('pdf') is sentinel and services._get('pdf') is sentinel
    assert callable(sentinel.normal_source)
    assert calls == [(env, settings)]
