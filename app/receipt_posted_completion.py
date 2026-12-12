"""Explicit completion of an ALREADY WRITTEN normal PDF, never a writer/retry.

Uses the existing owner finish, lossless Root store, and proof-bound parent
release. An absent/partial financial effect cannot enter this operator.
"""
import base64,json,re
from copy import deepcopy
from hashlib import sha256
from types import SimpleNamespace
from .page_receipt_model import digest
from .receipt_normal_pdf_posting import require,check_intent,financial_view,source_fingerprint
from . import receipt_pdf_posting as posting

SCHEMA='receipt-posted-normal-completion-v1'
HISTORY='receipt_posted_normal_completion_history'
HASHES=('native_sha256','parent_sha256','financial_sha256','financial_metadata_sha256','registry_sha256','ui_sha256','source_binding_digest')

def validate(record):
    require(type(record)is dict and set(record)=={'schema','failed_run','failed_sha','parent_attempt','initial_parent_exact_b64','request_id','before_unit','evidence_reference',*HASHES}
        and record['schema']==SCHEMA and type(record['failed_run'])is int and record['failed_run']>0
        and re.fullmatch('[a-f0-9]{40}',record['failed_sha']) and re.fullmatch('[a-f0-9]{32}',record['parent_attempt'])
        and re.fullmatch('[a-f0-9-]{36}',record['request_id']))
    require(all(type(record[k])is str and re.fullmatch('[a-f0-9]{64}',record[k])for k in HASHES)
        and record['evidence_reference']==digest({k:v for k,v in record.items()if k!='evidence_reference'})
        and len(record['initial_parent_exact_b64'])<=88000)
    base64.b64decode(record['initial_parent_exact_b64'],validate=True)
    return record

def parent_after(raw,binding,record):
    from .production_ledger import validate_ledger,ProductionLedger
    validate(record);require(sha256(raw).hexdigest()==record['parent_sha256'])
    initial=validate_ledger(base64.b64decode(record['initial_parent_exact_b64']),binding);expected=deepcopy(initial)
    require(all(s['phase']=='ready'and not s['attempt']and not s['error']for s in initial['sources'].values()))
    expected['generation']+=2;expected['sources']['receipts'].update(phase='pending',attempt=record['parent_attempt'],error='source_execution_failed')
    require(validate_ledger(raw,binding)==expected)
    class Memory:
        def read(self):return self.raw
        def write(self,value):self.raw=value
    memory=Memory();memory.raw=raw
    ProductionLedger(memory,binding).release_after_reconciliation('receipts',observed_digest=record['parent_sha256'],evidence_reference=record['evidence_reference'])
    return memory.raw

def effect_proof(record,intent,request,registry,financial,db,store):
    """Reconstruct the old registry and seven-table hashes, without tolerances."""
    from .pdf_intake_runner import exact_readback,ledger_snapshot
    validate(record);check_intent(intent,request,record['request_id']);plan=intent['plan'];rid=record['request_id']
    require(intent['phase']=='writer_started'and 'writing_row'in intent and digest(registry)==record['registry_sha256'])
    posting.verify_financial(plan,financial_view(financial))
    require(exact_readback(db,plan['native_plan'],plan['before_ledger_digest'])=='complete')
    restored=deepcopy(registry);restored['generation']-=2
    restored['pages'][plan['page_key']]['units'][plan['unit_id']]=deepcopy(record['before_unit'])
    require(digest(record['before_unit'])==plan['unit_digest']and digest(restored)==plan['before_registry_digest'])
    unit=registry['pages'][plan['page_key']]['units'][plan['unit_id']]
    require(unit['status']=='imported'and unit['intent']['status']=='complete')
    started=deepcopy(unit['intent']);started['status']='started'
    execution=posting.RegisteredPDFExecution.__new__(posting.RegisteredPDFExecution)
    execution.plan=plan;execution.request_id=rid;execution.claimed_registry_digest=None;execution.expected_claim=None
    runner=SimpleNamespace(store=store)
    execution.before_claim(runner,restored,plan['before_ledger_digest'],started)
    execution.after_native_complete(runner,registry)
    return dict(plan_digest=plan['digest'],native_plan_digest=plan['native_plan']['digest'],ledger_digest=digest(ledger_snapshot(db)),
        registry_digest=digest(registry),exact_readback=True,write_count=posting.effect(plan['native_plan'])['expense_rows']+2)

