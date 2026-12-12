"""Actual store/Script compatibility, synthetic ledgers and no network."""
from copy import deepcopy
from hashlib import sha256
import json
from types import SimpleNamespace

import pytest

from app import receipt_storage as s
from app.drive_run_state import StateError
from app.receipt_hosted import ReceiptOwner
from app.receipt_hosted_writer import existing_source_owner
from app.receipt_reimport_production import ReimportStore,encoded,validate_store
from app.models import ReceiptResult,ReceiptItem
from test_receipt_reimport_production import fixtures,MemoryTransport
from test_receipt_hosted_connection import native,script


def logical(count=3):
    store,_,_=fixtures();root=deepcopy(store.value)
    root['receipt_hosted_v1']=dict(schema='receipt_hosted_v1',enabled=True,financial_write_enabled=False,
        stopped=False,records={},requests={'synthetic-retained-request':dict(state='started',snapshot='exact opaque JSON')})
    root[s.MARKER]=dict(schema=s.SCHEMA)
    for number in range(count):
        sid=f'synthetic-storage-source-{number:04}'
        root['receipt_hosted_v1']['records'][sid]=dict(source=dict(source_id=sid,version='17',sha256=sha256(sid.encode()).hexdigest(),mime_type='image/png'),
            state=['ai_started','writer_started','posted'][number%3],active_request=f'unchanged-request-{number}',
            parsed=dict(note='Synthetic 日本語 😀 " \\ note'*50),
            native_plan=dict(rows=[['expense',['unchanged-id',123,'unchanged-item-id']]],digest='a'*64),
            unknown_evidence=dict(permanent_fence=True,original_version='17'))
    return root


def js_decode(root):
    result=script([dict(action='storage_decode',root=root)])
    return result['outputs'],result['errors']


def test_lossless_storage_restores_all_fields_and_fences_in_python_and_real_script():
    value=logical();wire=s.encode_root(value)
    assert wire['schema']==s.PHYSICAL_SCHEMA and wire['receipt_hosted_v1']['schema']==s.PHYSICAL_HOSTED
    assert s.decode_root(wire)==value
    outputs,errors=js_decode(wire);assert not errors and outputs==[value]
    assert s.decode_root(s.encode_root(s.decode_root(wire)))==value
    with pytest.raises(StateError,match='manifest_or_result_invalid'):
        validate_store(wire,sha256(encoded(value['manifest'])).hexdigest(),'synthetic-sheet')


def test_legacy_format_is_exact_and_generic_save_cannot_activate_or_remove_storage():
    store,transport,_=fixtures();before=deepcopy(store.value);store.save(before)
    assert transport.read()==encoded(before)
    proposed=dict(before,**{s.MARKER:dict(schema=s.SCHEMA)})
    with pytest.raises(StateError,match='migration_required'):store.save(proposed)
    assert transport.read()==encoded(before)
    wire=s.encode_root(logical());active=MemoryTransport(encoded(wire))
    active_store=ReimportStore(active,sha256(encoded(before['manifest'])).hexdigest(),'synthetic-sheet')
    value=deepcopy(active_store.value);value.pop(s.MARKER)
    with pytest.raises(StateError,match='migration_required'):active_store.save(value)
    assert active.writes==0


@pytest.mark.parametrize('marker',[None,False,'receipt-hosted-record-store-v1',dict(schema='unknown'),dict(schema=s.SCHEMA,enabled=True)])
def test_invalid_activation_marker_is_rejected_before_writing(marker):
    store,transport,_=fixtures();before=transport.read();proposed=deepcopy(store.value);proposed[s.MARKER]=marker
    with pytest.raises(StateError,match='storage_invalid'):store.save(proposed)
    assert transport.writes==0 and transport.read()==before


