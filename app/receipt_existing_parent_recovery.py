"""Exact no-effect existing-review failure: archive then release, never replay.

Reuses the receipt-confirmation operator, common concurrency, owner settings,
native v2 store and exact-payload transport. Requires a separate owner approval.
"""
import base64,json,re
from types import SimpleNamespace
from copy import deepcopy
from hashlib import sha256

from .drive_run_state import StateError,StateBinding,DriveStateTransport
from .page_receipt_model import digest
from .production_ledger import ProductionLedger,validate_ledger
from .receipt_reimport_production import encoded,ReimportStore
from .receipt_parent_recovery import require,configuration,execution_guard,financial_observation

SCHEMA='receipt-existing-review-parent-reconciliation-v1'
FENCED='receipt-fenced-intake-reconciliation-v1'
DELIVERED='receipt-delivered-intake-completion-v1'
HISTORY='receipt_existing_review_parent_reconciliation_history'
OBSERVATIONS=('financial_sha256','financial_metadata_sha256','ui_sha256','sources_sha256','manual_sha256')
FENCED_OBSERVATIONS=('financial_sha256','financial_metadata_sha256','ui_sha256','registry_sha256','source_identity_sha256','receiver_sha256')


def observation_names(record):
    return FENCED_OBSERVATIONS if type(record)is dict and record.get('schema')==FENCED else OBSERVATIONS


def validate_record(record):
    fields={'schema','failed_run','failed_sha','parent_sha256','parent_attempt','native_sha256','manifest_digest',
        'initial_parent_exact_b64','failure_evidence_sha256','evidence_reference','case_count',*observation_names(record)}
    if type(record)is dict and record.get('schema')==FENCED:fields.add('intake')
    require(type(record) is dict and set(record)==fields and record['schema']in {SCHEMA,FENCED},'receipt_existing_recovery_record_invalid')
    require(type(record['failed_run']) is int and record['failed_run']>0 and type(record['case_count']) is int and 1<=record['case_count']<=1000
        and type(record['failed_sha']) is str and re.fullmatch('[a-f0-9]{40}',record['failed_sha'])
        and type(record['parent_attempt']) is str and re.fullmatch('[a-f0-9]{32}',record['parent_attempt']),'receipt_existing_recovery_record_invalid')
    for key in fields-{'schema','failed_run','failed_sha','parent_attempt','initial_parent_exact_b64','case_count','intake'}:
        require(type(record[key]) is str and re.fullmatch('[a-f0-9]{64}',record[key]),'receipt_existing_recovery_record_invalid')
    try:
        require(type(record['initial_parent_exact_b64']) is str and len(record['initial_parent_exact_b64'])<=88000,'receipt_existing_recovery_record_invalid')
        base64.b64decode(record['initial_parent_exact_b64'],validate=True)
    except ValueError:raise StateError('receipt_existing_recovery_record_invalid') from None
    require(record['evidence_reference']==digest({k:v for k,v in record.items() if k!='evidence_reference'}),'receipt_existing_recovery_evidence_changed')
    if record['schema']==FENCED:
        from .receipt_review_purposes import check_case
        from .receipt_source_identity import check
        item=record['intake'];require(type(item)is dict and set(item)=={'entry','request','native_item','initial_root_digest','baseline','owner_policy'},'receipt_existing_recovery_record_invalid')
        entry=check_case(item['entry']);check(item['baseline'])
        require(entry['kind']=='intake' and entry['purpose']=='METADATA_REVIEW' and not entry['hold_reason']
            and entry['source']['classification']=='unknown' and item['baseline']['source']==entry['source']
            and re.fullmatch('[a-f0-9]{64}',item['initial_root_digest']), 'receipt_existing_recovery_record_invalid')
    return record


