"""Existing archive/release contract for nonfinancial PDF failure.

The unknown AI reservation is immutable. No registry/Sheet writer, AI, owner
finish, registration, source operation or automatic source resume is opened.
Zero-effect release additionally reconstructs the exact ready parent and pins
unchanged native, registry, accounting and UI evidence with finance still ON.
Completed metadata progress reconstructs the exact earlier Root/registry/UI;
it preserves the saved result and requires a separately approved private record.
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
from .receipt_pdf_progress_proof import SCHEMA as METADATA_PROGRESS,INTAKE as INTAKE_PROGRESS

SCHEMA='receipt-pdf-analysis-parent-reconciliation-v1'
ZERO='receipt-pdf-zero-effect-parent-reconciliation-v1'
HISTORY='receipt_parent_reconciliation_history'
OBS=('financial_sha256','financial_metadata_sha256','ui_sha256','source_binding_digest','peer_sha256','review_binding_digest')

def passive_configuration(info,record):
    passive={'review_shared_sources'}
    if record['schema']in {ZERO,METADATA_PROGRESS,INTAKE_PROGRESS}:
        from .receipt_intake_application import KEY
        passive|={KEY,'review_current_inbox_confirmation'}
    require(not any(k.startswith('review_')and k not in passive for k in info))

def require(value):
    if not value:raise StateError('receipt_pdf_analysis_reconciliation_changed')

def checked(record):
    hashes={'parent_sha256','native_sha256','native_logical_sha256','manifest_digest',
        'registry_before_sha256','registry_after_sha256','evidence_reference',*OBS}
    zero=type(record)is dict and record.get('schema')==ZERO
    progress=type(record)is dict and record.get('schema')in {METADATA_PROGRESS,INTAKE_PROGRESS}
    multiple=zero or progress
    fields={'schema','failed_run','failed_sha','parent_attempt','native_file_id','history_present'}
    fields|={'source_ids','initial_parent_exact_b64','case_count'}if multiple else{'source_id','page_key'}
    if zero:fields.add('confirmed_no_business_effects')
    if multiple:hashes.add('failure_evidence_sha256')
    if progress:
        fields|={'previous_pages','new_request_ids','progress_present','before_progress','confirmed_no_financial_effects'}
        hashes|={'before_native_logical_sha256','before_ui_sha256','before_financial_sha256','before_financial_metadata_sha256'}
    require(type(record)is dict and set(record)==hashes|fields and record['schema']in {SCHEMA,ZERO,METADATA_PROGRESS,INTAKE_PROGRESS}
        and type(record['failed_run'])is int and record['failed_run']>0 and type(record['history_present'])is bool)
    patterns=[('failed_sha','[a-f0-9]{40}'),('parent_attempt','[a-f0-9]{32}'),('native_file_id','[A-Za-z0-9_-]{10,150}')]
    if not multiple:patterns += [('source_id','[A-Za-z0-9_-]{10,150}'),('page_key','[A-Za-z0-9:_-]{1,500}')]
    for key,pattern in patterns:
        require(type(record[key])is str and re.fullmatch(pattern,record[key]))
    if multiple:
        require(type(record['source_ids'])is list and 1<=len(record['source_ids'])<=3
            and all(type(s)is str and re.fullmatch('[A-Za-z0-9_-]{10,150}',s)for s in record['source_ids'])
            and len(set(record['source_ids']))==len(record['source_ids'])
            and type(record['case_count'])is int and 1<=record['case_count']<=1000
            and type(record['initial_parent_exact_b64'])is str and len(record['initial_parent_exact_b64'])<=88000)
        try:base64.b64decode(record['initial_parent_exact_b64'],validate=True)
        except ValueError:raise StateError('receipt_pdf_analysis_reconciliation_changed')from None
    if zero:
        require(record['confirmed_no_business_effects']is True
            and record['registry_before_sha256']==record['registry_after_sha256'])
    if progress:
        require(record['confirmed_no_financial_effects']is True
            and record['before_financial_sha256']==record['financial_sha256']
            and record['before_financial_metadata_sha256']==record['financial_metadata_sha256']
            and type(record['previous_pages'])is dict and len(record['previous_pages'])<=3
            and all(type(k)is str and re.fullmatch('[a-f0-9]{64}',k)for k in record['previous_pages'])
            and type(record['new_request_ids'])is list and len(record['new_request_ids'])<=3
            and len(set(record['new_request_ids']))==len(record['new_request_ids'])
            and all(type(k)is str and re.fullmatch('[A-Za-z0-9_-]{1,160}',k)for k in record['new_request_ids'])
            and type(record['progress_present'])is bool
            and (type(record['before_progress'])is dict if record['progress_present']else record['before_progress']is None)
            and len(json.dumps(record,ensure_ascii=True))<=131072)
        require((record['schema']==METADATA_PROGRESS and 1<=len(record['previous_pages'])<=3
                    and record['registry_before_sha256']!=record['registry_after_sha256'])
                or(record['schema']==INTAKE_PROGRESS and record['previous_pages']=={}
                    and 1<=len(record['new_request_ids'])<=3
                    and record['registry_before_sha256']==record['registry_after_sha256']))
    require(all(type(record[k])is str and re.fullmatch('[a-f0-9]{64}',record[k])for k in hashes)
        and record['evidence_reference']==digest({k:v for k,v in record.items()if k!='evidence_reference'}))
    return record

def registry_proof(registry,record):
    checked(record);require(digest(registry)==record['registry_after_sha256'])
    if record['schema']in {METADATA_PROGRESS,INTAKE_PROGRESS}:
        from .receipt_pdf_progress_proof import registry_before
        registry_before(registry,record)
        return
    if record['schema']==ZERO:
        for sid in record['source_ids']:
            pages=[r for r in registry['pages'].values()if r['page']['source']['source_file_id']==sid]
            require(pages and len(pages)==pages[0]['page']['source']['page_count']and
                {r['page']['page_number']for r in pages}==set(range(1,len(pages)+1))and
                all(r['page']['source']==pages[0]['page']['source']and r['page']['automatic_classification']=='normal'
                    and r['page']['observation_complete']is True and r['page']['clearly_sensitive']is False
                    and r['page'].get('human_page_kind')not in {'medical','payroll','unknown'}
                    and r['status']!='privacy_observation_changed'for r in pages))
        require(all(u.get('intent')is None or u['intent'].get('status')=='complete'
            for r in registry['pages'].values()for u in r['units'].values()))
        return  # Every page and old UNKNOWN is preserved by the exact digest.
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
    if record['schema']in {ZERO,METADATA_PROGRESS,INTAKE_PROGRESS}:
        initial=validate_ledger(base64.b64decode(record['initial_parent_exact_b64']),binding)
        require(all(r['phase']=='ready'and not r['attempt']and not r['error']for r in initial['sources'].values()))
        expected=deepcopy(initial);expected['generation']+=2
        expected['sources']['receipts'].update(phase='pending',attempt=record['parent_attempt'],error='source_execution_failed')
        require(value==expected)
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
            and archive['schema']==record['schema'] and archive['record']==record and archive['financial_write_reached']is False and archive['automatic_resume']is False)
        op=archive['operator'];require(type(op)is dict and set(op)=={'run_id','sha','attempt'}and type(op['run_id'])is int and op['run_id']>0 and op['attempt']==1 and type(op['attempt'])is int and type(op['sha'])is str and re.fullmatch('[a-f0-9]{40}',op['sha']))
        root[HISTORY].pop(key);physical[HISTORY].pop(key)
        if not record['history_present']:require(not root[HISTORY]);root.pop(HISTORY);physical.pop(HISTORY)
        raw=base64.b64decode(archive['original_parent_exact_b64'],validate=True)
    else:
        require(sha256(native.payload).hexdigest()==record['native_sha256']);raw=parent.read()
    require((HISTORY in root)==record['history_present']and digest(root)==record['native_logical_sha256']
        and sha256(encoded(physical)).hexdigest()==record['native_sha256'])
    if record['schema']in {ZERO,METADATA_PROGRESS,INTAKE_PROGRESS}:
        from types import SimpleNamespace
        from .receipt_hosted import ReceiptOwner
        state=ReceiptOwner(SimpleNamespace(value=root),financial_apply=True).read()
        require(state['financial_write_enabled']is True and not state['stopped']and 'review_only_plan'not in state)
        if record['schema']in {METADATA_PROGRESS,INTAKE_PROGRESS}:
            from .receipt_pdf_progress_proof import native_before
            native_before(root,record)
    proposed=parent_proposal(raw,binding,record);current=parent.read();require(current in (raw,proposed))
    if record['schema']==INTAKE_PROGRESS and had_archive:
        require(current==proposed)  # A lost result permits completed readback only.
    if archive is None:
        require(current==raw)
        archive=dict(schema=record['schema'],record=deepcopy(record),operator=deepcopy(operator),original_parent_exact_b64=base64.b64encode(raw).decode(),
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
    return dict(success=True,mode='completed_pdf_intake_progress'if record['schema']==INTAKE_PROGRESS else'completed_pdf_metadata_progress'if record['schema']==METADATA_PROGRESS else'completed_pdf_zero_effect'if record['schema']==ZERO else'completed_pdf_analysis_hold',financial_write_requests=0,registry_write_requests=0,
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
    info=json.loads(env['GOOGLE_RECEIPT_OWNER_TOKEN_JSON']);passive_configuration(info,record)
    github=GitHub(env);guard=lambda:execution_guard(env,record,github);guard()
    settings,native,_,_=open_context(env,False);ReceiptOwner(native,financial_apply=True).read()
    if record['schema']in {ZERO,METADATA_PROGRESS,INTAKE_PROGRESS}:
        from .receipt_normal_scope import completed
        require(completed(native.value)is not None and native.storage_enabled)
    folder=review_source_folder(settings,native,env);manifest=native.value['manifest']
    port=open_review(env,manifest,settings.spreadsheet_id,folder);owner=open_registration_observer(env,manifest,settings.spreadsheet_id,folder)
    registry=open_reviews(env,settings).store;reader=read_only_drive_service();sheets=read_only_sheets_service();pins={}
    source_ids=record['source_ids']if record['schema']in {ZERO,METADATA_PROGRESS,INTAKE_PROGRESS}else[record['source_id']]
    baselines={}
    for sid in source_ids:
        matches=[v for v in native.value.get(identity.KEY,{}).values()if v['source']['source_id']==sid]
        require(len(matches)==1);baselines[sid]=identity.lookup(native.value,matches[0]['source']);require(baselines[sid]is not None)
    binding=StateBinding('production_run',settings.spreadsheet_id,env['KAKEIBO_STATE_FOLDER_ID'],env['KAKEIBO_RUN_LEDGER_FILE_ID'])
    parent=DriveStateTransport(reader,binding)
    def observe():
        st=port.status();normal=port.normal_scope_status()
        require(supported_status(st)and st['enabled']is True and not st['stopped']and st['processing_count']==st['financial_write_count']==0
            and normal['registration_enabled']is True and normal['backend_enabled']is True and not normal['stopped']and port.pending()==[]
            and st.get('source_owner_policy')=='existing-native-owners-v1'and st['binding']==normal['binding']=={k:v for k,v in port.binding.items()if k!='deployment_id'})
        current=registry.load();registry_proof(current,record)
        proofs={}
        for sid in source_ids:
            def own():
                response=port.session.get('https://www.googleapis.com/drive/v3/files/'+sid,params=dict(fields=identity.FIELDS),timeout=35,allow_redirects=False)
                require(response.status_code==200);return response.json()
            def sa():return reader.files().get(fileId=sid,fields=identity.FIELDS).execute(num_retries=0)
            proof=identity.verify(baselines[sid],[own(),own()],[sa(),sa()],pin=pins.get(sid))
            identity.admitted_owner(native.value,proof['owner'],folder);pins[sid]=proof;proofs[sid]=proof
        fin=financial_observation(settings,sheets);book,grid=read_grid(owner)
        catalog=owner.catalog()
        if record['schema']in {ZERO,METADATA_PROGRESS,INTAKE_PROGRESS}:require(len(catalog['valueRanges'][0].get('values',[]))-1==record['case_count'])
        if record['schema']in {METADATA_PROGRESS,INTAKE_PROGRESS}:
            from .receipt_pdf_progress_proof import verify
            root=deepcopy(native.value)
            if record['evidence_reference']in root.get(HISTORY,{}):
                root[HISTORY].pop(record['evidence_reference'])
                if not record['history_present']:
                    require(not root[HISTORY]);root.pop(HISTORY)
            verify(root,current,book,grid,catalog,record)
        return dict(financial_sha256=fin['financial_sha256'],financial_metadata_sha256=fin['financial_metadata_sha256'],
            ui_sha256=digest(dict(book=book,grid=grid,catalog=catalog)),source_binding_digest=digest(proofs if record['schema']in {ZERO,METADATA_PROGRESS,INTAKE_PROGRESS}else proof),
            peer_sha256=st['source_binding_operator']['peer_properties_sha256'],review_binding_digest=digest(port.binding),registry_after_sha256=digest(current))
    if apply:
        writer=drive_service();native=ReimportStore(DriveStateTransport(writer,native.transport.binding),native.expected_digest,settings.spreadsheet_id)
        parent=DriveStateTransport(writer,binding)
    return reconcile(record=record,native=native,parent=parent,binding=binding,observe=observe,guard=guard,apply=apply,
        operator=dict(run_id=int(env['GITHUB_RUN_ID']),sha=env['GITHUB_SHA'],attempt=1))
