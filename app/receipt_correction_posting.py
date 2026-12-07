"""Connect one claimed review to the existing fixed-ID correction writer.

No new ledger writer, grant, registration, source operation or retry. The old
zero-write validation remains immutable; its typed append records the existing
native correction intent, exact target readback and same-case publication.
"""
from copy import deepcopy
import json

from .drive_run_state import StateError
from .page_receipt_model import digest
from .monthly_projection import fingerprint

SCHEMA = 'receipt-correction-posting-intent-v1'


def require(value):
    if not value:
        raise StateError('receipt_correction_posting_unknown_no_retry')


def result(rid, snapshot, plan, *, complete=False):
    value = dict(request_id=rid, snapshot_digest=snapshot, purpose='TRANSACTION_CORRECTION',
                 state='記帳済み' if complete else '記帳照合中', issues=[],
                 posting_authority=False, financial_write_count=1 if complete else None,
                 plan_digest=digest(plan))
    if complete:
        value['exact_readback'] = True
    return value


def check_intent(value, request, rid):
    from .receipt_purpose_owner import check_request
    from .receipt_review_purposes import check_case, validate_snapshot
    require(type(value) is dict and value.get('schema') == SCHEMA)
    phase = value.get('phase'); base = {'schema', 'phase', 'before_request', 'before_row', 'plan'}
    extra = {'writing_row'} if phase == 'writer_started' and 'writing_row' in value else set()
    if phase in {'publishing', 'complete'}:
        extra = {'writing_row', 'native_readback', 'result'} | ({'finished_row'} if phase == 'complete' else set())
    require(phase in {'writer_started', 'publishing', 'complete'} and set(value) == base | extra)
    before = value['before_request']; require('posting' not in before)
    check_request(before, rid)
    require({k: v for k, v in request.items() if k != 'posting'} == before
            and before['state'] == 'complete' and before['kind'] == 'correction'
            and before['result']['state'] == '検証済み・未記帳' and before['result']['issues'] == [])
    plan = value['plan']; require(type(plan) is dict and set(plan) == {'entry', 'snapshot', 'preview', 'target_before', 'target_after', 'native_request_id'})
    entry = plan['entry']; check_case(entry); validate_snapshot(plan['snapshot'], entry)
    require(entry['kind'] == 'correction' and entry['purpose'] == 'TRANSACTION_CORRECTION'
            and entry['source'] is None and not entry['hold_reason']
            and entry['request_id'] == rid and digest(entry) == before['entry_digest']
            and before['native_ref'] == entry['native_ref'] and before['case_id'] == entry['case_id']
            and digest(plan['snapshot']) == before['snapshot_digest']
            and plan['native_request_id'] == 'REQ-' + rid.replace('-', ''))
    preview = plan['preview']; a, b = plan['target_before'], plan['target_after']
    require(type(preview) is dict and set(preview) == {'expense_id', 'changes', 'before', 'after', 'cells', 'category_pair'})
    require(type(a) is list and type(b) is list and len(a) == len(b) == 13
            and a[0] == b[0] == entry['native_ref']['key'] == preview['expense_id']
            and fingerprint(a) == preview['before'] and fingerprint(b) == preview['after'])
    expected = deepcopy(a)
    require(type(preview['cells']) is list and 1 <= len(preview['cells']) <= 8)
    seen = set()
    for field, cell in preview['cells']:
        require(type(field) is int and field in {1, 2, 3, 4, 5, 6, 11} and field not in seen)
        seen.add(field); expected[field] = cell
    require(expected == b)
    row = value['before_row']
    require(type(row) is list and len(row) == 10 and row[0] == rid and row[1] == entry['case_id']
            and row[2:5] == ['', '', ''] and json.loads(row[5]) == plan['snapshot']
            and row[6] == before['snapshot_digest'] and row[7:9] == ['検証中', ''])
    if 'writing_row' in value:
        writing = value['writing_row']
        require(writing[:7] == row[:7] and writing[7] == '記帳照合中'
                and json.loads(writing[8]) == result(rid, row[6], plan))
    if phase != 'writer_started':
        native = value['native_readback']
        require(native['state'] == 'applied' and native['error'] == ''
                and native.get('receipt_request_id') == rid
                and all(native[k] == preview[k] for k in preview)
                and value['result'] == result(rid, row[6], plan, complete=True))
    if phase == 'complete':
        finished = value['finished_row']
        require(finished[:7] == row[:7] and finished[7] == '記帳済み' and json.loads(finished[8]) == value['result'])