def proposed_parent(raw,binding,record):
    validate_record(record);require(sha256(raw).hexdigest()==record['parent_sha256'],'receipt_existing_recovery_parent_changed')
    current=validate_ledger(raw,binding);initial=validate_ledger(base64.b64decode(record['initial_parent_exact_b64']),binding)
    expected=deepcopy(initial);expected['generation']+=2
    before=initial['sources']['receipts']
    require(before['phase']=='ready' and not before['attempt'] and not before['error']
        and all(v['phase']=='ready' and not v['attempt'] and not v['error'] for v in initial['sources'].values()),'receipt_existing_recovery_parent_changed')
    expected['sources']['receipts'].update(phase='pending',attempt=record['parent_attempt'],error='source_execution_failed')
    require(current==expected,'receipt_existing_recovery_parent_changed')
    class Memory:
        def __init__(self):self.raw=raw
        def read(self):return self.raw
        def write(self,value):self.raw=value
    memory=Memory()
    ProductionLedger(memory,binding).release_after_reconciliation('receipts',observed_digest=record['parent_sha256'],evidence_reference=record['evidence_reference'])
    return memory.raw


def preflight(native,record):
    from .receipt_hosted import ReceiptOwner
    from .receipt_normal_scope import completed
    validate_record(record)
    require(sha256(native.payload).hexdigest()==record['native_sha256'] and digest(native.value['manifest'])==record['manifest_digest']
        and native.storage_enabled,'receipt_existing_recovery_native_changed')
    fenced=record['schema']==FENCED
    rid=record['intake']['entry']['request_id'] if fenced else None
    completed(native.value)
    if fenced:
        # Validate only the exact prospective nonfinancial completion in memory.
        # Ordinary ReceiptOwner.read still rejects EVERY started request.
        original=native.value['receipt_hosted_v1']['requests'].get(rid)
        require(original==record['intake']['request'] and original['state']=='started'
            and original['phase']=='intake' and original['kind']=='intake' and 'posting'not in original,'receipt_existing_recovery_unresolved')
        proposed=deepcopy(native.value);proposed['receipt_hosted_v1']['requests'][rid]['state']='draft'
        state=ReceiptOwner(SimpleNamespace(value=proposed),financial_apply=True).read()
        state['requests'][rid]=deepcopy(original)
    else:state=ReceiptOwner(native).read()
    require(state['financial_write_enabled']is fenced and not state['stopped'] and 'review_only_plan' not in state
        and not any((r['state']=='started' and key!=rid) or r.get('posting',{}).get('phase','complete')!='complete' for key,r in state['requests'].items())
        and not any(r['state'] not in {'posted','review','held','validated_unposted'} for r in state['records'].values()),'receipt_existing_recovery_unresolved')
    require(HISTORY not in native.value or digest(record) not in native.value[HISTORY],'receipt_existing_recovery_already_archived')
    if fenced:
        from . import receipt_source_identity as identity
        item=record['intake'];entry=item['entry'];request=item['request'];key=entry['native_ref']['key']
        require(state['requests'].get(rid)==request and request['state']=='started' and request['phase']=='intake'
            and request['entry_digest']==digest(entry) and request['snapshot_digest']==entry['baseline_digest']
            and request['native_ref']==entry['native_ref'] and 'posting'not in request,'receipt_existing_recovery_unresolved')
        original=native.value['confirmation_items'].get(key)
        require(original==item['native_item'] and original['kind']=='intake' and original['status']=='waiting'
            and original['inputs']==['']*8 and digest(original)==entry['native_ref']['snapshot_digest']
            and json.loads(entry['native_snapshot_json'])==original,'receipt_existing_recovery_unresolved')
        before=deepcopy(native.value);before['receipt_hosted_v1']['requests'].pop(rid);before['confirmation_items'].pop(key)
        require(digest(before)==item['initial_root_digest'],'receipt_existing_recovery_unresolved')
        require(item['owner_policy']==identity.proposed_owner_policy(native.value),'receipt_existing_recovery_unresolved')
        proposed=deepcopy(native.value);proposed[identity.OWNER_POLICY]=deepcopy(item['owner_policy'])
        identity.admitted_owner(proposed,item['baseline']['owner'],item['owner_policy']['folder_id'])


