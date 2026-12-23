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
DELIVERED='receipt-posted-normal-delivery-completion-v1'
ORDINARY='receipt-posted-ordinary-parent-completion-v1'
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
    (validate_ordinary if type(record)is dict and record.get('schema')==ORDINARY else validate)(record);require(sha256(raw).hexdigest()==record['parent_sha256'])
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

def root_write_transport(transport,wire):
    from .bank_pending_recovery import ReleaseOnlyTransport
    guarded=ReleaseOnlyTransport(transport,sha256(wire).hexdigest())
    guarded.binding=transport.binding  # The original read-only identity is still required after save.
    return guarded


def validate_ordinary(record):
    fields={'schema','failed_run','failed_sha','parent_attempt','initial_parent_exact_b64','source_id','request_id',
        'native_logical_sha256','manifest_digest','review_binding_digest','before_financial_sha256','before_financial_metadata_sha256',
        'effect_evidence_sha256','history_present','evidence_reference',*HASHES}
    require(type(record)is dict and set(record)==fields and record['schema']==ORDINARY
        and type(record['failed_run'])is int and record['failed_run']>0 and type(record['history_present'])is bool)
    for name,pattern in [('failed_sha','[a-f0-9]{40}'),('parent_attempt','[a-f0-9]{32}'),('source_id','[A-Za-z0-9_-]{10,150}')]:
        require(type(record[name])is str and re.fullmatch(pattern,record[name]))
    require(record['request_id']is None or type(record['request_id'])is str and re.fullmatch('[a-f0-9-]{36}',record['request_id']))
    for name in fields-{'schema','failed_run','failed_sha','parent_attempt','source_id','request_id','initial_parent_exact_b64','history_present'}:
        require(type(record[name])is str and re.fullmatch('[a-f0-9]{64}',record[name]))
    require(type(record['initial_parent_exact_b64'])is str and len(record['initial_parent_exact_b64'])<=88000)
    base64.b64decode(record['initial_parent_exact_b64'],validate=True)
    require(record['evidence_reference']==digest({k:v for k,v in record.items()if k!='evidence_reference'}))
    return record


def ordinary_effect(record,native,port,db,financial,readers=None):
    """Existing native reconcile + exact seven-table reversal; never apply/finish."""
    from .receipt_hosted import ReceiptOwner
    from .receipt_hosted_writer import NativeReceiptWriter
    from .models import ReceiptResult,ReceiptItem
    from .receipt_validation import validate_receipt_result
    from . import receipt_review_cases as cases
    from .receipt_review_layout import MAX_ITEMS
    state=ReceiptOwner(native,financial_apply=True).read();item=state['records'][record['source_id']]
    require(state['financial_write_enabled']is True and not state['stopped']and 'review_only_plan'not in state
        and all(q['state']!='started'and q.get('posting',{}).get('phase','complete')=='complete'for q in state['requests'].values())
        and all(r['state']in {'posted','review','held','validated_unposted'}for r in state['records'].values()))
    plan=item['native_plan'];proof=item['native_readback'];rid=record['request_id']
    require(item['state']=='posted'and plan['source']==item['source']and item['source']['classification']=='normal'
        and plan.get('mode')in {None,'receipt-existing-purchase-link-v1'}and 2<=len(plan['rows'])<=MAX_ITEMS+2)
    if rid is not None:
        frozen=port.read(rid);entry=cases.check_case(item['entry']);row=frozen['row'];request=state['requests'][rid]
        require(entry['request_id']==item['active_request']==rid and entry['source']==item['source']and frozen['entry']==entry
            and row[:5]==[rid,entry['case_id'],record['source_id'],entry['source']['version'],entry['source']['sha256']]
            and request['state']=='complete'and row[7]=='記帳済み'and json.loads(row[8])==request['result']
            and digest(json.loads(row[5]))==row[6]==request['snapshot_digest']and request['source_id']==record['source_id'])
        snapshot=json.loads(row[5]);require(cases.validate_snapshot(snapshot,entry)['state']=='検証済み・未記帳')
        corrected=cases.preview(entry,snapshot['operations'],total_confirmed=True)
        parsed=ReceiptResult.model_validate(item['parsed']).model_copy(update={'items':[ReceiptItem(name=i['name'],quantity=i['quantity'],amount=i['amount'],major_category=i['category'][0],minor_category=i['category'][1])for i in corrected['items']]})
        require(request['result']['exact_readback']is True and request['result']['financial_write_count']==len(plan['rows'])
            and request['result']['plan_digest']==plan['digest'])
    else:
        require('entry'not in item and 'active_request'not in item);parsed=ReceiptResult.model_validate(item['parsed'])
    require(parsed.transaction_kind=='purchase'and plan['parsed']==parsed.model_dump()and validate_receipt_result(parsed,db.categories())[0]
        and proof['exact_readback']is True and proof['plan_digest']==plan['digest'])
    outcome,fingerprint=NativeReceiptWriter(db,None,clock=lambda:None,readers=readers).reconcile(plan)
    require(outcome=='written'and proof['ledger_digest']==fingerprint and proof.get('write_count',len(plan['rows']))==len(plan['rows']))
    operations=[dict(table=title,rows=[row for table,row in plan['rows']if table==title])
        for title in dict.fromkeys(table for table,row in plan['rows'])]
    posting.verify_financial(dict(native_plan=dict(operations=operations),
        before_financial_digest=record['before_financial_sha256'],before_financial_metadata_digest=record['before_financial_metadata_sha256']),financial)
    return len(plan['rows'])


