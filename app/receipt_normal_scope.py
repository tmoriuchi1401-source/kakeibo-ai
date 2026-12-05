"""Retained historical source scope after a separately approved inbox cutover.

Reader only. This module neither retires the live plan nor changes the receiver,
Secret, originals or financial authority. An incomplete cutover fences the owner.
"""
from copy import deepcopy
import re

from .drive_run_state import StateError
from .page_receipt_model import digest

HISTORY = 'receipt_normal_scope_history'
SCHEMA = 'receipt-normal-scope-v1'
BINDING = {'script_id', 'deployment_id', 'owner_email', 'spreadsheet_id', 'folder_id'}


def require(value):
    if not value:
        raise StateError('receipt_hosted_unknown_no_retry')


def completed(root):
    """Validate the whole archive before allowing ANY ordinary owner operation.

    The old plan is retained; complete requests stay in their existing namespace
    and are bound by digest, without duplicating their large frozen results.
    No caller-supplied source or folder can extend the two-source legacy scope.
    """
    if HISTORY not in root:
        return None
    from .receipt_purpose_owner import check_review_only_plan, check_request
    try:
        history = root[HISTORY]
        require(type(history) is dict and len(history) == 1)
        key, record = next(iter(history.items()))
        require(type(record) is dict and set(record) == {
            'phase', 'config', 'legacy_plan', 'readback'})
        config = record['config']
        require(record['phase'] == 'complete' and type(config) is dict
                and set(config) == {'schema', 'approval_reference', 'manifest_digest',
                    'legacy_plan_digest', 'legacy_requests_digest', 'before_binding', 'after_binding'}
                and config['schema'] == SCHEMA and key == digest(config)
                and type(config['approval_reference']) is str
                and 0 < len(config['approval_reference']) <= 1000)
        before, after = config['before_binding'], config['after_binding']
        require(all(type(b) is dict and set(b) == BINDING for b in (before, after)))
        require(all(type(before[k]) is str and re.fullmatch('[A-Za-z0-9_-]{10,150}', before[k])
                    for k in BINDING - {'owner_email'})
                and type(after['folder_id']) is str
                and re.fullmatch('[A-Za-z0-9_-]{10,150}', after['folder_id'])
                and {k: v for k, v in before.items() if k != 'folder_id'}
                    == {k: v for k, v in after.items() if k != 'folder_id'}
                and before['folder_id'] != after['folder_id'])
        manifest = root['manifest']
        require(config['manifest_digest'] == digest(manifest)
                and before['owner_email'] == manifest['owner_email']
                and before['folder_id'] == manifest['folder_id']
                and before['spreadsheet_id'] != manifest['spreadsheet_id'])
        plan = check_review_only_plan(record['legacy_plan'])
        state = root['receipt_hosted_v1']
        requests = {e['request_id']: state['requests'][e['request_id']] for e in plan['entries']}
        require('review_only_plan' not in state and state['enabled'] is True
                and state['financial_write_enabled'] is False and state['stopped'] is False
                and config['legacy_plan_digest'] == plan['digest']
                and config['legacy_requests_digest'] == digest(requests))
        for entry in plan['entries']:
            rid = entry['request_id']
            request = requests[rid]
            check_request(request, rid)
            require(request['state'] == 'complete' and request['phase'] == 'registration'
                    and request['case_id'] == entry['case_id']
                    and request['native_ref'] == entry['native_ref']
                    and request['entry_digest'] == digest(entry))
        require(record['readback'] == dict(binding=after, legacy_requests_digest=digest(requests),
                legacy_plan_digest=plan['digest'], verified=True, financial_write_count=0))
        return deepcopy(record)
    except (KeyError, ValueError, TypeError, AttributeError, StateError):
        raise StateError('receipt_hosted_unknown_no_retry') from None


def folder(settings, store, source=None):
    """Current inbox by default; exact historical source objects retain theirs."""
    record = completed(store.value)
    if record is None:
        return None
    from .drive_receipts import normalize_folder_id
    from .receipt_reimport_production import digest as manifest_digest
    config = record['config']
    require(manifest_digest(store.value['manifest']) == store.expected_digest
            and store.value['manifest']['spreadsheet_id'] == settings.spreadsheet_id
            and normalize_folder_id(settings.receipt_drive_folder_id) == config['after_binding']['folder_id'])
    if source is not None:
        for entry in record['legacy_plan']['entries']:
            old = entry['source']
            if source.get('source_id') == old['source_id'] or source.get('sha256') == old['sha256']:
                require(source == old)
                return config['before_binding']['folder_id']
    return config['after_binding']['folder_id']
