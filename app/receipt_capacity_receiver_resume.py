"""Separately approved receiver lifecycle only; native finance stays OFF.

The ordinary keep-stopped lane remains unchanged. This module grants no
financial writer, AI, parent release, source action or input replacement.
"""
from copy import deepcopy
from hashlib import sha256
from types import SimpleNamespace
import json,re
from .drive_run_state import StateError
from .page_receipt_model import digest
from .production_ledger import validate_ledger
from .receipt_storage import metadata_wire,encode_root,encoded,MAX_TEXT_UNITS
from . import receipt_stopped_parent_recovery as parent_repair
from . import receipt_capacity_derived_steps as steps,receipt_review_capacity_cutover as capacity

SCHEMA='receipt-stopped-capacity-receiver-resume-v1'
REFERENCE='STOPPED_CAPACITY_RECEIVER_RESUME:'
IMMUTABLE=('financial_sha256','financial_metadata_sha256','ui_sha256','registry_sha256','sources_sha256')


def require(value):
    if not value:raise StateError('receipt_capacity_receiver_resume_changed')


def checked(record):
    fields={'schema','approval_reference','mode','dispatch_floor','failed_run','failed_sha','failed_event',
        'native_file_id','before_native_sha256','operation_digest','record_digest','before_source_digest',
        'parent_archive_reference','parent_sha256','manifest_digest','case_count','receiver_status',
        'receiver_sha256','evidence_reference','before_phase',*IMMUTABLE}
    require(type(record)is dict and set(record)==fields and record['schema']==SCHEMA
        and type(record['approval_reference'])is str and 1<=len(record['approval_reference'])<=500
        and type(record['mode'])is str and record['mode']in {'preview','apply'}
        and type(record['failed_event'])is str and record['failed_event']in {'schedule','workflow_dispatch'}
        and type(record['dispatch_floor'])is int and record['dispatch_floor']>=0
        and type(record['failed_run'])is int and record['failed_run']>0
        and type(record['case_count'])is int and 1<=record['case_count']<=511
        and type(record['before_phase'])is str and record['before_phase']in {'verified','restart_started','complete'})
    hashes=fields-{'schema','approval_reference','mode','dispatch_floor','failed_run','failed_sha',
        'failed_event','native_file_id','case_count','receiver_status','before_phase'}
    require(all(type(record[k])is str and re.fullmatch('[a-f0-9]{64}',record[k])for k in hashes)
        and type(record['failed_sha'])is str and re.fullmatch('[a-f0-9]{40}',record['failed_sha'])
        and type(record['native_file_id'])is str and re.fullmatch('[A-Za-z0-9_-]{10,150}',record['native_file_id']))
    receiver=record['receiver_status']
    require(type(receiver)is dict and len(json.dumps(receiver))<=10000
        and all(type(receiver.get(k))is bool for k in ('stopped','registration_enabled','backend_enabled'))
        and receiver['registration_enabled']is receiver['backend_enabled']
        and digest(receiver)==record['receiver_sha256']
        and record['evidence_reference']==digest({k:v for k,v in record.items()if k!='evidence_reference'}))
    return deepcopy(record)


def approval(record):
    return dict(schema=steps.RESUME_SCHEMA,record_digest=record['record_digest'],
        operation_digest=record['operation_digest'],before_native_sha256=record['before_native_sha256'],
        before_source_digest=record['before_source_digest'],failed_run_id=str(record['failed_run']),
        approval_reference=REFERENCE+record['evidence_reference'])


def archive_origin(native,archive):
    """Reconstruct the exact Root preceding the already archived parent repair."""
    record=archive['record'];root=deepcopy(native.value);key=record['evidence_reference']
    root[parent_repair.HISTORY].pop(key)
    if not archive['history_previously_present']:
        require(not root[parent_repair.HISTORY]);root.pop(parent_repair.HISTORY)
    operation=root[capacity.HISTORY][record['capacity_record_digest']]
    operation['phase']='verified';operation['derived_steps']['phase']='running'
    require(record['resumption_count']<=len(operation['derived_steps']['resumptions']))
    operation['derived_steps']['resumptions']=operation['derived_steps']['resumptions'][:record['resumption_count']]
    previous=SimpleNamespace(value=root,payload=metadata_wire(root,native.payload),transport=native.transport,
        storage_enabled=native.storage_enabled,spreadsheet_id=native.spreadsheet_id)
    parent_repair.preflight(previous,record)


