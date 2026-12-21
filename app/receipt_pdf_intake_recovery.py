"""Separately approved normal PDF intake reconciliation in the existing owner.

Never reruns a source, AI, registration or financial writer. Ordinary started
requests still fail closed. One fixed absent UI may use its ORIGINAL UUID once;
an uncertain operator delivery requires a new, proved-delivered completion.
"""
from copy import deepcopy
from hashlib import sha256
from types import SimpleNamespace
import base64,json,re

from .drive_run_state import StateError,StateBinding,DriveStateTransport
from .page_receipt_model import digest
from .receipt_reimport_production import encoded,ReimportStore
from .receipt_parent_recovery import configuration,execution_guard
from .receipt_execution_diagnostics import mark
from . import receipt_existing_parent_recovery as existing
from . import receipt_pdf_intake_proof as proof

SCHEMA='receipt-normal-pdf-intake-reconciliation-v1'
OBSERVED='receipt-normal-pdf-intake-observed-v1'
DELIVERED='receipt-normal-pdf-intake-delivered-v1'
HISTORY='receipt_pdf_intake_reconciliation_history'
OBS=existing.FENCED_OBSERVATIONS


def require(value):
    if not value:raise StateError('receipt_pdf_intake_reconciliation_changed')


def passive_configuration(info):
    from .receipt_intake_application import KEY as KIND,checked_config
    from .receipt_inbox_confirmation import KEY as INBOX,checked as checked_inbox
    require(type(info)is dict and not any(k.startswith('review_')and k not in {'review_shared_sources',KIND,INBOX}for k in info))
    if KIND in info:checked_config(info[KIND])
    if INBOX in info:checked_inbox(info[INBOX])


def checked(record):
    hashes={'parent_sha256','native_sha256','native_logical_sha256','before_native_logical_sha256',
        'manifest_digest','before_registry_sha256','before_ui_sha256','failure_evidence_sha256','evidence_reference',*OBS}
    fields={'schema','failed_run','failed_sha','failed_event','parent_attempt','initial_parent_exact_b64',
        'native_file_id','case_count','history_present','new_request_ids','entry','baseline','grouping_before'}
    require(type(record)is dict and set(record)==hashes|fields and record['schema']in {SCHEMA,OBSERVED}
        and type(record['failed_run'])is int and record['failed_run']>0
        and record['failed_event']in {'workflow_dispatch','schedule'}
        and type(record['failed_sha'])is str and re.fullmatch('[a-f0-9]{40}',record['failed_sha'])
        and type(record['parent_attempt'])is str and re.fullmatch('[a-f0-9]{32}',record['parent_attempt'])
        and type(record['native_file_id'])is str and re.fullmatch('[A-Za-z0-9_-]{10,150}',record['native_file_id'])
        and type(record['case_count'])is int and 1<=record['case_count']<=1000 and type(record['history_present'])is bool)
    require(all(type(record[k])is str and re.fullmatch('[a-f0-9]{64}',record[k])for k in hashes)
        and record['before_registry_sha256']==record['registry_sha256']
        and type(record['initial_parent_exact_b64'])is str and len(record['initial_parent_exact_b64'])<=88000
        and len(encoded(record))<=262144)
    try:base64.b64decode(record['initial_parent_exact_b64'],validate=True)
    except ValueError:raise StateError('receipt_pdf_intake_reconciliation_changed')from None
    from .receipt_review_purposes import check_case
    from .receipt_review_cases import request_id
    from . import receipt_source_identity as identity
    entry=check_case(record['entry']);identity.check(record['baseline'])
    # The immutable SourceRef can retain its historical metadata-only UNKNOWN.
    # It is never reclassified; proof.verify separately requires EVERY actual
    # page's complete, nonsensitive normal privacy observation, with no AI start.
    require(entry['kind']in {'pdf_accounting','pdf_structure'} and entry['source']['classification']in {'normal','unknown'}
        and record['baseline']['source']==entry['source'] and entry['source']['mime_type']=='application/pdf'
        and type(record['new_request_ids'])is list and 1<=len(record['new_request_ids'])<=3
        and len(set(record['new_request_ids']))==len(record['new_request_ids'])
        and entry['request_id']in record['new_request_ids'])
    for rid in record['new_request_ids']:request_id(rid)
    require(record['evidence_reference']==digest({k:v for k,v in record.items()if k!='evidence_reference'}))
    return record