def delivered_preflight(native,record,completion):
    """Reconstruct the exact old wire; never accept a partially known Root."""
    from . import receipt_source_identity as identity
    from .receipt_storage import decode_root
    from .receipt_review_column_cutover import unpack_archive
    validate_record(record)
    require(record['schema']==FENCED and type(completion)is dict and set(completion)=={
        'schema','native_sha256','ui_sha256','effect_proof_sha256','delivery_operator','evidence_reference'}
        and completion['schema']==DELIVERED,'receipt_existing_recovery_record_invalid')
    for key in ('native_sha256','ui_sha256','effect_proof_sha256','evidence_reference'):
        require(type(completion[key])is str and re.fullmatch('[a-f0-9]{64}',completion[key]),'receipt_existing_recovery_record_invalid')
    require(completion['evidence_reference']==digest(dict(record_digest=digest(record),
        **{k:v for k,v in completion.items()if k!='evidence_reference'}))
        and sha256(native.payload).hexdigest()==completion['native_sha256'],'receipt_existing_recovery_native_changed')
    key=digest(record);archive=native.value.get(HISTORY,{}).get(key)
    require(type(archive)is dict and set(archive)=={'schema','record_packed','original_parent_exact_b64',
        'expected_parent_after_sha256','operator','financial_write_reached','automatic_resume','delivery_phase'}
        and archive['schema']==FENCED and unpack_archive(archive['record_packed'])==record
        and archive['delivery_phase']=='started'and archive['operator']==completion['delivery_operator']
        and archive['financial_write_reached']is False and archive['automatic_resume']is False,'receipt_existing_recovery_unresolved')
    # The first save changed no hosted record/request. Retain their original
    # compressed wire bytes; recompression on another Python/zlib build is not
    # an exact reconstruction of the old physical document.
    original=json.loads(native.payload);original[HISTORY].pop(key);variants=[original]
    if not original[HISTORY]:
        absent=deepcopy(original);absent.pop(HISTORY);variants.append(absent)
    for namespace in (identity.OWNER_POLICY,identity.KEY):
        more=[]
        for v in variants:
            copy=deepcopy(v)
            if namespace==identity.OWNER_POLICY:
                require(copy.get(namespace)==record['intake']['owner_policy'],'receipt_existing_recovery_unresolved');copy.pop(namespace)
            else:
                baseline=record['intake']['baseline'];pool=copy.get(namespace,{})
                require(pool.get(digest(baseline['source']))==baseline,'receipt_existing_recovery_unresolved')
                pool.pop(digest(baseline['source']))
                if not pool:
                    empty=deepcopy(copy);empty.pop(namespace,None);more.append(empty)
            more.append(copy)
        variants+=more
    found={encoded(v):v for v in variants if sha256(encoded(v)).hexdigest()==record['native_sha256']}
    require(len(found)==1,'receipt_existing_recovery_native_changed');raw,old=next(iter(found.items()))
    preflight(SimpleNamespace(value=decode_root(old),payload=raw,storage_enabled=native.storage_enabled),record)
    return archive


