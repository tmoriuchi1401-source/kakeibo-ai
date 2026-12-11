"""Archive a proven undelivered review and reuse its analysis, never replay AI.

Only the existing owner/receipt-confirmation operator and shared production lock
can select this maintenance operation. No financial or Sheet writer is opened.
"""
import base64,re,json
from copy import deepcopy
from hashlib import sha256
from types import SimpleNamespace

from .drive_run_state import StateBinding,DriveStateTransport
from .production_ledger import ProductionLedger,validate_ledger
from .page_receipt_model import digest
from .receipt_parent_recovery import require,configuration,execution_guard,financial_observation
from .receipt_reimport_production import ReimportStore,encoded
from .receipt_storage import encode_root,MARKER

SCHEMA='receipt-undelivered-analysis-reconciliation-v1'
UNWRITTEN='receipt-unwritten-plan-reconciliation-v1'
HISTORY='receipt_analyzed_reconciliation_history'
OBS=('financial_sha256','financial_metadata_sha256','ui_sha256','source_identity_sha256')


def checked(record):
    fields={'schema','failed_run','failed_sha','parent_sha256','parent_attempt','native_sha256',
        'source_id','record_digest','storage_marker_sha256','initial_parent_exact_b64','registration_enabled','evidence_reference',*OBS}
    if type(record)is dict and record.get('schema')==UNWRITTEN:fields.add('before_root_digest')
    require(type(record) is dict and set(record)==fields and record['schema']in {SCHEMA,UNWRITTEN},'receipt_analysis_reconciliation_record_invalid')
    require(type(record['failed_run']) is int and record['failed_run']>0 and type(record['registration_enabled']) is bool,
            'receipt_analysis_reconciliation_record_invalid')
    patterns={'failed_sha':'[a-f0-9]{40}','parent_attempt':'[a-f0-9]{32}','source_id':'[A-Za-z0-9_-]{10,150}'}
    for key in fields-{'schema','failed_run','initial_parent_exact_b64','registration_enabled'}:
        require(type(record[key]) is str and re.fullmatch(patterns.get(key,'[a-f0-9]{64}'),record[key]),'receipt_analysis_reconciliation_record_invalid')
    require(type(record['initial_parent_exact_b64']) is str and len(record['initial_parent_exact_b64'])<=88000,
            'receipt_analysis_reconciliation_record_invalid')
    require(record['evidence_reference']==digest({k:v for k,v in record.items()if k!='evidence_reference'}),
            'receipt_analysis_reconciliation_evidence_changed')
    return record


def parent_proposal(binding,record):
    checked(record)
    value=validate_ledger(base64.b64decode(record['initial_parent_exact_b64'],validate=True),binding)
    require(all(r['phase']=='ready'and not r['attempt']and not r['error']for r in value['sources'].values()),
            'receipt_analysis_reconciliation_parent_changed')
    value['generation']+=2
    value['sources']['receipts'].update(phase='pending',attempt=record['parent_attempt'],error='source_execution_failed')
    failed=encoded(value)
    require(sha256(failed).hexdigest()==record['parent_sha256'],'receipt_analysis_reconciliation_parent_changed')
    class Memory:
        def __init__(self):self.raw=failed
        def read(self):return self.raw
        def write(self,raw):self.raw=raw
    memory=Memory()
    ProductionLedger(memory,binding).release_after_reconciliation('receipts',observed_digest=record['parent_sha256'],evidence_reference=record['evidence_reference'])
    return failed,memory.raw