def ordinary_archive(record,original,proposed):
    return dict(record_json=json.dumps(record,sort_keys=True,separators=(',',':'),ensure_ascii=True,allow_nan=False),
        original_parent_exact_b64=base64.b64encode(original).decode(),expected_parent_after_sha256=sha256(proposed).hexdigest(),
        financial_effect_already_present=True,financial_write_requests=0,owner_finish_requests=0)


def reconcile_ordinary(*,record,native,parent,binding,port,db,observe,guard,apply,operator,store=None,readers=None):
    """Completed normal source: immutable evidence archive and parent only."""
    from .production_ledger import ProductionLedger
    from .receipt_reimport_production import encoded
    from .receipt_storage import encode_root
    from .bank_pending_recovery import ReleaseOnlyTransport
    validate_ordinary(record);guard();require(digest(native.value['manifest'])==record['manifest_digest'])
    key=record['evidence_reference'];saved=native.value.get(HISTORY,{}).get(key)
    if saved is None:
        require(sha256(native.payload).hexdigest()==record['native_sha256']and digest(native.value)==record['native_logical_sha256']
            and (HISTORY in native.value)==record['history_present'])
        original=parent.read()
    else:
        require(type(saved)is dict and set(saved)=={'record_json','original_parent_exact_b64','expected_parent_after_sha256',
            'financial_effect_already_present','financial_write_requests','owner_finish_requests'}and saved['record_json']==json.dumps(record,sort_keys=True,separators=(',',':'),ensure_ascii=True,allow_nan=False)
            and saved['financial_effect_already_present']is True and saved['financial_write_requests']==saved['owner_finish_requests']==0)
        previous=deepcopy(native.value);previous[HISTORY].pop(key)
        if not record['history_present']:require(previous[HISTORY]=={});previous.pop(HISTORY)
        require(digest(previous)==record['native_logical_sha256']);original=base64.b64decode(saved['original_parent_exact_b64'],validate=True)
    proposed=parent_after(original,binding,record);raw=parent.read();require(raw in (original,proposed))
    if saved is not None:require(encoded(saved)==encoded(ordinary_archive(record,original,proposed)))
    stable_keys=set(HASHES)-{'native_sha256','parent_sha256'}
    def stable():
        seen=observe();require({k:seen[k]for k in stable_keys}=={k:record[k]for k in stable_keys});return seen
    before=stable();count=ordinary_effect(record,native,port,db,before['financial'],readers)
    require(parent.read()==raw and native.transport.read()==native.payload)
    if not apply:return dict(success=True,mode='preview_completed_ordinary',already_posted_rows=count,financial_write_requests=0,owner_finish_requests=0,parent_write_requests=0)
    archive_writes=parent_writes=0
    if saved is None:
        archive=ordinary_archive(record,original,proposed)
        value=deepcopy(native.value);value.setdefault(HISTORY,{})[key]=archive
        wire=encoded(encode_root(value));guard();stable();require(parent.read()==raw and native.transport.read()==native.payload)
        native.transport=root_write_transport(native.transport,wire);native.save(value);require(native.value==value);archive_writes=1
    guard();stable();require(native.transport.read()==native.payload and parent.read()==raw)
    if raw==original:
        ProductionLedger(ReleaseOnlyTransport(parent,sha256(proposed).hexdigest()),binding).release_after_reconciliation('receipts',
            observed_digest=record['parent_sha256'],evidence_reference=key);parent_writes=1
    guard();stable();require(parent.read()==proposed and native.transport.read()==native.payload)
    return dict(success=True,mode='completed_ordinary_existing_effect',already_posted_rows=count,financial_write_requests=0,owner_finish_requests=0,
        parent_write_requests=parent_writes,native_archive_write_requests=archive_writes,operator_run_id=operator['run_id'])