def complete_ui(before,after,entry,finished):
    from .receipt_existing_parent_recovery import _ui_cells
    require(before['book']==after['book'])
    b=deepcopy(before['catalog']);a=deepcopy(after['catalog']);rid=entry['request_id']
    rows=b['valueRanges'][1]['values'];indices=[i for i,r in enumerate(rows)if r and r[0]==rid];require(len(indices)==1)
    rows[indices[0]]=finished;require(a==b)
    old,shape,cols,rows=_ui_cells(before['grid']);new,newshape,newcols,newrows=_ui_cells(after['grid'])
    require(shape==newshape and cols==newcols and rows==newrows)
    found=[c for(r,c),v in old.items()if r==0 and v.get('effectiveValue',{}).get('stringValue')==entry['case_id']];require(len(found)==1)
    position=(8,found[0]);require(new[position]['effectiveValue']=={'stringValue':'記帳済み（読戻し確認済み）'})
    for p in old.keys()|new.keys():
        skip={'effectiveValue','formattedValue','effectiveFormat'}if p==position else set()
        require({k:v for k,v in old.get(p,{}).items()if k not in skip}=={k:v for k,v in new.get(p,{}).items()if k not in skip})

def receiver_ready(record,catalog,status,normal,registration,binding,pending):
    from .receipt_review_layout import supported_status
    processing=[r for r in catalog['valueRanges'][1]['values'][1:]if r and r[7]in {'検証中','記帳照合中'}]
    require(processing==[]or len(processing)==1 and processing[0][0]==record['request_id']and processing[0][7]=='記帳照合中')
    require(normal['registration_enabled']is True and normal['backend_enabled']is True and normal['stopped']is False
        and registration['source_verified']is True and status['processing_count']==len(processing)and not status['stopped']and pending==[]
        and status['enabled']is True and status['financial_write_count']==0 and supported_status(status)
        and status['binding']==normal['binding']=={k:v for k,v in binding.items()if k!='deployment_id'})