def guard_history(root):
    from .receipt_review_cases import check_case
    from .receipt_source_identity import check
    history=root.get(HISTORY,{})
    require(type(history) is dict,'receipt_analysis_reconciliation_archive_changed')
    for key,archive in history.items():
        checked(archive['record']);old=archive['before_record']
        unwritten=archive['record']['schema']==UNWRITTEN
        require(key==digest(archive['record'])and archive['phase']=='complete'
            and digest(old)==archive['record']['record_digest']
            and old['state']==('writer_started'if unwritten else'review_started')
            and set(old)=={'source','state','entry','parsed','source_identity'}|({'native_plan'}if unwritten else set())
            and sha256(base64.b64decode(archive['original_parent_exact_b64'],validate=True)).hexdigest()==archive['record']['parent_sha256']
            and (archive.get('before_root_digest')==archive['record']['before_root_digest']if unwritten else
                 digest(archive['original_storage_marker'])==archive['record']['storage_marker_sha256'])
            and type(archive['history_present_before']) is bool and archive['AI_replayed'] is False and archive['financial_effects'] is False,
            'receipt_analysis_reconciliation_archive_changed')
        check_case(old['entry']);check(old['source_identity'])
        if unwritten:check_unwritten_plan(old)


def check_unwritten_plan(item):
    from .receipt_hosted_writer import NativeReceiptWriter
    from .utils import canonical_hash
    plan=item['native_plan'];NativeReceiptWriter._binding(plan)
    require(plan.get('mode')=='receipt-existing-purchase-link-v1'
        and plan['source']==item['source']and plan['parsed']==item['parsed']
        and item['entry']['import_row'][10]==canonical_hash(item['parsed']),
        'receipt_analysis_reconciliation_effects_unresolved')


def native_proposal(native,record,operator,failed_parent):
    from .receipt_hosted import ReceiptOwner,KEY
    from .receipt_review_cases import check_case
    from .receipt_source_identity import check
    checked(record);guard_history(native.value);key=digest(record);value=deepcopy(native.value)
    unwritten=record['schema']==UNWRITTEN
    archive=value.get(HISTORY,{}).get(key)
    if archive is not None:
        require(archive['record']==record and archive['phase']=='complete'
            and digest(archive['before_record'])==record['record_digest']
            and archive['original_parent_exact_b64']==base64.b64encode(failed_parent).decode(),
            'receipt_analysis_reconciliation_archive_changed')
        before=deepcopy(value);before[HISTORY].pop(key)
        if not archive['history_present_before']:before.pop(HISTORY)
        before[KEY]['records'][record['source_id']]=deepcopy(archive['before_record'])
        if unwritten:
            require(digest(before)==record['before_root_digest'],'receipt_analysis_reconciliation_native_changed')
        else:
            original_wire=encode_root(before);original_wire[MARKER]=deepcopy(archive['original_storage_marker'])
            from .receipt_storage import decode_root
            require(decode_root(original_wire)==before and sha256(encoded(original_wire)).hexdigest()==record['native_sha256'],
                    'receipt_analysis_reconciliation_native_changed')
        expected=deepcopy(before);expected.setdefault(HISTORY,{})[key]=deepcopy(archive)
        expected[KEY]['records'][record['source_id']]['state']='analyzed'
        if unwritten:expected[KEY]['records'][record['source_id']].pop('native_plan')
        require(expected==value,'receipt_analysis_reconciliation_native_changed')
        ReceiptOwner(SimpleNamespace(value=value),financial_apply=True).read()
        return value,True
    require(sha256(native.payload).hexdigest()==record['native_sha256'],'receipt_analysis_reconciliation_native_changed')
    original_wire=json.loads(native.payload)
    require(native.storage_enabled and encoded(original_wire)==native.payload
        and digest(original_wire[MARKER])==record['storage_marker_sha256'],'receipt_analysis_reconciliation_native_changed')
    state=value[KEY];old=deepcopy(state['records'].get(record['source_id']))
    require(type(old) is dict and set(old)=={'source','state','entry','parsed','source_identity'}|({'native_plan'}if unwritten else set())
        and old['state']==('writer_started'if unwritten else'review_started')and digest(old)==record['record_digest']
        and old['source']['classification']=='normal'and old['source']['transaction_kind']=='purchase',
        'receipt_analysis_reconciliation_effects_unresolved')
    entry=check_case(old['entry']);check(old['source_identity'])
    from .utils import canonical_hash
    require(entry['source']==old['source']==old['source_identity']['source']
        and entry['import_row'][10]==canonical_hash(old['parsed'])and entry['request_id']not in state['requests'],
        'receipt_analysis_reconciliation_effects_unresolved')
    value[KEY]['records'][record['source_id']]['state']='analyzed'
    if unwritten:
        require(digest(native.value)==record['before_root_digest'],'receipt_analysis_reconciliation_native_changed')
        check_unwritten_plan(old);value[KEY]['records'][record['source_id']].pop('native_plan')
    ReceiptOwner(SimpleNamespace(value=value),financial_apply=True).read()  # All OTHER fences still apply.
    value.setdefault(HISTORY,{})[key]=dict(phase='complete',record=deepcopy(record),before_record=deepcopy(old),
        original_parent_exact_b64=base64.b64encode(failed_parent).decode(),history_present_before=HISTORY in native.value,
        operator=operator,AI_replayed=False,financial_effects=False)
    archive=value[HISTORY][key]
    if unwritten:archive['before_root_digest']=record['before_root_digest']
    else:archive['original_storage_marker']=deepcopy(original_wire[MARKER])
    return value,False