def validate_delivery(record):
    require(type(record)is dict and set(record)=={'schema','failed_run','failed_sha','request_id','native_sha256','ui_sha256',
        'before_native_logical_sha256','original_evidence_reference','before_result_text','evidence_reference'}and record['schema']==DELIVERED
        and type(record['failed_run'])is int and record['failed_run']>0 and re.fullmatch('[a-f0-9]{40}',record['failed_sha'])
        and re.fullmatch('[a-f0-9-]{36}',record['request_id'])and type(record['before_result_text'])is str and 1<=len(record['before_result_text'])<=500)
    require(all(type(record[k])is str and re.fullmatch('[a-f0-9]{64}',record[k])for k in
        ('native_sha256','ui_sha256','before_native_logical_sha256','original_evidence_reference','evidence_reference'))
        and record['evidence_reference']==digest({k:v for k,v in record.items()if k!='evidence_reference'}))
    return record


def original_ui(after,entry,writing,finished,before_result_text):
    """Undo only the independently delivered result; verify the old full UI hash."""
    from .receipt_existing_parent_recovery import _ui_cells
    before={k:deepcopy(after[k])for k in ('book','grid','catalog')}
    rows=before['catalog']['valueRanges'][1]['values'];indices=[i for i,r in enumerate(rows)if r and r[0]==entry['request_id']]
    require(len(indices)==1 and rows[indices[0]]==finished);rows[indices[0]]=deepcopy(writing)
    cells,_,_,_=_ui_cells(before['grid']);cols=[c for(r,c),v in cells.items()if r==0 and v.get('effectiveValue',{}).get('stringValue')==entry['case_id']]
    require(len(cols)==1);column=cols[0];changed=0
    for chunk in before['grid']:
        for sheet in chunk['sheets']:
            for block in sheet.get('data',[]):
                r=8-block.get('startRow',0);c=column-block.get('startColumn',0);data=block.get('rowData',[])
                if 0<=r<len(data)and 0<=c<len(data[r].get('values',[])):
                    cell=data[r]['values'][c];cell['effectiveValue']={'stringValue':before_result_text}
                    if 'formattedValue'in cell:cell['formattedValue']=before_result_text
                    changed+=1
    require(changed==1);complete_ui(before,after,entry,finished)
    return before


