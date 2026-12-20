"""Private observation reuse; invented bytes, no AI or financial network."""
from copy import deepcopy
from io import BytesIO
from unittest.mock import Mock

import pytest
from PIL import Image

from app import receipt_text_extraction as text, page_receipt_ai as ai
from app.medical_receipt_privacy import _StructuredOcrToken
from app.page_receipt_model import PageUnit
from app.receipt_privacy_gate import ReceiptPrivacyBlocked, evaluate_receipt_privacy
from test_pdf_intake_authority import page, RAW


def observation(value='レシート 商品 小計 1000円 現金 1000円', *, complete=True):
    token = _StructuredOcrToken(value, 1, 0, 0, 100, 10, 95, (1, 1, 1, 5))
    return text._ReceiptTextExtraction('extracted', 'image_ocr', value, (token,), complete)


def png():
    stream = BytesIO()
    Image.new('RGB', (100, 100), 'white').save(stream, format='PNG')
    return stream.getvalue()


def test_actual_permission_reuses_ocr_but_reloads_source_on_each_reading(monkeypatch):
    extract = Mock(return_value=observation())
    monkeypatch.setattr(text, '_extract_receipt_text_uncached', extract)
    p = PageUnit.model_validate(page(classification='normal'))
    current = Mock(return_value=p); source = Mock(return_value=RAW)
    for _ in range(2):  # independent reading / retry must have a fresh scope
        result = ai.authorize_payload(p, png(), current_page=current, load_source=source,
                                      load_grant=Mock(side_effect=AssertionError('no human override')))
        assert result['basis'] == 'automatic_normal'
        assert text._PERMISSION_TEXT.get() is None
    assert extract.call_count == source.call_count == current.call_count == 2


@pytest.mark.parametrize('value', ['診療 領収書 患者負担額 3,250円', '給与明細 基本給 支給額', 'unresolved'])
def test_sensitive_or_unknown_is_still_blocked_and_scope_discarded(monkeypatch, value):
    monkeypatch.setattr(text, '_extract_receipt_text_uncached', Mock(return_value=observation(value)))
    p = PageUnit.model_validate(page(classification='normal'))
    with pytest.raises(ReceiptPrivacyBlocked):
        ai.authorize_payload(p, png(), current_page=lambda *_: p, load_source=lambda *_: RAW,
                             load_grant=lambda *_: pytest.fail('no override'))
    assert text._PERMISSION_TEXT.get() is None


@pytest.mark.parametrize('result', [observation(complete=False),
                                   text._ReceiptTextExtraction('extraction_failed', 'image_ocr', None)])
def test_incomplete_or_failed_observations_are_never_reused(monkeypatch, result):
    extract = Mock(return_value=result)
    monkeypatch.setattr(text, '_extract_receipt_text_uncached', extract)
    @text._one_permission_text
    def read():
        text._extract_receipt_text(b'one', 'image/png')
        text._extract_receipt_text(b'one', 'image/png')
    read()
    assert extract.call_count == 2 and text._PERMISSION_TEXT.get() is None


def test_exact_bytes_mime_and_one_entry_bound_and_nested_scopes(monkeypatch):
    extract = Mock(return_value=observation())
    monkeypatch.setattr(text, '_extract_receipt_text_uncached', extract)
    @text._one_permission_text
    def read():
        first = text._extract_receipt_text(b'one', 'image/png')
        assert text._extract_receipt_text(b'one', ' IMAGE/PNG ') == first
        assert text._extract_receipt_text(b'two', 'image/png') == first
        assert len(text._PERMISSION_TEXT.get()) == 1
        text._extract_receipt_text(b'one', 'image/png')
        text._extract_receipt_text(b'one', 'image/jpeg')
        text._one_permission_text(lambda: text._extract_receipt_text(b'one', 'image/png'))()
        assert len(text._PERMISSION_TEXT.get()) == 1
    read()
    assert extract.call_count == 5
    text._extract_receipt_text(b'one', 'image/png')
    assert extract.call_count == 6 and text._PERMISSION_TEXT.get() is None


def test_cached_text_cannot_override_known_sensitive_provenance(monkeypatch):
    monkeypatch.setattr(text, '_extract_receipt_text_uncached', lambda *_: observation())
    @text._one_permission_text
    def check():
        assert evaluate_receipt_privacy(b'one', 'image/png').gemini_allowed
        restricted = evaluate_receipt_privacy(b'one', 'image/png', known_source_classification='medical')
        assert not restricted.gemini_allowed
    check()


def test_exception_discards_private_observation(monkeypatch):
    monkeypatch.setattr(text, '_extract_receipt_text_uncached', lambda *_: observation())
    @text._one_permission_text
    def fail():
        text._extract_receipt_text(b'one', 'image/png')
        raise RuntimeError('synthetic')
    with pytest.raises(RuntimeError): fail()
    assert text._PERMISSION_TEXT.get() is None


@pytest.mark.parametrize('change', ['none', 'version', 'missing_version', 'race', 'location', 'download_failure'])
def test_source_cache_preserves_two_fresh_metadata_reads_and_invalidates(monkeypatch, change):
    from app.pdf_intake_production import Context
    from app import google_clients
    from app.drive_run_state import StateError
    context = Context.__new__(Context)
    context.config = {'registry': {'inbox_id': 'inbox', 'processed_id': 'processed'}}
    meta = dict(id='source', mimeType='application/pdf', parents=['inbox'],
                version='1', size=str(len(RAW)), trashed=False)
    api = Mock(); api.files().get().execute.side_effect = lambda **_: deepcopy(meta)
    monkeypatch.setattr(google_clients, 'read_only_drive_service', lambda: api)
    download = Mock(return_value=RAW)
    monkeypatch.setattr(google_clients, 'download_drive_file', download)
    if change == 'missing_version': meta.pop('version')
    assert context.source('source') == RAW
    if change == 'version': meta['version'] = '2'
    if change == 'location': meta['parents'] = ['other']
    if change == 'download_failure':
        meta['version'] = '2'; download.side_effect = OSError('synthetic')
    if change == 'race':
        other = dict(meta, version='2')
        api.files().get().execute.side_effect = [deepcopy(meta), other]
    if change in {'race', 'location', 'download_failure'}:
        with pytest.raises((StateError, OSError)): context.source('source')
        assert getattr(context, '_source_observation', None) is None
    else:
        assert context.source('source') == RAW
        assert download.call_count == (1 if change == 'none' else 2)
        assert api.files().get().execute.call_count == 4


@pytest.mark.parametrize('raises', [False, True])
def test_process_discards_original_even_when_projection_retains_context(monkeypatch, raises):
    from types import SimpleNamespace
    from app import pdf_intake_production as production
    context = SimpleNamespace(_source_observation=({'id': 'invented'}, RAW))
    def operation(*a, **kw):
        if raises: raise RuntimeError('synthetic')
        return {'written': 0}
    monkeypatch.setattr(production, '_process', operation)
    if raises:
        with pytest.raises(RuntimeError): production.process(context, None, [], apply=False)
    else:
        assert production.process(context, None, [], apply=False) == {'written': 0}
    assert context._source_observation is None
