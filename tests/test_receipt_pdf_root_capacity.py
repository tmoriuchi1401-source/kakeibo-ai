"""Fixed-width PDF projections use the shared Root reader and durable writer."""
from copy import deepcopy
from unittest.mock import MagicMock

import pytest

from app import receipt_pdf_posting as posting
from app import receipt_storage as storage
from app.drive_run_state import DriveStateTransport, StateBinding, StateError
from test_receipt_pdf_posting import financial_args
from test_receipt_storage import js_decode, logical


def test_sized_target_uses_lossless_storage_and_has_exact_physical_size():
    original = logical()
    requests = original['receipt_hosted_v1']['requests']
    request_id = next(iter(requests))
    requests['later_synthetic_request'] = dict(state='complete', untouched='保持😀')
    requests[request_id].update(time='2000-01-01T00:00:00.000Z', hash='0'*64, data='日本\\"😀'*14000)
    changed = deepcopy(original)
    changed['receipt_hosted_v1']['requests'][request_id].update(time='2026-12-28T01:23:45.932Z', hash='a123dcfe'*8)
    fields = ((('time',),24),(('hash',),64))
    projected = storage.encode_root(original,sized_request=request_id,fixed_fields=fields)
    actual = storage.encode_root(changed,sized_request=request_id,fixed_fields=fields)

    assert len(actual[storage.MARKER]['archives'])>=4
    assert actual != projected
    assert len(storage.encoded(actual))==len(storage.encoded(projected))
    assert storage.text_units(storage.encoded(actual))==storage.text_units(storage.encoded(projected))
    assert storage.decode_root(actual)==changed
    outputs, errors = js_decode(actual)
    assert not errors and outputs==[changed]
    ordinary = storage.encode_root(storage.decode_root(actual))
    assert ordinary != actual
    assert storage.decode_root(ordinary)==changed
    outputs, errors = js_decode(ordinary)
    assert not errors and outputs==[changed]


def test_last_oversize_projection_stops_before_any_durable_or_financial_change(monkeypatch):
    values, args = financial_args(monkeypatch,1)
    runtime, bridge, entry, service, db, _, _, parent, _, scope = values
    native = runtime.owner.store
    before = deepcopy((native.payload, bridge.state, service.store.load(), db.data, parent.payload))
    prepare = native.prepare_payload
    stages = []
    edge_intents = []

    def last_too_large(value, **kwargs):
        phase = value['receipt_hosted_v1']['requests'][entry['request_id']]['posting']['phase']
        stages.append(phase)
        payload = prepare(value, **kwargs)
        if phase!='complete':
            return payload
        edge_intents.append(value['receipt_hosted_v1']['requests'][entry['request_id']]['posting'])
        return payload+b' '*(1_000_001-len(payload))

    monkeypatch.setattr(native,'prepare_payload',last_too_large)
    with pytest.raises(StateError,match='^receipt_pdf_posting_root_capacity$'):
        posting.post(runtime,scope,**args)
    assert stages==['writer_started','writer_started','publishing','complete']
    assert (native.payload, bridge.state, service.store.load(), db.data, parent.payload)==before
    assert not db.writes
    final_intent, = edge_intents

    def exactly_at_legacy_limit(value, **kwargs):
        payload = prepare(value, **kwargs)
        return payload+b' '*(1_000_000-len(payload))

    monkeypatch.setattr(native,'prepare_payload',exactly_at_legacy_limit)
    _, payload, size = posting.intent_payload(native,entry['request_id'],final_intent)
    assert len(payload)==size[0]==1_000_000


def test_invalid_request_is_distinct_from_root_capacity():
    value = logical()
    requests = value['receipt_hosted_v1']['requests']
    rid = next(iter(requests))
    requests[rid]['state']=None
    with pytest.raises(StateError,match='^receipt_storage_invalid$'):
        storage.encode_root(value,sized_request=rid)


def test_drive_transport_accepts_root_over_a_million_bytes_without_upload_retry():
    binding = StateBinding('production_run','synthetic_sheet','synthetic_folder','synthetic_file')
    api = MagicMock()
    files = api.files.return_value
    files.get.return_value.execute.return_value = dict(
        parents=[binding.folder_id],mimeType='application/json',capabilities=dict(canEdit=True))
    raw=storage.encoded(dict(text='漢'*500_000))
    DriveStateTransport(api,binding).write(raw)
    media=files.update.call_args.kwargs['media_body']
    assert media.size()==len(raw)>1_000_000
    assert media.getbytes(0,len(raw))==raw
    assert not media.resumable()
    files.update.return_value.execute.assert_called_once_with(num_retries=0)