def complete_delivered(*,record,completion,parent,binding,native,observe,verify,guard,apply,operator):
    """Read back an existing delivery; zero intake/registration RPCs."""
    from .receipt_storage import encode_root
    from .bank_pending_recovery import ReleaseOnlyTransport
    guard();archive=delivered_preflight(native,record,completion);raw=parent.read();proposed=proposed_parent(raw,binding,record)
    require(base64.b64decode(archive['original_parent_exact_b64'])==raw
        and archive['expected_parent_after_sha256']==sha256(proposed).hexdigest(),'receipt_existing_recovery_parent_changed')
    expected={k:record[k]for k in FENCED_OBSERVATIONS};expected['ui_sha256']=completion['ui_sha256']
    entry=record['intake']['entry'];require(verify()==entry and observe()==expected,'receipt_existing_recovery_snapshot_changed')
    guard();require(verify()==entry and observe()==expected and parent.read()==raw and native.transport.read()==native.payload,
        'receipt_existing_recovery_snapshot_changed')
    if not apply:return dict(success=True,mode='preview',parent_write_requests=0,native_archive_write_requests=0,financial_write_requests=0)
    value=deepcopy(native.value);value['receipt_hosted_v1']['requests'][entry['request_id']]['state']='draft'
    value[HISTORY][digest(record)].update(delivery_phase='complete',after_ui_sha256=completion['ui_sha256'],
        completion_operator=operator,completion_evidence=deepcopy(completion))
    wire=encoded(encode_root(value));native.transport=ReleaseOnlyTransport(native.transport,sha256(wire).hexdigest());native.save(value)
    guard();require(verify()==entry and observe()==expected,'receipt_existing_recovery_snapshot_changed')
    ledger=ProductionLedger(ReleaseOnlyTransport(parent,sha256(proposed).hexdigest()),binding)
    require(ledger.payload==raw,'receipt_existing_recovery_parent_changed')
    ledger.release_after_reconciliation('receipts',observed_digest=record['parent_sha256'],evidence_reference=digest(record))
    guard();require(parent.read()==proposed and native.transport.read()==wire and verify()==entry and observe()==expected,
        'receipt_existing_recovery_readback_failed')
    return dict(success=True,mode='reconciled_stop',parent_write_requests=1,native_archive_write_requests=1,
        financial_write_requests=0,intake_requests=0,old_attempt_archived=True,automatic_resume=False)


def reconcile(*,record,parent,binding,native,observe,guard,apply,operator,deliver=None,completion=None,verify=None):
    if completion is not None:return complete_delivered(record=record,completion=completion,parent=parent,binding=binding,
        native=native,observe=observe,verify=verify,guard=guard,apply=apply,operator=operator)
    from .receipt_storage import encode_root
    from .bank_pending_recovery import ReleaseOnlyTransport
    guard();preflight(native,record);raw=parent.read();proposed=proposed_parent(raw,binding,record)
    before=observe();require(before=={k:record[k] for k in observation_names(record)},'receipt_existing_recovery_snapshot_changed')
    key=digest(record);archive=dict(schema=record['schema'],record=deepcopy(record),original_parent_exact_b64=base64.b64encode(raw).decode(),
        expected_parent_after_sha256=sha256(proposed).hexdigest(),operator=operator,financial_write_reached=False,automatic_resume=False)
    value=deepcopy(native.value);value.setdefault(HISTORY,{})[key]=archive
    if record['schema']==FENCED:
        from . import receipt_source_identity as identity
        from .receipt_review_column_cutover import pack_archive
        archive.pop('record');archive['record_packed']=pack_archive(record);archive['delivery_phase']='started'
        value[identity.OWNER_POLICY]=deepcopy(record['intake']['owner_policy'])
        value=identity.add_baseline(value,record['intake']['baseline'])
    wire=encoded(encode_root(value))
    if not apply:
        require(observe()==before and parent.read()==raw and native.transport.read()==native.payload,'receipt_existing_recovery_snapshot_changed')
        return dict(success=True,mode='preview',parent_write_requests=0,native_archive_write_requests=0,financial_write_requests=0)
    guard();require(parent.read()==raw and native.transport.read()==native.payload and observe()==before,'receipt_existing_recovery_snapshot_changed')
    original_transport=native.transport
    native.transport=ReleaseOnlyTransport(original_transport,sha256(wire).hexdigest());native.save(value)
    require(native.transport.read()==wire and native.value[HISTORY][key]==archive,'receipt_existing_recovery_archive_unknown')
    expected=before
    if record['schema']==FENCED:
        require(deliver is not None,'receipt_existing_recovery_delivery_required')
        guard();require(parent.read()==raw and observe()==before,'receipt_existing_recovery_snapshot_changed')
        deliver(record['intake']['entry'])  # Existing owner intake; never registration or request-row writes.
        expected=observe()
        require({k:v for k,v in expected.items()if k!='ui_sha256'}=={k:v for k,v in before.items()if k!='ui_sha256'},'receipt_existing_recovery_snapshot_changed')
        value=deepcopy(native.value);rid=record['intake']['entry']['request_id']
        require(value['receipt_hosted_v1']['requests'][rid]==record['intake']['request'],'receipt_existing_recovery_unresolved')
        value['receipt_hosted_v1']['requests'][rid]['state']='draft'
        value[HISTORY][key].update(delivery_phase='complete',after_ui_sha256=expected['ui_sha256'])
        wire=encoded(encode_root(value));native.transport=ReleaseOnlyTransport(original_transport,sha256(wire).hexdigest());native.save(value)
    guard();require(observe()==expected,'receipt_existing_recovery_snapshot_changed')
    ledger=ProductionLedger(ReleaseOnlyTransport(parent,sha256(proposed).hexdigest()),binding)
    require(ledger.payload==raw,'receipt_existing_recovery_parent_changed')
    ledger.release_after_reconciliation('receipts',observed_digest=record['parent_sha256'],evidence_reference=key)
    guard();require(parent.read()==proposed and native.transport.read()==wire and observe()==expected,'receipt_existing_recovery_readback_failed')
    return dict(success=True,mode='reconciled_stop',parent_write_requests=1,native_archive_write_requests=2 if record['schema']==FENCED else 1,financial_write_requests=0,
        old_attempt_archived=True,automatic_resume=False)