def parent_proposal(raw,binding,record):
    from .production_ledger import validate_ledger,ProductionLedger
    checked(record);require(sha256(raw).hexdigest()==record['parent_sha256'])
    current=validate_ledger(raw,binding);initial=validate_ledger(base64.b64decode(record['initial_parent_exact_b64']),binding)
    require(all(v['phase']=='ready'and not v['attempt']and not v['error']for v in initial['sources'].values()))
    expected=deepcopy(initial);expected['generation']+=2
    expected['sources']['receipts'].update(phase='pending',attempt=record['parent_attempt'],error='source_execution_failed')
    require(current==expected)
    class Memory:
        def __init__(self):self.raw=raw
        def read(self):return self.raw
        def write(self,value):self.raw=value
    memory=Memory();ProductionLedger(memory,binding).release_after_reconciliation('receipts',
        observed_digest=record['parent_sha256'],evidence_reference=record['evidence_reference'])
    return memory.raw


def preflight(native,record):
    from .receipt_hosted import ReceiptOwner
    from .receipt_normal_scope import completed
    from .receipt_review_column_cutover import unpack_archive
    from . import receipt_source_identity as identity
    checked(record);root=native.value;rid=record['entry']['request_id']
    require(native.storage_enabled and getattr(getattr(native.transport,'binding',None),'file_id',None)==record['native_file_id']
        and sha256(native.payload).hexdigest()==record['native_sha256']
        and encoded(json.loads(native.payload))==native.payload
        and digest(root['manifest'])==record['manifest_digest']
        and (HISTORY in root)==record['history_present']
        and record['evidence_reference']not in root.get(HISTORY,{}))
    history=root.get(HISTORY,{})
    require(type(history)is dict and len(history)<=1000)
    for archived in history.values():
        require(type(archived)is dict and archived.get('schema')in {SCHEMA,OBSERVED} and archived.get('delivery_phase')in {'started','complete'})
        prior=checked(unpack_archive(archived['record_packed']))
        require(prior['schema']==archived['schema'])
        # A new evidence hash/record must not rearm a previously attempted UUID.
        # Proved delivery can use only the explicit no-intake completion below.
        require(prior['entry']['request_id']!=rid)
    proof.original_root(root,record);normal=completed(root)
    require(identity.lookup(root,record['entry']['source'])==record['baseline'])
    identity.admitted_owner(root,record['baseline']['owner'],normal['config']['after_binding']['folder_id'])
    proposed=deepcopy(root);proposed['receipt_hosted_v1']['requests'][rid]['state']='draft'
    state=ReceiptOwner(SimpleNamespace(value=proposed),financial_apply=True).read()
    require(state['enabled']is True and state['financial_write_enabled']is True and state['stopped']is False
        and 'review_only_plan'not in state)
    return deepcopy(root)


def started_archive(native,record,completion,parent_progress=None):
    from .receipt_storage import decode_root
    from .receipt_review_column_cutover import unpack_archive
    checked(record)
    require(type(completion)is dict and set(completion)=={'schema','native_sha256','ui_sha256',
        'effect_proof_sha256','delivery_operator','evidence_reference'}and completion['schema']==DELIVERED)
    for key in ('native_sha256','ui_sha256','effect_proof_sha256','evidence_reference'):
        require(type(completion[key])is str and re.fullmatch('[a-f0-9]{64}',completion[key]))
    require(completion['evidence_reference']==digest(dict(record_digest=digest(record),
        **{k:v for k,v in completion.items()if k!='evidence_reference'}))
        and sha256(native.payload).hexdigest()==completion['native_sha256'])
    key=record['evidence_reference'];archive=native.value.get(HISTORY,{}).get(key)
    extra={'parent_observation','parent_observation_proof_sha256'}if parent_progress is not None else set()
    require(type(archive)is dict and set(archive)=={'schema','record_packed','original_parent_exact_b64',
        'expected_parent_after_sha256','operator','delivery_phase','financial_write_reached','automatic_resume'}|extra
        and archive['schema']==record['schema'] and unpack_archive(archive['record_packed'])==record
        and archive['delivery_phase']=='started'and archive['operator']==completion['delivery_operator']
        and archive['financial_write_reached']is False and archive['automatic_resume']is False)
    if parent_progress is not None:
        from . import receipt_parent_bank_progress as progress
        progress.checked(parent_progress['context'],record)
        require(archive['parent_observation']==parent_progress['context']
            and archive['parent_observation_proof_sha256']==digest(parent_progress['proof']))
    wire=json.loads(native.payload);wire[HISTORY].pop(key)
    if not record['history_present']:require(not wire[HISTORY]);wire.pop(HISTORY)
    raw=encoded(wire);require(sha256(raw).hexdigest()==record['native_sha256'])
    logical=decode_root(wire)
    original=SimpleNamespace(value=logical,payload=raw,storage_enabled=native.storage_enabled,transport=native.transport)
    return preflight(original,record),archive