def test_busy_record_remains_unknown_and_cannot_restart_analysis(monkeypatch):
    runtime,_,ai,_,_,_,_=native(monkeypatch,apply=False)
    root=deepcopy(runtime.owner.store.value);root[s.MARKER]=dict(schema=s.SCHEMA)
    source=dict(next(iter(runtime.sources.values())),classification='normal',transaction_kind='purchase')
    root['receipt_hosted_v1']['records'][source['source_id']]=dict(source=source,state='ai_started')
    transport=MemoryTransport(encoded(s.encode_root(root)))
    store=ReimportStore(transport,runtime.owner.store.expected_digest,runtime.owner.store.spreadsheet_id)
    with pytest.raises(StateError,match='unknown_no_retry'):ReceiptOwner(store)
    assert transport.writes==ai.analyze_receipt.call_count==0
    outputs,errors=js_decode(json.loads(transport.read()))
    assert not errors and outputs[0]['receipt_hosted_v1']['records'][source['source_id']]['state']=='ai_started'


def test_existing_materializer_and_independent_readback_survive_active_storage(monkeypatch):
    from test_receipt_hosted import RAW,SID
    runtime,_,ai,review,db,_,_=native(monkeypatch,apply=True)
    root=deepcopy(runtime.owner.store.value);root[s.MARKER]=dict(schema=s.SCHEMA)
    transport=MemoryTransport(encoded(s.encode_root(root)))
    store=ReimportStore(transport,runtime.owner.store.expected_digest,runtime.owner.store.spreadsheet_id)
    runtime.owner=ReceiptOwner(store,financial_apply=True)
    result=runtime.process_bytes(RAW,'image/png',SID)
    assert result['status']=='imported' and result['exact_readback'] is True and db.calls==3
    fresh=ReimportStore(transport,store.expected_digest,store.spreadsheet_id)
    assert encoded(fresh.value)==encoded(runtime.owner.store.value)
    runtime.owner=ReceiptOwner(fresh,financial_apply=True);before=transport.read()
    assert runtime.process_bytes(RAW,'image/png',SID)['reason']=='durable_receipt_exists'
    assert transport.read()==before and db.calls==3 and ai.analyze_receipt.call_count==1 and review.registrations==0


@pytest.mark.parametrize('fault',['before','after','different','mismatch'])
def test_unknown_transport_write_is_never_repeated_and_readback_remains_authoritative(fault):
    value=logical();transport=MemoryTransport(encoded(s.encode_root(value)))
    store=ReimportStore(transport,sha256(encoded(value['manifest'])).hexdigest(),'synthetic-sheet')
    changed=deepcopy(store.value);changed['retained_note']='new synthetic note'
    transport.fail_before=fault=='before';transport.fail_after=fault=='after'
    if fault in {'different','mismatch'}:
        def unknown(payload):
            transport.writes+=1;transport.payload=b'unknown synthetic response'
            if fault=='different':raise TimeoutError()
        transport.write=unknown
    if fault=='after':
        store.save(changed)
        assert ReimportStore(transport,store.expected_digest,store.spreadsheet_id).value==changed
    else:
        with pytest.raises(StateError,match='readback_mismatch' if fault=='mismatch' else 'write_unknown'):store.save(changed)
    assert transport.writes==1


@pytest.mark.parametrize('change',['index_state','index_source','missing_index','count','length','corrupt','missing_chunk','duplicate_chunk','schema','marker','hosted_schema'])
def test_corrupt_or_mixed_format_stops_both_readers(change):
    wire=s.encode_root(logical());marker=wire[s.MARKER];sid=next(iter(wire['receipt_hosted_v1']['records']))
    if change=='index_state':wire['receipt_hosted_v1']['records'][sid]['state']='posted'
    elif change=='index_source':wire['receipt_hosted_v1']['records'][sid]['source']['version']='18'
    elif change=='missing_index':wire['receipt_hosted_v1']['records'].pop(sid)
    elif change=='count':marker['record_count']+=1
    elif change=='length':marker['text_length']+=1
    elif change=='corrupt':marker['archives'][0]['sha256']='0'*64
    elif change=='missing_chunk':marker['archives'].clear()
    elif change=='duplicate_chunk':marker['archives']*=2
    elif change=='schema':wire['schema']=s.LOGICAL_SCHEMA
    elif change=='marker':marker['unexpected_authority']=True
    elif change=='hosted_schema':wire['receipt_hosted_v1']['schema']='receipt_hosted_v1'
    with pytest.raises(StateError):s.decode_root(wire)
    outputs,errors=js_decode(wire);assert outputs==[None] and errors