def observe(settings,sheets,owner,port,native,record,registry_read=None):
    if record['schema']==FENCED:return observe_fenced(settings,sheets,owner,port,native,record,registry_read)
    from .receipt_review_column_cutover import read_grid,original_metadata
    from .receipt_normal_scope import completed
    full=financial_observation(settings,sheets);catalog=owner.catalog();book,grid=read_grid(owner)
    entries=[json.loads(r[4]) for r in catalog['valueRanges'][0]['values'][1:]]
    require(len(entries)==record['case_count'] and port.pending()==[],'receipt_existing_recovery_receiver_changed')
    status=port.status();normal=port.normal_scope_status();archive=completed(native.value)
    binding={k:v for k,v in archive['config']['after_binding'].items() if k!='deployment_id'}
    require(status['binding']==normal['binding']==binding and status['enabled'] is True and status['stopped'] is False
        and status['processing_count']==0 and status['financial_write_count']==0 and normal['registration_enabled'] is True
        and normal['backend_enabled'] is True and normal['stopped'] is False,'receipt_existing_recovery_receiver_changed')
    sources={e['source']['source_id']:e['source'] for e in entries if e.get('source')}
    fixed={e['source']['source_id']:e['source'] for e in archive['legacy_plan']['entries']}
    originals=original_metadata(port,sources,fixed,archive['config']['before_binding']['folder_id'],native.value['manifest']['owner_email'])
    manual=sheets.spreadsheets().values().get(spreadsheetId=settings.spreadsheet_id,range="'_手入力受付'!A1:F1000",valueRenderOption='UNFORMATTED_VALUE').execute(num_retries=0).get('values',[])
    require(owner.catalog()==catalog,'receipt_existing_recovery_receiver_changed')
    return dict(**full,ui_sha256=digest(dict(book=book,grid=grid,catalog=catalog,status=status,normal_status=normal)),
        sources_sha256=digest(originals),manual_sha256=digest(manual))