def preflight(record,native,parent,binding):
    record=checked(record)
    require(native.storage_enabled and native.transport.binding.file_id==record['native_file_id']
        and metadata_wire(native.value,native.payload)==native.payload
        and digest(native.value['manifest'])==record['manifest_digest'])
    operation=native.value[capacity.HISTORY][record['record_digest']]
    phase=operation['phase'];require(phase in {'verified','restart_started','complete'})
    proof=steps.guard_record(operation,complete=phase=='complete')
    same_frame=sha256(native.payload).hexdigest()==record['before_native_sha256']
    if same_frame:
        require(phase==record['before_phase']and digest(operation)==record['operation_digest'])
    else:
        # Only the exact successful postimage can verify an old packet. Partial
        # or unanswered lifecycle attempts require a new explicit fence/packet.
        require(phase=='complete'and record['before_phase']!='complete'and proof['resumptions']
            and proof['resumptions'][-1]['approval']==approval(record))
        prior=deepcopy(native.value);old_op=prior[capacity.HISTORY][record['record_digest']]
        old_op['phase']=record['before_phase'];old_op['derived_steps']['phase']='running'
        old_op['derived_steps']['resumptions'].pop()
        require(digest(old_op)==record['operation_digest']
            and sha256(metadata_wire(prior,native.payload)).hexdigest()==record['before_native_sha256'])
    require(operation['cases']==record['case_count']
        and proof['readback'].get('verified')is True and proof['readback']==operation['readback']
        and proof['current_source_digest']==record['before_source_digest']
        and not any(s['phase']!='verified'for s in proof['steps']))
    archive=native.value[parent_repair.HISTORY][record['parent_archive_reference']]
    parent_repair.archive_checked(archive,archive['record']);old=archive['record']
    require(old['evidence_reference']==record['parent_archive_reference']
        and old['capacity_record_digest']==record['record_digest']
        and old['manifest_digest']==record['manifest_digest']and old['case_count']==record['case_count']
        and all(old[k]==record[k]for k in ('failed_run','failed_sha','failed_event','native_file_id'))
        and all(old[k]==record[k]for k in IMMUTABLE)
        and digest(dict(record['receiver_status'],registration_enabled=False,backend_enabled=False,stopped=True))==old['receiver_sha256']
        and binding==parent_repair.parent_binding(old)
        and sha256(parent.read()).hexdigest()==record['parent_sha256']==archive['expected_parent_after_sha256'])
    ledger=validate_ledger(parent.read(),binding)
    require(all(s['phase']=='ready'and not s['attempt']and not s['error']for s in ledger['sources'].values()))
    archive_origin(native,archive)
    steps.checked(approval(record),operation['config'])
    return operation,not same_frame


def allowed_flags(phase):
    return {'verified':{(False,True),(False,False)},'restart_started':{(False,False),(True,False)},
        'complete':{(True,False)}}[phase]


class ExactRootSequence:
    """Existing Root transport restricted to these exact metadata postimages."""
    def __init__(self,transport,before,wires,before_send):
        self.transport=transport;self.binding=transport.binding;self.before=before
        self.wires=wires;self.index=0;self.before_send=before_send
    def read(self):return self.transport.read()
    def write(self,payload):
        require(self.index<len(self.wires)and payload==self.wires[self.index]
            and self.transport.read()==(self.before if self.index==0 else self.wires[self.index-1]))
        self.before_send();self.index+=1 # An unanswered write is never repeated.
        self.transport.write(payload)


class PreserveHostedView:
    """Use the existing lifecycle helper without rewriting hosted chunks."""
    def __init__(self,native):self.native=native
    def __getattr__(self,name):return getattr(self.native,name)
    def save(self,value):self.native.save(value,preserve_hosted=True)


