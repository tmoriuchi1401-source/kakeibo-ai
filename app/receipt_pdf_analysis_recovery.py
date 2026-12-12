"""Existing archive/release contract for an analysis-only native PDF failure.

The unknown AI reservation is immutable. No registry/Sheet writer, AI, owner
finish, registration, source operation or automatic source resume is opened.
"""
import base64
from copy import deepcopy
from hashlib import sha256
import json
import re
from .drive_run_state import StateError
from .page_receipt_model import digest
from .receipt_reimport_production import encoded
from .receipt_storage import metadata_wire

SCHEMA='receipt-pdf-analysis-parent-reconciliation-v1'
HISTORY='receipt_parent_reconciliation_history'
OBS=('financial_sha256','financial_metadata_sha256','ui_sha256','source_binding_digest','peer_sha256','review_binding_digest')

def require(value):
    if not value:raise StateError('receipt_pdf_analysis_reconciliation_changed')

def checked(record):
    hashes={'parent_sha256','native_sha256','native_logical_sha256','manifest_digest',
        'registry_before_sha256','registry_after_sha256','evidence_reference',*OBS}
    require(type(record)is dict and set(record)==hashes|{'schema','failed_run','failed_sha','parent_attempt','source_id','page_key','native_file_id','history_present'}
        and record['schema']==SCHEMA and type(record['failed_run'])is int and record['failed_run']>0 and type(record['history_present'])is bool)
    for key,pattern in [('failed_sha','[a-f0-9]{40}'),('parent_attempt','[a-f0-9]{32}'),('source_id','[A-Za-z0-9_-]{10,150}'),('native_file_id','[A-Za-z0-9_-]{10,150}'),('page_key','[A-Za-z0-9:_-]{1,500}')]:
        require(type(record[key])is str and re.fullmatch(pattern,record[key]))
    require(all(type(record[k])is str and re.fullmatch('[a-f0-9]{64}',record[k])for k in hashes)
        and record['evidence_reference']==digest({k:v for k,v in record.items()if k!='evidence_reference'}))
    return record

def registry_proof(registry,record):
    checked(record);require(digest(registry)==record['registry_after_sha256'])
    page=registry['pages'][record['page_key']]
    require(page['page']['source']['source_file_id']==record['source_id'] and page['status']=='analysis_started'
        and not page['analysis'] and page['units']=={})
    source=page['page']['source'];pages=[r['page']for r in registry['pages'].values()if r['page']['source']['source_file_id']==record['source_id']]
    require(2<=source['page_count']<=50 and len(pages)==source['page_count']and {p['page_number']for p in pages}==set(range(1,source['page_count']+1))
        and all(p['source']==source and p['automatic_classification']=='normal'and p['observation_complete']is True
            and p['clearly_sensitive']is False and p.get('human_page_kind')not in {'medical','payroll','unknown'}for p in pages))
    old=deepcopy(registry);old['pages'][record['page_key']]['status']='observed';old['generation']-=1
    require(digest(old)==record['registry_before_sha256'])

def parent_proposal(raw,binding,record):
    from .production_ledger import ProductionLedger,validate_ledger
    require(sha256(raw).hexdigest()==record['parent_sha256']);value=validate_ledger(raw,binding);item=value['sources']['receipts']
    require(item['phase']=='pending'and item['attempt']==record['parent_attempt']and item['error']=='source_execution_failed'
        and all(r['phase']=='ready'and not r['attempt']and not r['error']for k,r in value['sources'].items()if k!='receipts'))
    class Memory:
        def read(self):return self.raw
        def write(self,value):self.raw=value
    memory=Memory();memory.raw=raw
    ProductionLedger(memory,binding).release_after_reconciliation('receipts',observed_digest=record['parent_sha256'],evidence_reference=record['evidence_reference'])
    return memory.raw

def reconcile(*,record,native,parent,binding,observe,guard,apply,operator):
    checked(record);guard();key=record['evidence_reference'];root=deepcopy(native.value)
    require(digest(root['manifest'])==record['manifest_digest']and native.transport.binding.file_id==record['native_file_id'])
    physical=json.loads(native.payload)
    history=root.get(HISTORY,{});require(type(history)is dict);archive=history.get(key);had_archive=archive is not None
    if archive is not None:
        require(set(archive)=={'schema','record','operator','original_parent_exact_b64','expected_parent_after_sha256','financial_write_reached','automatic_resume'}
            and archive['schema']==SCHEMA and archive['record']==record and archive['financial_write_reached']is False and archive['automatic_resume']is False)
        op=archive['operator'];require(type(op)is dict and set(op)=={'run_id','sha','attempt'}and type(op['run_id'])is int and op['run_id']>0 and op['attempt']==1 and type(op['attempt'])is int and type(op['sha'])is str and re.fullmatch('[a-f0-9]{40}',op['sha']))
        root[HISTORY].pop(key);physical[HISTORY].pop(key)
        if not record['history_present']:require(not root[HISTORY]);root.pop(HISTORY);physical.pop(HISTORY)
        raw=base64.b64decode(archive['original_parent_exact_b64'],validate=True)
    else:
        require(sha256(native.payload).hexdigest()==record['native_sha256']);raw=parent.read()
    require((HISTORY in root)==record['history_present']and digest(root)==record['native_logical_sha256']
        and sha256(encoded(physical)).hexdigest()==record['native_sha256'])
    proposed=parent_proposal(raw,binding,record);current=parent.read();require(current in (raw,proposed))
    if archive is None:
        require(current==raw)
        archive=dict(schema=SCHEMA,record=deepcopy(record),operator=deepcopy(operator),original_parent_exact_b64=base64.b64encode(raw).decode(),
            expected_parent_after_sha256=sha256(proposed).hexdigest(),financial_write_reached=False,automatic_resume=False)
    require(archive['expected_parent_after_sha256']==sha256(proposed).hexdigest())
    before=observe();require(before=={k:record[k]for k in (*OBS,'registry_after_sha256')})
    require(observe()==before and parent.read()==current and native.transport.read()==native.payload);guard()
    if not apply:return dict(success=True,mode='preview_pdf_analysis_hold',financial_write_requests=0,registry_write_requests=0,parent_write_requests=0,native_archive_write_requests=0)
    archive_writes=0;parent_writes=0
    if not had_archive:
        from .receipt_posted_completion import root_write_transport
        value=deepcopy(native.value);value.setdefault(HISTORY,{})[key]=archive;wire=metadata_wire(value,native.payload)
        native.transport=root_write_transport(native.transport,wire);native.save(value,preserve_hosted=True);archive_writes=1
        require(native.transport.read()==wire and observe()==before and parent.read()==current);guard()
    if current==raw:
        from .bank_pending_recovery import ReleaseOnlyTransport
        from .production_ledger import ProductionLedger
        ProductionLedger(ReleaseOnlyTransport(parent,sha256(proposed).hexdigest()),binding).release_after_reconciliation(
            'receipts',observed_digest=record['parent_sha256'],evidence_reference=key);parent_writes=1
    require(parent.read()==proposed and native.transport.read()==native.payload and observe()==before);guard()
    return dict(success=True,mode='completed_pdf_analysis_hold',financial_write_requests=0,registry_write_requests=0,
        parent_write_requests=parent_writes,native_archive_write_requests=archive_writes,unknown_AI_fence_preserved=True,automatic_resume=False)