def observe_fenced(settings,sheets,owner,port,native,record,registry_read):
    from .receipt_review_column_cutover import read_grid
    from . import receipt_source_identity as identity
    from .google_clients import read_only_drive_service
    full=financial_observation(settings,sheets);catalog=owner.catalog();book,grid=read_grid(owner)
    entry=record['intake']['entry'];rid=entry['request_id'];entries=[json.loads(r[4])for r in catalog['valueRanges'][0].get('values',[])[1:]]
    matches=[e for e in entries if e['case_id']==entry['case_id'] or e['request_id']==rid]
    require(matches in ([],[entry]) and len(entries)==record['case_count']+bool(matches)
        and not any(r and r[0]==rid for r in catalog['valueRanges'][1].get('values',[])[1:]) and port.pending()==[],
        'receipt_existing_recovery_receiver_changed')
    normal=port.normal_scope_status();require(normal.get('backend_enabled')is True and normal.get('registration_enabled')is True
        and normal.get('stopped')is False,'receipt_existing_recovery_receiver_changed')
    reader=read_only_drive_service();owners=[];accounts=[];sid=entry['source']['source_id']
    for _ in range(2):
        reply=port.session.get('https://www.googleapis.com/drive/v3/files/'+sid,params=dict(fields=identity.FIELDS),timeout=30,allow_redirects=False)
        require(reply.status_code==200,'receipt_existing_recovery_source_changed');owners.append(reply.json())
        accounts.append(reader.files().get(fileId=sid,fields=identity.FIELDS).execute(num_retries=0))
    proof=identity.verify(record['intake']['baseline'],owners,accounts)
    # The existing read-only registry opener is supplied by the production env;
    # no page, source content, AI client or writable Sheet capability is opened.
    require(callable(registry_read),'receipt_existing_recovery_record_invalid');registry=registry_read()
    require(owner.catalog()==catalog and native.transport.read()==native.payload,'receipt_existing_recovery_receiver_changed')
    return dict(**full,ui_sha256=digest(dict(book=book,grid=grid,catalog=catalog)),registry_sha256=digest(registry),
        source_identity_sha256=digest(proof),receiver_sha256=digest(normal))


def _ui_cells(chunks):
    cells={};shape=None;columns={};rows={}
    for chunk in chunks:
        sheet=chunk['sheets'][0];current={k:v for k,v in sheet.items()if k!='data'}
        require(shape in (None,current),'receipt_existing_recovery_receiver_changed');shape=current
        for block in sheet.get('data',[]):
            for n,row in enumerate(block.get('rowData',[]),block.get('startRow',0)):
                for c,cell in enumerate(row.get('values',[]),block.get('startColumn',0)):
                    if cell:require((n,c)not in cells,'receipt_existing_recovery_receiver_changed');cells[n,c]=cell
            for n,v in enumerate(block.get('columnMetadata',[]),block.get('startColumn',0)):
                require(n not in columns or columns[n]==v,'receipt_existing_recovery_receiver_changed');columns[n]=v
            for n,v in enumerate(block.get('rowMetadata',[]),block.get('startRow',0)):
                require(n not in rows or rows[n]==v,'receipt_existing_recovery_receiver_changed');rows[n]=v
    return cells,shape,columns,rows