def post_claimed(runtime, rid, state, entry, claimed, validation_result, validation):
    from .receipt_hosted_writer import NativeReceiptWriter, ProductionReceiptAuthority
    from .receipt_purpose_owner import NativePurposeServices
    from .receipt_review_purposes import validate_snapshot
    from .daily_corrections import DailyCorrections
    require(runtime.native_apply is True and runtime.owner.financial_apply is True
            and runtime.legacy_migration is False and state['financial_write_enabled'] is True
            and 'review_only_plan' not in state and type(runtime.writer) is NativeReceiptWriter
            and type(runtime.writer.authority) is ProductionReceiptAuthority
            and type(runtime.purpose_services) is NativePurposeServices)
    service = runtime.purpose_services._get('corrections'); require(type(service) is DailyCorrections)
    authority = runtime.writer.authority; authority.check()
    snapshot = json.loads(claimed[5]); validate_snapshot(snapshot, entry)
    preview = validation['native_proposal']; key = entry['native_ref']['key']
    require(runtime.purpose_services.validate(snapshot, entry)['native_proposal'] == preview)
    _, before = service._read_target(key); after = deepcopy(before)
    for field, cell in preview['cells']:
        after[field] = cell
    token = 'REQ-' + rid.replace('-', '')
    require(token not in service._requests()['requests'])
    plan = dict(entry=deepcopy(entry), snapshot=snapshot, preview=deepcopy(preview),
                target_before=before, target_after=after, native_request_id=token)
    request = state['requests'][rid]
    require(request['state'] == 'started' and request['phase'] == 'registration'
            and runtime.review.read(rid) == dict(entry=entry, row=claimed))
    request.update(state='complete', result=deepcopy(validation_result))
    intent = dict(schema=SCHEMA, phase='writer_started', before_request=deepcopy(request), before_row=deepcopy(claimed), plan=plan)

    def save():
        request['posting'] = deepcopy(intent); check_intent(intent, request, rid)
        runtime.owner.save(state)

    def guard():
        authority.check()
        require(runtime.owner.store.transport.read() == runtime.owner.store.payload
                and state['stopped'] is False and state['financial_write_enabled'] is True
                and runtime.review.read(rid) == dict(entry=entry, row=intent.get('writing_row', claimed)))

    guard(); save()
    writing = runtime.review.writing(rid, claimed, result(rid, claimed[6], plan))
    intent['writing_row'] = writing; check_intent(intent, request, rid); save(); guard()
    queued = service.prepare(token, key, preview['changes'], form_digest=snapshot['input_version'],receipt_request_id=rid)
    require(all(queued[k] == preview[k] for k in preview)); guard()
    native = service.apply(token, before_write=guard)
    _, observed = service._read_target(key)
    require(observed == after and native == service._requests()['requests'][token])
    intent.update(phase='publishing', native_readback=deepcopy(native), result=result(rid, claimed[6], plan, complete=True))
    save(); guard()
    finished = runtime.review.finish(rid, writing, intent['result'])
    require(runtime.review.read(rid) == dict(entry=entry, row=finished))
    authority.check(); require(runtime.owner.store.transport.read() == runtime.owner.store.payload)
    require(service._read_target(key)[1] == after and service._requests()['requests'][token] == native)
    intent.update(phase='complete', finished_row=finished); save()
    return deepcopy(intent['result'])
