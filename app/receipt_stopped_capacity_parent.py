"""Explicit metadata-only capacity authority; the pending parent stays exact.

This capability is never selected by normal receipt execution. It must be
separately installed in the existing owner configuration. It neither reconciles
nor releases a parent, and inherits the financial writer's unconditional denial
for ReviewOnlyReceiptAuthority instances.
"""
import base64,json,re
from hashlib import sha256
from copy import deepcopy
from .drive_run_state import StateError
from .page_receipt_model import digest
from .receipt_hosted_writer import ReviewOnlyReceiptAuthority

KEY='review_stopped_capacity_parent'
SCHEMA='receipt-stopped-capacity-parent-observation-v1'
REFERENCE='STOPPED_CAPACITY_OBSERVATION:'


def reference(packet):
    packet=checked(packet)
    value=dict(schema=SCHEMA,evidence_reference=packet['evidence_reference'],parent_sha256=packet['parent_sha256'],financial_rebase=packet['financial_rebase'])
    if 'formula_repair'in packet:
        from .receipt_review_capacity_restore import snapshot_digest
        value['formula_repair_digest']=snapshot_digest(packet['formula_repair'])
    text=REFERENCE+json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=True)
    require(len(text)<=1000)
    return text


def reference_proof(text):
    if not text.startswith(REFERENCE):return None
    try:value=json.loads(text[len(REFERENCE):])
    except ValueError:raise StateError('receipt_stopped_capacity_parent_changed')from None
    fields={'schema','evidence_reference','parent_sha256','financial_rebase'}
    require(type(value)is dict and set(value)in (fields,fields|{'formula_repair_digest'})and value['schema']==SCHEMA)
    require(all(type(value[k])is str and re.fullmatch('[a-f0-9]{64}',value[k])for k in value if k.endswith('_digest')or k in {'parent_sha256','evidence_reference'}))
    if value['financial_rebase']is not None:
        from .receipt_capacity_blank_grid_proof import checked as blank_checked
        blank_checked(value['financial_rebase'])
    require(text==REFERENCE+json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=True)and len(text)<=1000)
    return value


def require(value):
    if not value:raise StateError('receipt_stopped_capacity_parent_changed')


def checked(value):
    fields={'schema','approval_reference','parent_exact_b64','parent_sha256','before_native_sha256',
        'record_digest','operation_digest','evidence_reference','financial_rebase'}
    require(type(value)is dict and set(value) in (fields, fields|{'next_delta'}, fields|{'reconcile_delta'}, fields|{'formula_repair'}))
    if 'formula_repair'in value:
        repair=value['formula_repair']
        require(type(repair)is dict and set(repair)=={'pin_digest','delta_digest','after_digest','results_digest'}
            and all(type(v)is str and re.fullmatch('[a-f0-9]{64}',v)for v in repair.values()))
    for key in ('next_delta', 'reconcile_delta'):
        if key not in value:continue
        delta=value[key]
        expected={'digest','cells'} if key=='next_delta' else {'digest','cells','effect'}
        require(type(delta)is dict and set(delta)==expected
            and type(delta['digest'])is str and re.fullmatch('[a-f0-9]{64}',delta['digest'])
            and type(delta['cells'])is int and 0<=delta['cells']<=4096)
        if key=='reconcile_delta':
            require(type(delta['effect'])is str and delta['effect'] in {'delivered','no_effect'})
    require(value['schema']==SCHEMA and type(value['approval_reference'])is str
        and 1<=len(value['approval_reference'])<=500)
    for k in ('parent_sha256','before_native_sha256','record_digest','operation_digest','evidence_reference'):
        require(type(value[k])is str and re.fullmatch('[a-f0-9]{64}',value[k]))
    require(type(value['parent_exact_b64'])is str and len(value['parent_exact_b64'])<=88000)
    try:raw=base64.b64decode(value['parent_exact_b64'],validate=True)
    except ValueError:raise StateError('receipt_stopped_capacity_parent_changed')from None
    require(len(raw)<=65536 and sha256(raw).hexdigest()==value['parent_sha256']
        and value['evidence_reference']==digest({k:v for k,v in value.items()if k!='evidence_reference'}))
    if value['financial_rebase']is not None:
        from .receipt_capacity_blank_grid_proof import checked as blank_checked
        blank_checked(value['financial_rebase'])
    return deepcopy(value)