def deliver_fenced(owner,port,entry):
    """One proven absent intake, existing Script acknowledgement and UI codec."""
    from . import receipt_review_purposes as p,receipt_review_layout as layout
    from .receipt_review_column_cutover import read_grid
    from .receipt_source_restoration import stable_ui
    before=owner.catalog();book,grid=read_grid(owner);old,shape,columns,rows=_ui_cells(grid)
    require(port.lookup_case(entry['case_id'],entry['request_id'])is None and port.pending()==[],'receipt_existing_recovery_delivery_changed')
    require(port.lookup_case(entry['case_id'],entry['request_id'])is None and owner.catalog()==before,'receipt_existing_recovery_delivery_changed')
    answer=port.intake(entry,p.make_row(entry))
    require(answer==dict(case_id=entry['case_id'],request_id=entry['request_id'],entry_digest=digest(entry),verified=True)
        and port.lookup_case(entry['case_id'],entry['request_id'])==entry,'receipt_existing_recovery_delivery_unknown')
    after=owner.catalog();newbook,newgrid=read_grid(owner);current,newshape,newcolumns,newrows=_ui_cells(newgrid)
    bt,at=before['valueRanges'],after['valueRanges'];require(len(bt)==len(at),'receipt_existing_recovery_delivery_changed')
    for index,(b,a)in enumerate(zip(bt,at)):
        if index:require(a==b,'receipt_existing_recovery_delivery_changed');continue
        bvalues=b.get('values',[]);av=a.get('values',[])
        require(av[:len(bvalues)]==bvalues and len(av)==len(bvalues)+1 and json.loads(av[-1][4])==entry
            and av[-1][5]==digest(entry) and av[-1][6]==entry['request_id'],'receipt_existing_recovery_delivery_changed')
    value=lambda cell:next(iter(cell.get('effectiveValue',cell.get('userEnteredValue',{})).values()),'')
    found=[c for(n,c),cell in current.items()if n==0 and value(cell)==entry['case_id']]
    require(len(found)==1,'receipt_existing_recovery_delivery_changed');col=found[0]
    require(all(not cell.get('userEnteredValue') and not cell.get('note') for(n,c),cell in old.items()if c==col),'receipt_existing_recovery_delivery_changed')
    for pos in old.keys()|current.keys():
        if pos[1]!=col:require(stable_ui(old.get(pos,{}))==stable_ui(current.get(pos,{})),'receipt_existing_recovery_old_input_changed')
    actual=layout.from_column([value(current.get((n,col),{}))for n in range(len(layout.fields()))],entry)
    expected=layout.expand(p.make_row(entry),entry)
    require([v for i,v in enumerate(actual)if i not in {4,5,6}]==[v for i,v in enumerate(expected)if i not in {4,5,6}],
        'receipt_existing_recovery_delivery_changed')
    for b,a in [(shape,newshape)]:
        previous=b['properties']['gridProperties']['columnCount'];now=a['properties']['gridProperties']['columnCount']
        require(now==previous+1,'receipt_existing_recovery_delivery_changed');a['properties']['gridProperties']['columnCount']=previous
        # The existing intake expands shared row groups when ANY retained
        # case needs those product slots. Predict that exact presentation
        # change; never accept arbitrary grouping or dimension differences.
        expanded=intake_group_expansion(current,after,b,a,layout)
        require(stable_ui(a)==stable_ui(b),'receipt_existing_recovery_old_input_changed')
    for n in columns.keys()|newcolumns.keys():
        if n!=col:require(columns.get(n if n<col else n-1,{})==newcolumns.get(n,{}),'receipt_existing_recovery_old_input_changed')
    for n in rows.keys()|newrows.keys():
        b,a=deepcopy(rows.get(n,{})),deepcopy(newrows.get(n,{}))
        if n in expanded:
            require(a.get('hiddenByUser',False)is False,'receipt_existing_recovery_old_input_changed')
            b.pop('hiddenByUser',None);a.pop('hiddenByUser',None)
        require(b==a,'receipt_existing_recovery_old_input_changed')
    for b,a in zip(book['sheets'],newbook['sheets']):
        if b['properties']['title']=='確認':
            a['properties']['gridProperties']['columnCount']=b['properties']['gridProperties']['columnCount']
            intake_group_expansion(current,after,b,a,layout)
    require(stable_ui(book)==stable_ui(newbook),'receipt_existing_recovery_old_input_changed')