def test_capacity_failure_happens_before_transport_and_retains_previous_payload():
    value=logical();transport=MemoryTransport(encoded(s.encode_root(value)))
    store=ReimportStore(transport,sha256(encoded(value['manifest'])).hexdigest(),'synthetic-sheet');before=transport.read()
    proposed=deepcopy(store.value);proposed['uncompressed_history']='x'*s.MAX_TEXT_UNITS
    with pytest.raises(StateError,match='storage_invalid'):store.save(proposed)
    assert transport.writes==0 and transport.read()==before and store.value==value


@pytest.mark.parametrize('change',['duplicate_record','nonfinite_record','overflow_exponent','embedded_source_version'])
def test_valid_chunk_checksums_do_not_allow_ambiguous_records_or_index_rebinding(change):
    from app.receipt_review_column_cutover import pack_archive,unpack_archive
    wire=s.encode_root(logical());marker=wire[s.MARKER]
    text=''.join(unpack_archive(chunk)['hosted_fragment'] for chunk in marker['archives']);pairs=json.loads(text)
    if change=='duplicate_record':pairs.append(deepcopy(pairs[0]));marker['record_count']+=1
    else:
        record=json.loads(pairs[0][2])
        if change=='nonfinite_record':record['parsed']['quantity']=float('nan')
        elif change=='overflow_exponent':record['parsed']['quantity']='overflow-sentinel'
        else:record['source']['version']='18'
        pairs[0][2]=json.dumps(record,ensure_ascii=True,separators=(',',':'))
        if change=='overflow_exponent':pairs[0][2]=pairs[0][2].replace('"overflow-sentinel"','1e999')
    text=json.dumps(pairs,ensure_ascii=True,separators=(',',':'))
    marker['archives']=[pack_archive(dict(hosted_fragment=text))];marker['text_length']=len(text)
    with pytest.raises(StateError):s.decode_root(wire)
    outputs,errors=js_decode(wire);assert outputs==[None] and errors


def test_physical_length_guard_counts_utf16_not_ascii_canonical_expansion():
    value=logical();value['retained_unicode']='漢'*170000
    wire=s.encode_root(value)
    assert len(json.dumps(wire,ensure_ascii=True))>1000000
    assert s.decode_root(wire)==value
    outputs,errors=js_decode(wire);assert not errors and outputs==[value]
    text=encoded(wire).decode()+' '*s.MAX_TEXT_UNITS
    output=script([dict(action='storage_decode',text=text)])
    assert output['errors'] and output['outputs']==[None]
    with pytest.raises(StateError,match='storage_invalid'):
        ReimportStore(MemoryTransport(text.encode()),sha256(encoded(value['manifest'])).hexdigest(),'synthetic-sheet')


def test_actual_normal_owner_keeps_one_hundred_forty_item_results_readable_with_financial_off(monkeypatch):
    runtime,_,ai,review,db,_,_=native(monkeypatch,apply=False)
    root=deepcopy(runtime.owner.store.value);root[s.MARKER]=dict(schema=s.SCHEMA)
    root['retained_synthetic_history']='x'*745000
    transport=MemoryTransport(encoded(s.encode_root(root)))
    store=ReimportStore(transport,runtime.owner.store.expected_digest,runtime.owner.store.spreadsheet_id)
    runtime.owner=ReceiptOwner(store)
    reader=SimpleNamespace(get_raw=lambda region:deepcopy(db.rows[region.split("'")[1]]))
    runtime.source_owner_check=lambda source:existing_source_owner(reader,source)
    ai.analyze_receipt.return_value=ReceiptResult(date='2026-01-01',merchant='Synthetic shop',total=4000,
        items=[ReceiptItem(name=f'Synthetic product {i}',quantity=1,amount=100,major_category='食費',minor_category='食品') for i in range(40)])
    for number in range(100):
        sid=f'synthetic-capacity-source-{number:04}';raw=sid.encode()
        runtime.sources[sid]=dict(source_id=sid,version='1',sha256=sha256(raw).hexdigest(),mime_type='image/png')
        result=runtime.process_bytes(raw,'image/png',sid)
        assert result['reason']=='financial_write_off' and result['accounting_readback_complete'] is False
    fresh=ReimportStore(transport,store.expected_digest,store.spreadsheet_id)
    assert encoded(fresh.value)==encoded(runtime.owner.store.value)
    # JavaScript has one numeric type (1.0 and 1 were already identical there).
    # Opaque frozen JSON strings, identities, amounts and all values stay exact.
    outputs,errors=js_decode(json.loads(transport.read()));assert not errors and outputs==[fresh.value]
    assert len(transport.read().decode().encode('utf-16-le'))//2<=1000000
    assert db.calls==review.intakes==0 and ai.analyze_receipt.call_count==100
    before=transport.read();sid='synthetic-capacity-source-0000'
    assert runtime.process_bytes(sid.encode(),'image/png',sid)['reason']=='durable_receipt_exists'
    assert transport.read()==before and ai.analyze_receipt.call_count==100