def configuration(env):
    owner=json.loads(env.get('GOOGLE_RECEIPT_OWNER_TOKEN_JSON','null'))
    if type(owner)is not dict or KEY not in owner:return None
    value=checked(owner[KEY])
    from .receipt_review_column_cutover import selected_capacity_configuration,execution_request
    from . import receipt_capacity_derived_steps as steps
    config=selected_capacity_configuration(env)
    require(config is not None and steps.keep_stopped(env))
    approval=steps.selection(env,config);require(approval is not None and approval['schema']==steps.RESUME_SCHEMA)
    execution_request(env,config)
    require(all(value[k]==approval[k]for k in ('before_native_sha256','record_digest','operation_digest')))
    require(approval['approval_reference']==reference(value))
    return deepcopy(value)


def verify_financial(full,packet):
    proof=checked(packet)['financial_rebase']
    if proof is not None:
        from .receipt_capacity_blank_grid_proof import verify
        verify(full,proof)
    return {k:full[k]for k in ('financial_sha256','financial_metadata_sha256')}


def validate_observation(root,key,base,observed,packet):
    from .receipt_capacity_no_effect import observation
    packet=checked(packet);require(packet['record_digest']==key)
    projected=deepcopy(observed);proof=packet['financial_rebase']
    if proof is not None:
        require(observed['financial_sha256']==proof['after_financial_sha256']
            and observed['financial_metadata_sha256']==proof['after_metadata_sha256'])
        projected.update(financial_sha256=proof['before_financial_sha256'],financial_metadata_sha256=proof['before_metadata_sha256'])
    observation(root,key,base,projected)


class StoppedCapacityReceiptAuthority(ReviewOnlyReceiptAuthority):
    """No financial grant, AI, parent claim or release; exact read-only pin."""
    def check(self):
        from .production_ledger import validate_ledger
        self._execution_boundary()
        config=configuration(self.env);require(config is not None)
        require(not self.env.get('RECEIPT_PARENT_ATTEMPT')
            and self.env.get('RECEIPT_REVIEW_ONLY_PARENT_SHA256')==config['parent_sha256'])
        raw=base64.b64decode(config['parent_exact_b64'],validate=True)
        require(self.ledger.payload==raw and self.ledger.transport.read()==raw)
        value=validate_ledger(raw,self.ledger.binding)
        target=value['sources']['receipts']
        require(target['phase']=='pending'and target['attempt']and target['error']=='source_execution_failed')
        require(all(v['phase']=='ready'and not v['attempt']and not v['error']
            for k,v in value['sources'].items()if k!='receipts'))
        require(self.ledger.transport.read()==raw)


def verify_dependencies(env,ledger):
    """Same omitted native dependencies, with an immutable pending parent pin."""
    prepared=dict(env,RECEIPT_REVIEW_ONLY_PARENT_SHA256=sha256(ledger.payload).hexdigest())
    StoppedCapacityReceiptAuthority(prepared,ledger).check()
    from .production_flow import STATE_SOURCES,STATE_ID_ENV
    from .google_clients import read_only_drive_service
    from .drive_run_state import StateBinding,DurableState,DriveStateTransport
    for source,origin in STATE_SOURCES.items():
        binding=StateBinding(origin,env.get('SPREADSHEET_ID',''),env.get('KAKEIBO_STATE_FOLDER_ID',''),env.get(STATE_ID_ENV[source],''))
        native=DurableState(DriveStateTransport(read_only_drive_service(),binding),binding)
        require(native.inspect()['phase']=='ready')
    StoppedCapacityReceiptAuthority(prepared,ledger).check()
