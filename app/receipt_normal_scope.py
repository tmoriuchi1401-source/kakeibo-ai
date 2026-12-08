"""Retained historical source scope after a separately approved inbox cutover.

Reader only. This module neither retires the live plan nor changes the receiver,
Secret, originals or financial authority. An incomplete cutover fences the owner.
"""
from copy import deepcopy
from hashlib import sha256
import json,re

from .drive_run_state import StateError
from .page_receipt_model import digest

HISTORY = 'receipt_normal_scope_history'
SCHEMA = 'receipt-normal-scope-v1'
BINDING = {'script_id', 'deployment_id', 'owner_email', 'spreadsheet_id', 'folder_id'}
EVIDENCE = {'catalog_digest', 'requests_digest', 'ui_inputs_digest', 'native_peers_digest'}
CONFIG = {'schema', 'approval_reference', 'manifest_digest', 'legacy_plan_digest', 'legacy_requests_digest',
          'before_binding', 'after_binding', 'native_file_id', 'owner_quiescence_confirmed', 'evidence'}
STORAGE = 'storage_migration'


def require(value):
    if not value:
        raise StateError('receipt_hosted_unknown_no_retry')


def storage_configuration(config):
    """Explicit migration plan; no setting or financial authority is inferred."""
    if STORAGE not in config:return None
    from .receipt_storage import SCHEMA as storage_schema
    value=config[STORAGE]
    require(type(value) is dict and set(value)=={'schema','before_native_sha256','approval_reference'}
        and value['schema']==storage_schema and type(value['before_native_sha256']) is str
        and re.fullmatch('[a-f0-9]{64}',value['before_native_sha256'])
        and type(value['approval_reference']) is str and 0<len(value['approval_reference'])<=1000)
    return value


def completed(root):
    """Validate the whole archive before allowing ANY ordinary owner operation.

    Complete requests stay in their existing namespace. Their fixed JSON uses
    the existing bounded compressed archive for cross-language comparison.
    No caller-supplied source or folder can extend the two-source legacy scope.
    """
    return checked(root, 'complete') if HISTORY in root else None


def checked(root, phase):
    """Validate a maintenance record; only completed() admits ordinary work."""
    from .receipt_purpose_owner import check_review_only_plan, check_request
    try:
        history = root[HISTORY]
        require(type(history) is dict and len(history) == 1)
        key, record = next(iter(history.items()))
        require(type(record) is dict and set(record) == {
            'phase', 'config', 'legacy_plan', 'legacy_requests_packed', 'readback', 'before_observation_digest','before_script_peers_digest'})
        config = record['config']
        require(phase in {'started','switched','verified','complete'} and record['phase'] == phase and type(config) is dict
                and set(config) in (CONFIG,CONFIG|{STORAGE})
                and config['schema'] == SCHEMA and key == digest(config)
                and type(config['approval_reference']) is str
                and 0 < len(config['approval_reference']) <= 1000
                and type(config['native_file_id']) is str and re.fullmatch('[A-Za-z0-9_-]{10,150}',config['native_file_id'])
                and config['owner_quiescence_confirmed'] is True
                and type(config['evidence']) is dict and set(config['evidence']) == EVIDENCE
                and all(type(v) is str and re.fullmatch('[a-f0-9]{64}',v)
                        for v in [record['before_observation_digest'],record['before_script_peers_digest'],*config['evidence'].values()]))
        storage=storage_configuration(config)
        if storage is not None:
            from .receipt_storage import MARKER,enabled
            require((MARKER not in root and phase=='started') or enabled(root))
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
        from .receipt_review_column_cutover import unpack_archive
        archive = unpack_archive(record['legacy_requests_packed'])
        require(type(archive) is dict and set(archive)=={'requests_json'} and type(archive['requests_json']) is str
                and sha256(archive['requests_json'].encode()).hexdigest()==config['legacy_requests_digest'])
        archived=json.loads(archive['requests_json'])
        require(type(archived) is dict and set(archived)==set(requests))
        # Existing separately authorized posting appends its typed intent. The
        # original request/result stays immutable; this archive issues no grant.
        bases={rid:({k:v for k,v in current.items() if k!='posting'} if 'posting' not in archived[rid] else current)
               for rid,current in requests.items()}
        require(archived==bases)
        require((state.get('review_only_plan') == plan if phase == 'started' else 'review_only_plan' not in state)
                and state['enabled'] is True
                # The completed archive proves the old metadata-only cutover,
                # not the current runtime's financial permission. Maintenance
                # phases still require OFF; ReceiptOwner and the native writer
                # separately admit the current execution/parent authority.
                and type(state['financial_write_enabled']) is bool
                and (phase == 'complete' or state['financial_write_enabled'] is False)
                and state['stopped'] is False
                and config['legacy_plan_digest'] == plan['digest']
                and config['legacy_requests_digest'] == digest(bases))
        for entry in plan['entries']:
            rid = entry['request_id']
            request = requests[rid]
            check_request(request, rid)
            require(request['state'] == 'complete' and request['phase'] == 'registration'
                    and request['case_id'] == entry['case_id']
                    and request['native_ref'] == entry['native_ref']
                    and request['entry_digest'] == digest(entry))
        expected = dict(binding=after, legacy_requests_digest=digest(bases), legacy_plan_digest=plan['digest'],
                        observations_digest=record['before_observation_digest'],script_peers_digest=record['before_script_peers_digest'], verified=True, financial_write_count=0)
        if storage is not None:expected['storage_format']=storage['schema']
        require(record['readback'] == (expected if phase in {'verified','complete'} else None))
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