def intake_group_expansion(cells,catalog,before,after,layout):
    entries={json.loads(r[4])['case_id']:json.loads(r[4])for r in catalog['valueRanges'][0]['values'][1:]};used=0
    value=lambda cell:next(iter(cell.get('effectiveValue',cell.get('userEnteredValue',{})).values()),'')
    for(n,c),cell in cells.items():
        if n!=0 or value(cell)not in entries:continue
        row=layout.from_column([value(cells.get((i,c),{}))for i in range(len(layout.fields()))],entries[value(cell)])
        for i in range(layout.LEGACY_ITEMS,layout.MAX_ITEMS):
            v=row[layout.item_offset(i):layout.item_offset(i)+9]
            if any(x!=''for x in v[:5]) or v[5]not in {'','商品'}or v[6]not in {'','指定なし'}or v[7]not in {'','採用'}:used=max(used,i+1)
    original=before.get('rowGroups',[]);current=after.get('rowGroups',[])
    require(len(original)==len(current),'receipt_existing_recovery_old_input_changed');expanded=set()
    expected_ranges=[dict(sheetId=before['properties']['sheetId'],dimension='ROWS',startIndex=a,endIndex=b)for a,b in layout.foldable_ranges()]
    for n,(b,a)in enumerate(zip(original,current)):
        require(b['range']in expected_ranges and b.get('depth')==1,'receipt_existing_recovery_old_input_changed')
        start=layout.LEGACY_ITEMS*(expected_ranges.index(b['range'])+1)
        if used>start:
            require(a.get('collapsed',False)is False,'receipt_existing_recovery_old_input_changed')
            # Normalize just this independently predicted false/default flag.
            after['rowGroups'][n]=dict(a,collapsed=b.get('collapsed',False))
            if 'collapsed'not in b:after['rowGroups'][n].pop('collapsed')
            expanded.update(range(b['range']['startIndex'],b['range']['endIndex']))
    return expanded


def run_from_environment(env,*,apply):
    record=validate_record(configuration(env))
    require(env.get('MANUAL_SCOPE')=='receipt_confirmation' and env.get('MANUAL_MODE')==('apply' if apply else 'preview'),
        'receipt_existing_recovery_scope_required')
    info=json.loads(env.get('GOOGLE_RECEIPT_OWNER_TOKEN_JSON','null'))
    require(type(info) is dict and not any(k.startswith('review_') and k!='review_shared_sources' for k in info),
        'receipt_existing_recovery_competing_configuration')
    from .aupay_card_window_preview import GitHub
    from .receipt_confirmation_production import open_context
    from .receipt_purpose_owner import review_source_folder
    from .receipt_hosted_review import open_registration_observer,_open_port
    from .google_clients import read_only_drive_service,read_only_sheets_service,drive_service
    github=GitHub(env);guard=lambda:execution_guard(env,record,github)
    completion=info.get('receipt_parent_reconciliation_completion')
    guard();settings,native,_,_=open_context(env,False)
    if completion is None:preflight(native,record)
    else:delivered_preflight(native,record,completion)
    folder=review_source_folder(settings,native,env);owner=open_registration_observer(env,native.value['manifest'],settings.spreadsheet_id,folder)
    port,_=_open_port(env,native.value['manifest'],settings.spreadsheet_id,folder)
    binding=StateBinding('production_run',settings.spreadsheet_id,env['KAKEIBO_STATE_FOLDER_ID'],env['KAKEIBO_RUN_LEDGER_FILE_ID'])
    parent=DriveStateTransport(read_only_drive_service(),binding);proposed_parent(parent.read(),binding,record)
    if record['schema']==FENCED:
        from .receipt_pdf_review import open_reviews
        require(port.status().get('source_owner_policy')=='existing-native-owners-v1','receipt_existing_recovery_receiver_changed')
    if apply:
        writer=drive_service();parent=DriveStateTransport(writer,binding)
        native=ReimportStore(DriveStateTransport(writer,native.transport.binding),native.expected_digest,settings.spreadsheet_id)
    sheets=read_only_sheets_service()
    from .receipt_review_column_cutover import read_grid
    from .receipt_source_operation import verify_intake_view
    return reconcile(record=record,parent=parent,binding=binding,native=native,
        observe=lambda:observe(settings,sheets,owner,port,native,record,
            (lambda:open_reviews(env,settings).store.load())if record['schema']==FENCED else None),guard=guard,apply=apply,
        operator=dict(run_id=int(env['GITHUB_RUN_ID']),sha=env['GITHUB_SHA'],attempt=1),
        deliver=(lambda entry:deliver_fenced(owner,port,entry))if record['schema']==FENCED else None,
        completion=completion,verify=(lambda:verify_intake_view(owner.catalog(),read_grid(owner),dict(
            case_id=record['intake']['entry']['case_id'],request_id=record['intake']['entry']['request_id'],entry_digest=digest(record['intake']['entry']))))if completion is not None else None)