def reconcile(*,record,native,parent,binding,observe,verify,guard,apply,operator,deliver=None,completion=None,parent_progress=None):
    from .receipt_storage import metadata_wire,encode_root
    from .receipt_review_column_cutover import pack_archive
    from .bank_pending_recovery import ReleaseOnlyTransport
    from .production_ledger import ProductionLedger
    from .receipt_hosted import ReceiptOwner
    mark('native');checked(record);guard();key=record['evidence_reference'];rid=record['entry']['request_id']
    # A failed ORDINARY intake can already be fully delivered without any
    # operator archive. This separately approved mode proves that literal UI
    # first, and has no delivery capability, even in preview or continuation.
    observed=record['schema']==OBSERVED
    if observed:require(deliver is None)
    if completion is None:
        preflight(native,record);archive=None
    else:_,archive=started_archive(native,record,completion,parent_progress)
    raw=parent.read()
    if parent_progress is None:proposed=parent_proposal(raw,binding,record)
    else:
        from . import receipt_parent_bank_progress as progress
        require(observed)
        proposed=progress.proposed_parent(raw,binding,record,parent_progress)
    if archive is not None:require(base64.b64decode(archive['original_parent_exact_b64'])==raw
        and archive['expected_parent_after_sha256']==sha256(proposed).hexdigest())
    expected={k:record[k]for k in OBS}
    if completion is not None:expected['ui_sha256']=completion['ui_sha256']
    delivered=observed or completion is not None
    require(verify(delivered)==record['entry']and observe()==expected)
    guard();require(parent.read()==raw and native.transport.read()==native.payload
        and verify(delivered)==record['entry']and observe()==expected)
    if not apply:return dict(success=True,mode='preview',parent_write_requests=0,native_archive_write_requests=0,
        intake_requests=0,financial_write_requests=0,registry_write_requests=0)
    original_transport=native.transport
    if completion is None:
        require(observed or callable(deliver))
        archive=dict(schema=record['schema'],record_packed=pack_archive(record),original_parent_exact_b64=base64.b64encode(raw).decode(),
            expected_parent_after_sha256=sha256(proposed).hexdigest(),operator=deepcopy(operator),delivery_phase='started',
            financial_write_reached=False,automatic_resume=False)
        if parent_progress is not None:
            archive.update(parent_observation=deepcopy(parent_progress['context']),
                parent_observation_proof_sha256=digest(parent_progress['proof']))
        value=deepcopy(native.value);value.setdefault(HISTORY,{})[key]=archive
        wire=metadata_wire(value,native.payload)
        mark('state_install');native.transport=ReleaseOnlyTransport(original_transport,sha256(wire).hexdigest());native.save(value,preserve_hosted=True)
        guard();require(native.transport.read()==wire and native.value==value and parent.read()==raw
            and verify(delivered)==record['entry']and observe()==expected)
        if not observed:
            mark('intake');deliver(record['entry'])  # Existing ScriptLock intake only; never registration.
            mark('readback')
            require(verify(True)==record['entry']);after=observe()
            require(set(after)==set(expected)and {k:v for k,v in after.items()if k!='ui_sha256'}
                =={k:v for k,v in expected.items()if k!='ui_sha256'})
            expected=after
    guard();require(parent.read()==raw and native.transport.read()==native.payload
        and verify(True)==record['entry']and observe()==expected)
    value=deepcopy(native.value);value['receipt_hosted_v1']['requests'][rid]['state']='draft'
    value[HISTORY][key].update(delivery_phase='complete',after_ui_sha256=expected['ui_sha256'])
    if completion is not None:value[HISTORY][key].update(completion_evidence=deepcopy(completion),completion_operator=deepcopy(operator))
    wire=encoded(encode_root(value));mark('state_install');native.transport=ReleaseOnlyTransport(original_transport,sha256(wire).hexdigest());native.save(value)
    mark('readback')
    ReceiptOwner(native,financial_apply=True).read()
    guard();require(native.transport.read()==wire and native.value==value and parent.read()==raw
        and verify(True)==record['entry']and observe()==expected)
    mark('parent');ledger=ProductionLedger(ReleaseOnlyTransport(parent,sha256(proposed).hexdigest()),binding)
    require(ledger.payload==raw)
    ledger.release_after_reconciliation('receipts',observed_digest=sha256(raw).hexdigest(),evidence_reference=key)
    guard();require(parent.read()==proposed and native.transport.read()==wire
        and verify(True)==record['entry']and observe()==expected)
    return dict(success=True,mode='reconciled_stop',parent_write_requests=1,native_archive_write_requests=2 if completion is None else 1,
        intake_requests=int(completion is None and not observed),financial_write_requests=0,registry_write_requests=0,
        original_UUID_preserved=True,automatic_resume=False)