@pytest.mark.parametrize('change',['request_count','request_state','request_snapshot','missing_requests','old_records_only_format','unknown_collection','duplicate_request'])
def test_request_and_collection_ambiguity_stops_both_readers(change):
    from app.receipt_review_column_cutover import pack_archive,unpack_archive
    value=logical();rid=next(iter(value['receipt_hosted_v1']['requests']))
    value['receipt_hosted_v1']['requests'][rid]['snapshot_digest']='a'*64
    wire=s.encode_root(value);hosted=wire['receipt_hosted_v1'];marker=wire[s.MARKER]
    if change=='request_count':marker['request_count']+=1
    elif change=='request_state':hosted['requests'][rid]['state']='complete'
    elif change=='request_snapshot':hosted['requests'][rid]['snapshot_digest']='b'*64
    elif change=='missing_requests':hosted.pop('requests')
    elif change=='old_records_only_format':
        wire['schema']='receipt-reimport-storage-v2';hosted['schema']='receipt_hosted_storage_v2'
        marker['schema']='receipt-hosted-record-store-v1'
    else:
        pairs=json.loads(''.join(unpack_archive(chunk)['hosted_fragment'] for chunk in marker['archives']))
        if change=='unknown_collection':pairs[-1][0]='unrecognized'
        else:pairs.append(deepcopy(pairs[-1]));marker['request_count']+=1
        text=json.dumps(pairs,ensure_ascii=True,separators=(',',':'))
        marker['archives']=[pack_archive(dict(hosted_fragment=text))];marker['text_length']=len(text)
    with pytest.raises(StateError):s.decode_root(wire)
    outputs,errors=js_decode(wire);assert outputs==[None] and errors


def test_one_hundred_retained_frozen_requests_fit_without_dropping_history_or_changing_ids():
    from uuid import uuid5,NAMESPACE_URL
    value=logical(0);value['retained_synthetic_history']='x'*745000
    requests=value['receipt_hosted_v1']['requests']
    for number in range(100):
        rid=str(uuid5(NAMESPACE_URL,f'synthetic-storage-request-{number}'))
        frozen=json.dumps(dict(items=[dict(item_id=f'unchanged-{number}-{i}',name=f'Synthetic 商品{i}',quantity=1,amount=100,
            category=['食費','食品']) for i in range(40)],note='Synthetic frozen input 😀'),ensure_ascii=False)
        requests[rid]=dict(schema='receipt-native-review-request-v1',state='complete',phase='registration',
            kind='intake',purpose='METADATA_REVIEW',case_id=f'synthetic-retained-case-{number}',
            snapshot_digest=sha256(frozen.encode()).hexdigest(),frozen_json=frozen,
            result=dict(state='検証済み・未記帳',financial_write_count=0,previous_snapshot_json=frozen),
            old_eight_slot_snapshot_json='["unchanged old 8 slots", "unchanged UUID"]')
    assert len(encoded(value).decode().encode('utf-16-le'))//2>1000000
    wire=s.encode_root(value)
    assert len(encoded(wire).decode().encode('utf-16-le'))//2<=1000000
    assert encoded(s.decode_root(wire))==encoded(value)
    outputs,errors=js_decode(wire);assert not errors and outputs==[value]
    assert set(outputs[0]['receipt_hosted_v1']['requests'])==set(requests)