def reconcile(*,native,parent,binding,record,observe,guard,apply,operator):
    checked(record);guard();failed,proposed=parent_proposal(binding,record)
    raw=parent.read();require(raw in (failed,proposed),'receipt_analysis_reconciliation_parent_changed')
    value,already=native_proposal(native,record,operator,failed)
    require(raw==failed or already,'receipt_analysis_reconciliation_parent_changed')
    expected={k:record[k]for k in OBS}
    require(observe()==expected and observe()==expected,'receipt_analysis_reconciliation_snapshot_changed')
    if not apply:return dict(success=True,mode='preview',financial_write_requests=0,native_writes=0,parent_writes=0)
    guard();require(parent.read()==raw and native.transport.read()==native.payload,'receipt_analysis_reconciliation_concurrent')
    if not already:native.save(value)
    require(native.value==value and native.transport.read()==native.payload and observe()==expected,
            'receipt_analysis_reconciliation_readback_unknown')
    guard()
    if raw==failed:
        ledger=ProductionLedger(parent,binding)
        ledger.release_after_reconciliation('receipts',observed_digest=record['parent_sha256'],evidence_reference=record['evidence_reference'])
    require(parent.read()==proposed and observe()==expected and native.transport.read()==native.payload,
            'receipt_analysis_reconciliation_readback_unknown')
    return dict(success=True,mode='reconciled_stop',financial_write_requests=0,AI_requests=0,
                native_writes=int(not already),parent_writes=int(raw==failed),existing_analysis_preserved=True,automatic_resume=False)


def intake_absent(catalog,grid,entry):
    for row in catalog['valueRanges'][0].get('values',[])[1:]:
        if not row:continue
        # The catalog's identity columns are shared by all purposes; the JSON
        # body can instead contain a PDF/medical/correction-specific schema.
        require(len(row)==7 and row[0]!=entry['case_id']and row[6]!=entry['request_id']
            and row[1]!=entry['source']['source_id'],
            'receipt_analysis_reconciliation_intake_exists')
    require(not any(r and r[0]==entry['request_id']for r in catalog['valueRanges'][1].get('values',[])[1:]),
            'receipt_analysis_reconciliation_intake_exists')
    for chunk in grid[1]:
        for sheet in chunk.get('sheets',[]):
            for block in sheet.get('data',[]):
                if block.get('startRow',0)==0:
                    rows=block.get('rowData',[])
                    require(not rows or all(c.get('userEnteredValue',{}).get('stringValue')!=entry['case_id']for c in rows[0].get('values',[])),
                            'receipt_analysis_reconciliation_intake_exists')
                for column in block.get('columnMetadata',[]):
                    require(not any(m.get('metadataKey')=='receipt_review_case_column_v1'and m.get('metadataValue')==entry['case_id']for m in column.get('developerMetadata',[])),
                            'receipt_analysis_reconciliation_intake_exists')