def reconcile(*,record,native,parent,binding,port,db,store,observe,guard,apply,operator):
    from .receipt_reimport_production import encoded
    from .receipt_storage import encode_root
    from .bank_pending_recovery import ReleaseOnlyTransport
    from .production_ledger import ProductionLedger
    validate(record);guard();raw=parent.read();proposed=parent_after(raw,binding,record)
    require(sha256(native.payload).hexdigest()==record['native_sha256'])
    state=native.value['receipt_hosted_v1'];rid=record['request_id'];request=state['requests'][rid];intent=deepcopy(request['posting']);plan=intent['plan'];entry=plan['entry']
    require(state['enabled']is True and state['financial_write_enabled']is True and state['stopped']is False and 'review_only_plan'not in state
        and all(r.get('state')!='started'and r.get('posting',{}).get('phase','complete')=='complete'for k,r in state['requests'].items()if k!=rid)
        and all(r['state']in {'posted','review','held','validated_unposted'}for r in state['records'].values()))
    before=observe();require({k:before[k]for k in HASHES if k!='native_sha256'}=={k:record[k]for k in HASHES if k!='native_sha256'}
        and port.read(rid)==dict(entry=entry,row=intent['writing_row']))
    proof=effect_proof(record,intent,request,before['registry'],before['financial'],db,store)
    result=posting.posted_result(rid,intent['before_row'][6],plan,proof)
    key=record['evidence_reference'];value=deepcopy(native.value);require(key not in value.get(HISTORY,{}))
    archive=dict(record=deepcopy(record),operator=operator,original_parent_exact_b64=base64.b64encode(raw).decode(),
        expected_parent_after_sha256=sha256(proposed).hexdigest(),financial_effect_already_present=True,financial_write_requests=0,phase='publishing')
    intent.update(phase='publishing',readback=proof,result=result);value['receipt_hosted_v1']['requests'][rid]['posting']=deepcopy(intent)
    value.setdefault(HISTORY,{})[key]=archive
    check_intent(intent,value['receipt_hosted_v1']['requests'][rid],rid)
    wire=encoded(encode_root(value));require(len(wire.decode().encode('utf-16-le'))//2<1000000)
    require(observe()==before and parent.read()==raw and native.transport.read()==native.payload);guard()
    if not apply:return dict(success=True,mode='preview',financial_write_requests=0,parent_write_requests=0,already_posted_rows=proof['write_count'])
    transport=native.transport;native.transport=ReleaseOnlyTransport(transport,sha256(wire).hexdigest());native.save(value)
    require(native.transport.read()==wire and parent.read()==raw);guard()
    finished=port.finish(rid,intent['writing_row'],result)
    require(port.read(rid)==dict(entry=entry,row=finished)and finished[:7]==intent['writing_row'][:7]
        and finished[7]=='記帳済み'and json.loads(finished[8])==result)
    after=observe();complete_ui(before,after,entry,finished)
    require({k:v for k,v in after.items()if k not in {'ui_sha256','grid','catalog'}}=={k:v for k,v in before.items()if k not in {'ui_sha256','grid','catalog'}})
    posting.verify_financial(plan,financial_view(after['financial']));require(parent.read()==raw);guard()
    intent.update(phase='complete',finished_row=finished);value['receipt_hosted_v1']['requests'][rid]['posting']=deepcopy(intent)
    value[HISTORY][key].update(phase='complete',after_ui_sha256=after['ui_sha256']);check_intent(intent,value['receipt_hosted_v1']['requests'][rid],rid)
    wire=encoded(encode_root(value));native.transport=ReleaseOnlyTransport(transport,sha256(wire).hexdigest());native.save(value)
    require(native.transport.read()==wire and observe()==after and parent.read()==raw);guard()
    ledger=ProductionLedger(ReleaseOnlyTransport(parent,sha256(proposed).hexdigest()),binding)
    ledger.release_after_reconciliation('receipts',observed_digest=record['parent_sha256'],evidence_reference=key)
    require(parent.read()==proposed and native.transport.read()==wire);guard()
    return dict(success=True,mode='completed_existing_effect',financial_write_requests=0,parent_write_requests=1,already_posted_rows=proof['write_count'])

def run_from_environment(env,*,apply):
    from .receipt_parent_recovery import configuration,execution_guard,financial_observation
    from .receipt_confirmation_production import open_context
    from .receipt_purpose_owner import open_services,review_source_folder
    from .receipt_hosted_review import open_registration_observer,_open_port
    from .receipt_review_column_cutover import read_grid
    from .google_clients import read_only_sheets_service,read_only_drive_service,drive_service
    from .drive_run_state import StateBinding,DriveStateTransport
    from .receipt_reimport_production import ReimportStore
    from .aupay_card_window_preview import GitHub
    record=validate(configuration(env));require(env.get('MANUAL_SCOPE')=='receipt_confirmation'and env.get('MANUAL_MODE')==('apply'if apply else'preview'))
    info=json.loads(env['GOOGLE_RECEIPT_OWNER_TOKEN_JSON']);require(not any(k.startswith('review_')and k!='review_shared_sources'for k in info))
    github=GitHub(env);guard=lambda:execution_guard(env,record,github);guard()
    settings,native,db,verify=open_context(env,False);folder=review_source_folder(settings,native,env)
    owner=open_registration_observer(env,native.value['manifest'],settings.spreadsheet_id,folder);port,_=_open_port(env,native.value['manifest'],settings.spreadsheet_id,folder)
    from .sheets import SheetsReadPacer
    pacer=SheetsReadPacer();db._read_pacer=pacer
    services=open_services(settings,native,verify,env,read_pacer=pacer);service=services._get('pdf');entry=native.value['receipt_hosted_v1']['requests'][record['request_id']]['posting']['plan']['entry']
    require(port.binding==native.value['receipt_hosted_v1']['requests'][record['request_id']]['posting']['plan']['review_binding'])
    runtime=SimpleNamespace(owner=SimpleNamespace(store=native),review=port,purpose_services=services,
        _fresh=lambda source:require(service.source(json.loads(entry['native_snapshot_json'])['page']['source'],native_ref=entry['native_ref'])==source))
    binding=StateBinding('production_run',settings.spreadsheet_id,env['KAKEIBO_STATE_FOLDER_ID'],env['KAKEIBO_RUN_LEDGER_FILE_ID'])
    parent=DriveStateTransport(read_only_drive_service(),binding);sheets=read_only_sheets_service()
    def observe():
        fin=financial_observation(settings,sheets,include_values=True);registry=service.store.load();catalog=owner.catalog();book,grid=read_grid(owner)
        status=port.normal_scope_status();reg=port._execute('receiptReviewRegistrationStatus',[record['request_id'],True]);st=port.status()
        receiver_ready(record,catalog,st,status,reg,port.binding,port.pending())
        return dict(financial=fin,registry=registry,book=book,grid=grid,catalog=catalog,financial_sha256=fin['financial_sha256'],
            financial_metadata_sha256=fin['financial_metadata_sha256'],registry_sha256=digest(registry),ui_sha256=digest(dict(book=book,grid=grid,catalog=catalog)),
            parent_sha256=sha256(parent.read()).hexdigest(),source_binding_digest=source_fingerprint(runtime,entry))
    if apply:
        writer=drive_service();parent=DriveStateTransport(writer,binding)
        native=ReimportStore(DriveStateTransport(writer,native.transport.binding),native.expected_digest,settings.spreadsheet_id);runtime.owner.store=native
    return reconcile(record=record,native=native,parent=parent,binding=binding,port=port,db=db,store=service.store,observe=observe,guard=guard,apply=apply,
        operator=dict(run_id=int(env['GITHUB_RUN_ID']),sha=env['GITHUB_SHA'],attempt=1))