def operate(*,record,native,parent,binding,guard,observe,receiver,load_backup,verify,rpc,apply,before_send=None):
    record=checked(record);require(type(apply)is bool and record['mode']==('apply'if apply else'preview'))
    guard();operation,completed_packet=preflight(record,native,parent,binding);phase=operation['phase'];key=record['record_digest']
    from .receipt_review_capacity_restore import archive_plan
    archive=load_backup(operation['config']['backup']);plan=archive_plan(archive,operation['config']['spreadsheet_id'])
    capacity.check_plan(plan,archive,operation['config']);expected={k:record[k]for k in IMMUTABLE}
    baseline=record['receiver_status']
    if completed_packet:baseline=dict(baseline,registration_enabled=True,backend_enabled=True,stopped=False)
    require(receiver()==baseline)
    initial=(baseline['registration_enabled'],baseline['stopped']);require(initial in allowed_flags(phase))
    proof=operation['readback'];require(observe()==expected and verify(plan,*initial)==proof)
    guard();require(native.transport.read()==native.payload and sha256(parent.read()).hexdigest()==record['parent_sha256']
        and observe()==expected and receiver()==baseline)
    result=dict(success=True,found=len(plan['cases']),written=0,financial_write_requests=0,AI_requests=0,parent_write_requests=0,
        native_archive_retained=True,financial_enabled=False)
    if not apply or phase=='complete':
        return dict(result,mode='verified_read_only'if phase=='complete'else'preview',Root_write_requests=0,receiver_RPC_requests=0)
    require(callable(before_send))
    initial_root=deepcopy(native.value);resumed=deepcopy(initial_root)
    journal=resumed[capacity.HISTORY][key]['derived_steps'];require(len(journal['resumptions'])<steps.LIMIT)
    journal['resumptions'].append(dict(approval=approval(record),step=len(journal['steps']),phase=phase,
        effect='read_only',after_source_digest=record['before_source_digest']))
    steps.guard_record(resumed[capacity.HISTORY][key],complete=False)
    states=[resumed]
    if phase=='verified':
        middle=deepcopy(resumed);middle[capacity.HISTORY][key]['phase']='restart_started';states.append(middle)
    final=deepcopy(states[-1]);final[capacity.HISTORY][key]['phase']='complete'
    final[capacity.HISTORY][key]['derived_steps']['phase']='complete'
    steps.guard_record(final[capacity.HISTORY][key],complete=True);states.append(final)
    previous=native.payload;wires=[]
    for state in states:
        wire=metadata_wire(state,previous)
        require(len(wire.decode('utf8').encode('utf-16-le'))//2<=MAX_TEXT_UNITS)
        # The reused lifecycle helper performs this same conservative bound.
        # Check all of its prospective states before the first effect.
        require(len(encoded(encode_root(state)).decode('utf8').encode('utf-16-le'))//2<=MAX_TEXT_UNITS)
        wires.append(wire);previous=wire
    transport=ExactRootSequence(native.transport,native.payload,wires,before_send);native.transport=transport
    native.save(resumed,preserve_hosted=True) # Fence precedes receiver observation/RPC.
    calls=[]
    def current_guard():
        guard();require(native.transport.read()==native.payload
            and sha256(parent.read()).hexdigest()==record['parent_sha256'])
    def status(enabled,stopped):
        current=receiver();expected_status=dict(baseline,registration_enabled=enabled,backend_enabled=enabled,stopped=stopped)
        return current==expected_status
    def send(action):
        require(action in {'finish','resume'});current_guard();before_send();calls.append(action)
        return rpc(action)
    current_guard()
    steps.finish(PreserveHostedView(native),key,proof,rpc=send,status=status,verify=verify,plan=plan,observe=observe,
        unrelated=expected,guard=current_guard)
    require(transport.index==len(wires)and native.payload==wires[-1]and status(True,False)
        and native.value[parent_repair.HISTORY]==initial_root[parent_repair.HISTORY]
        and native.value['receipt_hosted_v1']['financial_write_enabled']is False)
    return dict(result,mode='receiver_resumed_financial_off',Root_write_requests=transport.index,
        receiver_RPC_requests=len(calls),receiver_resumed=True)


def run_from_environment(env,*,apply):
    """Existing owner-authenticated manual operator, never ordinary intake."""
    from .receipt_confirmation_production import open_context
    from .google_clients import read_only_drive_service,drive_service
    from .drive_run_state import StateBinding,DriveStateTransport
    from .receipt_reimport_production import ReimportStore
    from .aupay_card_window_preview import GitHub
    require(type(apply)is bool)
    record=checked(parent_repair.configuration(env))
    require(env.get('MANUAL_SCOPE')=='receipt_confirmation'
        and env.get('MANUAL_MODE')==record['mode']==('apply'if apply else'preview'))
    info=json.loads(env.get('GOOGLE_RECEIPT_OWNER_TOKEN_JSON','null'))
    passive={'review_shared_sources','review_intake_kind_application','review_current_inbox_confirmation'}
    require(type(info)is dict and not any(k.startswith('review_')and k not in passive for k in info))
    github=GitHub(env)
    guard=lambda:parent_repair.execution_guard(env,record,github,failed_event=record['failed_event'])
    guard() # Authenticate before opening any Google client/context.
    settings,native,_,_=open_context(env,False)
    binding=StateBinding('production_run',settings.spreadsheet_id,env['KAKEIBO_STATE_FOLDER_ID'],env['KAKEIBO_RUN_LEDGER_FILE_ID'])
    parent=DriveStateTransport(read_only_drive_service(),binding)
    operation,_=preflight(record,native,parent,binding)
    view=parent_repair.open_observation(env,settings,native,operation,record['case_count'],keep_stopped=False)
    if apply:
        # Only this Root transport is writable; the parent and all Sheets
        # readers stay read-only. ExactRootSequence restricts every payload.
        native=ReimportStore(DriveStateTransport(drive_service(),native.transport.binding),native.expected_digest,settings.spreadsheet_id)
    def observe():
        full=view['observe']()
        return {k:full[k]for k in IMMUTABLE}
    def rpc(action):
        return view['port'].cutover_columns('capacity_'+action,record['record_digest'],
            native.transport.binding.file_id,sha256(native.payload).hexdigest())
    return operate(record=record,native=native,parent=parent,binding=binding,guard=guard,
        observe=observe,receiver=view['receiver'],load_backup=view['load_backup'],verify=view['verify'],rpc=rpc,
        apply=apply,before_send=lambda:parent_repair.single_dispatch(env,record,github))