def observe_context(settings,native,port,owner,reader,sheets,record):
    from .receipt_review_column_cutover import read_grid
    from .receipt_source_identity import FIELDS,verify_reader
    from .receipt_hosted_writer import existing_source_owner
    from .sheets import SheetsDB,SheetsReadPacer
    db=SheetsDB(settings.spreadsheet_id,service=sheets,read_pacer=SheetsReadPacer(),read_retry_base=20)
    item=native.value['receipt_hosted_v1']['records'][record['source_id']];entry=item['entry']
    catalog=owner.catalog();grid=read_grid(owner);intake_absent(catalog,grid,entry)
    status=port.normal_scope_status()
    require(status['registration_enabled']is record['registration_enabled']and status['backend_enabled']and not status['stopped']
        and port.pending()==[]and not existing_source_owner(db,item['source']),
        'receipt_analysis_reconciliation_effects_unresolved')
    if record['schema']==UNWRITTEN:
        from .receipt_hosted_writer import LedgerReader
        from .receipt_legacy_posting import outcome
        from .receipt_purchase_link import existing_purchase
        from .models import ReceiptResult
        key=digest(record);archive=native.value.get(HISTORY,{}).get(key)
        old=archive['before_record']if archive else item
        check_unwritten_plan(old);plan=old['native_plan']
        require(outcome(LedgerReader(db),plan)[0]=='not_written'
            and existing_purchase(db,ReceiptResult.model_validate(old['parsed']),receipt_import_id='receipt:'+record['source_id'])==plan['payment'],
            'receipt_analysis_reconciliation_effects_unresolved')
    observations={}
    for actor in ('owner','service_account'):
        def get():
            if actor=='owner':
                response=port.session.get('https://www.googleapis.com/drive/v3/files/'+record['source_id'],params=dict(fields=FIELDS),timeout=35,allow_redirects=False)
                require(response.status_code==200,'receipt_analysis_reconciliation_source_changed');return response.json()
            return reader.files().get(fileId=record['source_id'],fields=FIELDS).execute(num_retries=0)
        observations[actor]=verify_reader(item['source_identity'],[get(),get()],actor)
    return dict(financial_observation(settings,sheets),ui_sha256=digest(dict(book=owner.book_metadata(),grid=grid,catalog=catalog)),
                source_identity_sha256=digest(observations))


def run_from_environment(env,*,apply):
    from .google_clients import read_only_drive_service,read_only_sheets_service,drive_service
    from .receipt_confirmation_production import open_context
    from .receipt_hosted_review import _open_port,open_registration_observer
    from .receipt_purpose_owner import review_source_folder
    from .aupay_card_window_preview import GitHub
    record=checked(configuration(env))
    require(env.get('MANUAL_SCOPE')=='receipt_confirmation'and env.get('MANUAL_MODE')==('apply'if apply else'preview'),
            'receipt_analysis_reconciliation_scope_required')
    github=GitHub(env);guard=lambda:execution_guard(env,record,github);guard()
    settings,native,_,_=open_context(env,False)
    binding=StateBinding('production_run',settings.spreadsheet_id,env['KAKEIBO_STATE_FOLDER_ID'],env['KAKEIBO_RUN_LEDGER_FILE_ID'])
    reader=read_only_drive_service();parent=DriveStateTransport(reader,binding)
    folder=review_source_folder(settings,native,env)
    port,_=_open_port(env,native.value['manifest'],settings.spreadsheet_id,folder)
    owner=open_registration_observer(env,native.value['manifest'],settings.spreadsheet_id,folder)
    sheets=read_only_sheets_service()
    if apply:
        writer=drive_service();parent=DriveStateTransport(writer,binding)
        native=ReimportStore(DriveStateTransport(writer,native.transport.binding),native.expected_digest,settings.spreadsheet_id)
    return reconcile(native=native,parent=parent,binding=binding,record=record,
                     observe=lambda:observe_context(settings,native,port,owner,reader,sheets,record),guard=guard,apply=apply,
                     operator=dict(run_id=int(env['GITHUB_RUN_ID']),sha=env['GITHUB_SHA'],attempt=1))