def run_from_environment(env,*,apply):
    from .aupay_card_window_preview import GitHub
    from .receipt_confirmation_production import open_context
    from .receipt_purpose_owner import review_source_folder
    from .receipt_hosted_review import open_registration_observer,open_review
    from .receipt_review_column_cutover import read_grid
    from .receipt_review_layout import supported_status
    from .receipt_pdf_review import open_reviews
    from .google_clients import read_only_drive_service,read_only_sheets_service,drive_service
    record=checked(configuration(env))
    require(env.get('MANUAL_SCOPE')=='receipt_confirmation'and env.get('MANUAL_MODE')==('apply'if apply else'preview'))
    info=json.loads(env['GOOGLE_RECEIPT_OWNER_TOKEN_JSON'])
    passive_configuration(info)
    completion=info.get('receipt_parent_reconciliation_completion')
    from . import receipt_parent_bank_progress as progress
    context=info.get(progress.KEY)
    if context is not None:progress.checked(context,record)
    github=GitHub(env);guard=lambda:execution_guard(env,record,github,failed_event=record['failed_event']);guard()
    settings,native,_,_=open_context(env,False)
    # A completion archive must first be reconstructed after its independent
    # read-only observation below. No write-capable parent/store is open yet.
    if completion is None:original=preflight(native,record)
    folder=review_source_folder(settings,native,env);manifest=native.value['manifest']
    owner=open_registration_observer(env,manifest,settings.spreadsheet_id,folder)
    port=open_review(env,manifest,settings.spreadsheet_id,folder)
    binding=StateBinding('production_run',settings.spreadsheet_id,env['KAKEIBO_STATE_FOLDER_ID'],env['KAKEIBO_RUN_LEDGER_FILE_ID'])
    parent=DriveStateTransport(read_only_drive_service(),binding)
    parent_progress=None
    if context is None:parent_proposal(parent.read(),binding,record)
    else:
        mark('parent')
        parent_progress=progress.collect(context,record,read_only_drive_service(),github,binding,env['BANK_STATE_FILE_ID'])
        progress.proposed_parent(parent.read(),binding,record,parent_progress)
    if completion is not None:original=started_archive(native,record,completion,parent_progress)[0]
    registry=open_reviews(env,settings).store;sheets=read_only_sheets_service()
    def verify(delivered):
        book,grid=read_grid(owner);catalog=owner.catalog()
        return proof.verify(original,registry.load(),book,grid,catalog,record,delivered=delivered)
    def observe():
        status=port.status();normal=port.normal_scope_status()
        require(supported_status(status)and status['enabled']is True and status['stopped']is False
            and status['processing_count']==status['financial_write_count']==0
            and status.get('source_owner_policy')=='existing-native-owners-v1'
            and status.get('native_intake_ack')=='entry-digest-v1'
            and status['binding']==normal['binding']=={k:v for k,v in port.binding.items()if k!='deployment_id'})
        return existing.observe_fenced(settings,sheets,owner,port,native,
            dict(record,intake=dict(entry=record['entry'],baseline=record['baseline'])),registry.load)
    if apply:
        writer=drive_service();parent=DriveStateTransport(writer,binding)
        native=ReimportStore(DriveStateTransport(writer,native.transport.binding),native.expected_digest,settings.spreadsheet_id)
    return reconcile(record=record,native=native,parent=parent,binding=binding,observe=observe,verify=verify,guard=guard,apply=apply,
        operator=dict(run_id=int(env['GITHUB_RUN_ID']),sha=env['GITHUB_SHA'],attempt=1),
        deliver=None if record['schema']==OBSERVED else (lambda entry:existing.deliver_fenced(owner,port,entry)),completion=completion,
        parent_progress=parent_progress)