def reconcile_delivery(*,record,native,parent,binding,port,db,store,observe,guard,apply,operator):
    """Already-delivered owner result: Root/parent only, NEVER another finish RPC."""
    from .receipt_reimport_production import encoded
    from .receipt_storage import encode_root
    from .bank_pending_recovery import ReleaseOnlyTransport
    from .production_ledger import ProductionLedger
    validate_delivery(record);guard();require(sha256(native.payload).hexdigest()==record['native_sha256'])
    key=record['original_evidence_reference'];archive=native.value[HISTORY][key];original=validate(archive['record'])
    rid=record['request_id'];require(original['request_id']==rid and original['evidence_reference']==key)
    request=native.value['receipt_hosted_v1']['requests'][rid];intent=deepcopy(request['posting']);plan=intent['plan'];entry=plan['entry']
    require(intent['phase']==archive['phase']and intent['phase']in {'publishing','complete'})
    expected_keys={'record','operator','original_parent_exact_b64','expected_parent_after_sha256','financial_effect_already_present','financial_write_requests','phase'}
    if intent['phase']=='complete':expected_keys|={'after_ui_sha256','completion_record','completion_operator'}
    require(set(archive)==expected_keys and archive['financial_effect_already_present']is True
        and type(archive['financial_write_requests'])is int and archive['financial_write_requests']==0)
    failed=archive['operator']if intent['phase']=='publishing'else archive['completion_operator']
    require(failed==dict(run_id=record['failed_run'],sha=record['failed_sha'],attempt=1))
    raw=parent.read();old_parent=base64.b64decode(archive['original_parent_exact_b64']);proposed=parent_after(old_parent,binding,original)
    require(raw in (old_parent,proposed)and archive['expected_parent_after_sha256']==sha256(proposed).hexdigest())
    state=native.value['receipt_hosted_v1']
    require(state['enabled']is True and state['financial_write_enabled']is True and state['stopped']is False and 'review_only_plan'not in state
        and all(r.get('state')!='started'and r.get('posting',{}).get('phase','complete')=='complete'for k,r in state['requests'].items()if k!=rid)
        and all(r['state']in {'posted','review','held','validated_unposted'}for r in state['records'].values()))
    started=deepcopy(intent);started['phase']='writer_started'
    for name in ('readback','result','finished_row'):started.pop(name,None)
    restored=deepcopy(native.value);restored['receipt_hosted_v1']['requests'][rid]['posting']=started;restored[HISTORY].pop(key)
    variants=[restored]
    if not restored[HISTORY]:
        absent=deepcopy(restored);absent.pop(HISTORY);variants.append(absent)
    require(sum(digest(v)==record['before_native_logical_sha256']for v in variants)==1)
    before=observe();require(before['ui_sha256']==record['ui_sha256']and before['parent_sha256']==sha256(raw).hexdigest()
        and all(before[k]==original[k]for k in ('financial_sha256','financial_metadata_sha256','registry_sha256','source_binding_digest')))
    proof=effect_proof(original,started,dict(request,posting=started),before['registry'],before['financial'],db,store)
    result=posting.posted_result(rid,intent['before_row'][6],plan,proof);frozen=port.read(rid);finished=frozen['row']
    require(frozen['entry']==entry and finished[:7]==intent['writing_row'][:7]and finished[7]=='記帳済み'
        and json.loads(finished[8])==result and intent['result']==result and intent['readback']==proof
        and digest(original_ui(before,entry,intent['writing_row'],finished,record['before_result_text']))==original['ui_sha256'])
    if intent['phase']=='publishing':require(raw==old_parent and 'finished_row'not in intent)
    else:
        previous=validate_delivery(archive['completion_record'])
        require(previous['original_evidence_reference']==key and previous['before_native_logical_sha256']==record['before_native_logical_sha256']
            and archive['after_ui_sha256']==before['ui_sha256']and intent['finished_row']==finished)
    require(observe()==before and parent.read()==raw and native.transport.read()==native.payload);guard()
    if not apply:return dict(success=True,mode='preview_delivered_result',financial_write_requests=0,owner_finish_requests=0,parent_write_requests=0)
    if intent['phase']=='publishing':
        value=deepcopy(native.value);intent.update(phase='complete',finished_row=finished);value['receipt_hosted_v1']['requests'][rid]['posting']=intent
        value[HISTORY][key].update(phase='complete',after_ui_sha256=before['ui_sha256'],completion_record=deepcopy(record),completion_operator=operator)
        check_intent(intent,value['receipt_hosted_v1']['requests'][rid],rid);wire=encoded(encode_root(value))
        native.transport=root_write_transport(native.transport,wire);native.save(value)
        require(native.transport.read()==wire and observe()==before and parent.read()==raw);guard()
    if raw==old_parent:
        ProductionLedger(ReleaseOnlyTransport(parent,sha256(proposed).hexdigest()),binding).release_after_reconciliation(
            'receipts',observed_digest=original['parent_sha256'],evidence_reference=record['evidence_reference'])
    require(parent.read()==proposed and native.transport.read()==native.payload);guard()
    return dict(success=True,mode='completed_delivered_result',financial_write_requests=0,owner_finish_requests=0,already_posted_rows=proof['write_count'])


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
    transport=native.transport;native.transport=root_write_transport(transport,wire);native.save(value)
    require(native.transport.read()==wire and parent.read()==raw);guard()
    finished=port.finish(rid,intent['writing_row'],result)
    require(port.read(rid)==dict(entry=entry,row=finished)and finished[:7]==intent['writing_row'][:7]
        and finished[7]=='記帳済み'and json.loads(finished[8])==result)
    after=observe();complete_ui(before,after,entry,finished)
    require({k:v for k,v in after.items()if k not in {'ui_sha256','grid','catalog'}}=={k:v for k,v in before.items()if k not in {'ui_sha256','grid','catalog'}})
    posting.verify_financial(plan,financial_view(after['financial']));require(parent.read()==raw);guard()
    intent.update(phase='complete',finished_row=finished);value['receipt_hosted_v1']['requests'][rid]['posting']=deepcopy(intent)
    value[HISTORY][key].update(phase='complete',after_ui_sha256=after['ui_sha256']);check_intent(intent,value['receipt_hosted_v1']['requests'][rid],rid)
    wire=encoded(encode_root(value));native.transport=root_write_transport(transport,wire);native.save(value)
    require(native.transport.read()==wire and observe()==after and parent.read()==raw);guard()
    ledger=ProductionLedger(ReleaseOnlyTransport(parent,sha256(proposed).hexdigest()),binding)
    ledger.release_after_reconciliation('receipts',observed_digest=record['parent_sha256'],evidence_reference=key)
    require(parent.read()==proposed and native.transport.read()==wire);guard()
    return dict(success=True,mode='completed_existing_effect',financial_write_requests=0,parent_write_requests=1,already_posted_rows=proof['write_count'])