def test_previous_physical_bound_keeps_exact_native_and_script_readback():
    value=logical();value['retained_synthetic_history']='x'*1100000
    wire=s.encode_root(value);raw=encoded(wire)
    assert 1000000<len(raw.decode().encode('utf-16-le'))//2<s.MAX_TEXT_UNITS
    transport=MemoryTransport(raw)
    store=ReimportStore(transport,sha256(encoded(value['manifest'])).hexdigest(),'synthetic-sheet')
    assert store.value==value and transport.writes==0
    outputs,errors=js_decode(wire);assert not errors and outputs==[value]
    changed=deepcopy(value);changed['preserved_note']='Synthetic appended note only'
    store.save(changed)
    assert transport.writes==1
    assert ReimportStore(transport,store.expected_digest,store.spreadsheet_id).value==changed
    outputs,errors=js_decode(json.loads(transport.read()));assert not errors and outputs==[changed]


def test_shared_source_receiver_reads_same_large_Root_without_authority_change(monkeypatch):
    from test_receipt_normal_scope import rig,script_verify
    runtime,transport,ai,port,db,parent,entry,settings,history=rig(monkeypatch,columns=True)
    value=deepcopy(runtime.owner.store.value)
    value[s.MARKER]=dict(schema=s.SCHEMA)
    value['retained_synthetic_history']='x'*1100000
    transport.payload=encoded(s.encode_root(value))
    assert len(transport.payload.decode().encode('utf-16-le'))//2>1000000
    before=deepcopy((port.state,db.rows,parent.value));calls=db.calls
    answer=script_verify(port,entry['request_id'])
    assert answer['source_verified']is True
    assert db.rows==before[1]and parent.value==before[2]and db.calls==calls
    assert port.state['cases']==before[0]['cases']and port.state['requests']==before[0]['requests']and port.state['ui']==before[0]['ui']
    assert s.decode_root(json.loads(transport.read()))==value


def test_metadata_only_save_preserves_every_existing_compressed_fragment_byte():
    import gzip,base64
    value=logical();wire=s.encode_root(value)
    for fragment in wire[s.MARKER]['archives']:
        raw=gzip.decompress(base64.b64decode(fragment['data_b64']))
        fragment['data_b64']=base64.b64encode(gzip.compress(raw,compresslevel=1,mtime=0)).decode()
    assert s.decode_root(wire)==value and wire[s.MARKER]!=s.encode_root(value)[s.MARKER]
    memory=MemoryTransport(encoded(wire));store=ReimportStore(memory,sha256(encoded(value['manifest'])).hexdigest(),'synthetic-sheet')
    changed=deepcopy(value);changed['synthetic_nonfinancial_archive']={'unchanged_fence':True}
    store.save(changed,preserve_hosted=True)
    actual=json.loads(memory.read())
    assert actual[s.MARKER]==wire[s.MARKER]and actual['receipt_hosted_v1']==wire['receipt_hosted_v1']
    actual.pop('synthetic_nonfinancial_archive');assert encoded(actual)==encoded(wire)
    assert ReimportStore(memory,store.expected_digest,store.spreadsheet_id).value==changed and memory.writes==1
    out,errors=js_decode(json.loads(memory.read()));assert not errors and out==[changed]


def test_metadata_preservation_cannot_change_financial_setting_or_record_body():
    value=logical();memory=MemoryTransport(encoded(s.encode_root(value)));store=ReimportStore(memory,sha256(encoded(value['manifest'])).hexdigest(),'synthetic-sheet')
    for kind in ('financial','record'):
        changed=deepcopy(value)
        if kind=='financial':changed['receipt_hosted_v1']['financial_write_enabled']=True
        else:next(iter(changed['receipt_hosted_v1']['records'].values()))['unexpected']='change'
        with pytest.raises(StateError):store.save(changed,preserve_hosted=True)
    assert memory.writes==0 and s.decode_root(json.loads(memory.read()))==value