def run_from_environment(env,*,apply):
    from .receipt_parent_recovery import configuration,execution_guard,financial_observation
    from .receipt_confirmation_production import open_context
    from .receipt_purpose_owner import review_source_folder
    from .receipt_hosted_review import open_registration_observer,open_review
    from .receipt_review_layout import supported_status
    from .receipt_review_column_cutover import read_grid
    from .receipt_pdf_review import open_reviews
    from .receipt_hosted import ReceiptOwner
    from . import receipt_source_identity as identity
    from .google_clients import read_only_drive_service,read_only_sheets_service,drive_service
    from .drive_run_state import StateBinding,DriveStateTransport
    from .receipt_reimport_production import ReimportStore
    from .aupay_card_window_preview import GitHub
    record=checked(configuration(env));require(env.get('MANUAL_SCOPE')=='receipt_confirmation'and env.get('MANUAL_MODE')==('apply'if apply else'preview'))
    info=json.loads(env['GOOGLE_RECEIPT_OWNER_TOKEN_JSON']);require(not any(k.startswith('review_')and k!='review_shared_sources'for k in info))
    github=GitHub(env);guard=lambda:execution_guard(env,record,github);guard()
    settings,native,_,_=open_context(env,False);ReceiptOwner(native,financial_apply=True).read()
    folder=review_source_folder(settings,native,env);manifest=native.value['manifest']
    port=open_review(env,manifest,settings.spreadsheet_id,folder);owner=open_registration_observer(env,manifest,settings.spreadsheet_id,folder)
    registry=open_reviews(env,settings).store;reader=read_only_drive_service();sheets=read_only_sheets_service();pins={}
    baselines=[v for v in native.value.get(identity.KEY,{}).values()if v['source']['source_id']==record['source_id']]
    require(len(baselines)==1);baseline=identity.lookup(native.value,baselines[0]['source']);require(baseline is not None)
    binding=StateBinding('production_run',settings.spreadsheet_id,env['KAKEIBO_STATE_FOLDER_ID'],env['KAKEIBO_RUN_LEDGER_FILE_ID'])
    parent=DriveStateTransport(reader,binding)
    def observe():
        st=port.status();normal=port.normal_scope_status()
        require(supported_status(st)and st['enabled']is True and not st['stopped']and st['processing_count']==st['financial_write_count']==0
            and normal['registration_enabled']is True and normal['backend_enabled']is True and not normal['stopped']and port.pending()==[]
            and st.get('source_owner_policy')=='existing-native-owners-v1'and st['binding']==normal['binding']=={k:v for k,v in port.binding.items()if k!='deployment_id'})
        current=registry.load();registry_proof(current,record)
        def own():
            response=port.session.get('https://www.googleapis.com/drive/v3/files/'+record['source_id'],params=dict(fields=identity.FIELDS),timeout=35,allow_redirects=False)
            require(response.status_code==200);return response.json()
        def sa():return reader.files().get(fileId=record['source_id'],fields=identity.FIELDS).execute(num_retries=0)
        proof=identity.verify(baseline,[own(),own()],[sa(),sa()],pin=pins.get('source'));identity.admitted_owner(native.value,proof['owner'],folder);pins['source']=proof
        fin=financial_observation(settings,sheets);book,grid=read_grid(owner)
        return dict(financial_sha256=fin['financial_sha256'],financial_metadata_sha256=fin['financial_metadata_sha256'],
            ui_sha256=digest(dict(book=book,grid=grid,catalog=owner.catalog())),source_binding_digest=digest(proof),
            peer_sha256=st['source_binding_operator']['peer_properties_sha256'],review_binding_digest=digest(port.binding),registry_after_sha256=digest(current))
    if apply:
        writer=drive_service();native=ReimportStore(DriveStateTransport(writer,native.transport.binding),native.expected_digest,settings.spreadsheet_id)
        parent=DriveStateTransport(writer,binding)
    return reconcile(record=record,native=native,parent=parent,binding=binding,observe=observe,guard=guard,apply=apply,
        operator=dict(run_id=int(env['GITHUB_RUN_ID']),sha=env['GITHUB_SHA'],attempt=1))