def run_from_environment(env,*,apply):
    from .receipt_parent_recovery import configuration,execution_guard,financial_observation
    from .receipt_confirmation_production import open_context
    from .receipt_purpose_owner import open_services,review_source_folder
    from .receipt_hosted_review import open_registration_observer,open_review
    from .receipt_review_column_cutover import read_grid
    from .google_clients import read_only_sheets_service,read_only_drive_service,drive_service
    from .drive_run_state import StateBinding,DriveStateTransport
    from .receipt_reimport_production import ReimportStore
    from .aupay_card_window_preview import GitHub
    record=configuration(env);kind=record.get('schema')if type(record)is dict else None
    delivered=kind==DELIVERED;ordinary=kind==ORDINARY
    record=(validate_ordinary if ordinary else validate_delivery if delivered else validate)(record)
    require(env.get('MANUAL_SCOPE')=='receipt_confirmation'and env.get('MANUAL_MODE')==('apply'if apply else'preview'))
    info=json.loads(env['GOOGLE_RECEIPT_OWNER_TOKEN_JSON']);require(not any(k.startswith('review_')and k!='review_shared_sources'for k in info))
    github=GitHub(env);guard=lambda:execution_guard(env,record,github);guard()
    settings,native,db,verify=open_context(env,False);folder=review_source_folder(settings,native,env)
    owner=open_registration_observer(env,native.value['manifest'],settings.spreadsheet_id,folder);port=open_review(env,native.value['manifest'],settings.spreadsheet_id,folder)
    from .sheets import SheetsReadPacer
    pacer=SheetsReadPacer();db._read_pacer=pacer
    services=open_services(settings,native,verify,env,read_pacer=pacer);service=services._get('pdf')
    if ordinary:
        from . import receipt_source_identity as identity
        require(digest(port.binding)==record['review_binding_digest'])
        source=native.value['receipt_hosted_v1']['records'][record['source_id']]['source'];pins={};reader=read_only_drive_service()
        def source_digest():
            baseline=identity.lookup(native.value,source);require(baseline is not None)
            def owner_metadata():
                response=port.session.get('https://www.googleapis.com/drive/v3/files/'+record['source_id'],params=dict(fields=identity.FIELDS),timeout=35,allow_redirects=False)
                require(response.status_code==200);return response.json()
            def sa_metadata():return reader.files().get(fileId=record['source_id'],fields=identity.FIELDS).execute(num_retries=0)
            proof=identity.verify(baseline,[owner_metadata(),owner_metadata()],[sa_metadata(),sa_metadata()],pin=pins.get('source'))
            identity.admitted_owner(native.value,proof['owner'],folder);pins['source']=proof;return digest(proof)
    else:
        entry=native.value['receipt_hosted_v1']['requests'][record['request_id']]['posting']['plan']['entry']
        require(port.binding==native.value['receipt_hosted_v1']['requests'][record['request_id']]['posting']['plan']['review_binding'])
        runtime=SimpleNamespace(owner=SimpleNamespace(store=native),review=port,purpose_services=services,
            _fresh=lambda source:require(service.source(json.loads(entry['native_snapshot_json'])['page']['source'],native_ref=entry['native_ref'])==source))
        source_digest=lambda:source_fingerprint(runtime,entry)
    binding=StateBinding('production_run',settings.spreadsheet_id,env['KAKEIBO_STATE_FOLDER_ID'],env['KAKEIBO_RUN_LEDGER_FILE_ID'])
    parent=DriveStateTransport(read_only_drive_service(),binding);sheets=read_only_sheets_service()
    def observe():
        fin=financial_observation(settings,sheets,include_values=True);registry=service.store.load();catalog=owner.catalog();book,grid=read_grid(owner)
        status=port.normal_scope_status();st=port.status();pending=port.pending()
        if record['request_id']is not None:
            reg=port._execute('receiptReviewRegistrationStatus',[record['request_id'],True]);receiver_ready(record,catalog,st,status,reg,port.binding,pending)
        else:
            from .receipt_review_layout import supported_status
            require(pending==[]and st['enabled']is True and not st['stopped']and st['processing_count']==st['financial_write_count']==0
                and supported_status(st)and status['registration_enabled']is True and status['backend_enabled']is True and not status['stopped']
                and status['binding']==st['binding']=={k:v for k,v in port.binding.items()if k!='deployment_id'})
        return dict(financial=fin,registry=registry,book=book,grid=grid,catalog=catalog,financial_sha256=fin['financial_sha256'],
            financial_metadata_sha256=fin['financial_metadata_sha256'],registry_sha256=digest(registry),ui_sha256=digest(dict(book=book,grid=grid,catalog=catalog)),
            parent_sha256=sha256(parent.read()).hexdigest(),source_binding_digest=source_digest())
    if apply:
        writer=drive_service();parent=DriveStateTransport(writer,binding)
        native=ReimportStore(DriveStateTransport(writer,native.transport.binding),native.expected_digest,settings.spreadsheet_id)
        if not ordinary:runtime.owner.store=native
    reconcile_selected=reconcile_ordinary if ordinary else reconcile_delivery if delivered else reconcile
    return reconcile_selected(record=record,native=native,parent=parent,binding=binding,port=port,db=db,store=service.store,observe=observe,guard=guard,apply=apply,
        operator=dict(run_id=int(env['GITHUB_RUN_ID']),sha=env['GITHUB_SHA'],attempt=1))
