"""Explicit one-shot source adoption/registration through the existing owner.

No retry, fake edit event, request-row writer, financial authority or new UUID.
Only the existing common-lock workflow selects this temporary operator action.
"""
from copy import deepcopy
from hashlib import sha256
import re
import json

from . import receipt_source_identity as identity
from .page_receipt_model import digest
from .receipt_reimport_production import encoded
from .drive_run_state import StateError

SCHEMA='receipt-source-restoration-v1'
HISTORY='receipt_source_restoration_history'
OBSERVATIONS={'financial_sha256','financial_metadata_sha256','ui_sha256','other_sheets_sha256','originals_sha256','script_peer_sha256','registry_sha256'}


def packed(record):
    from .receipt_review_column_cutover import pack_archive
    result=pack_archive(checked(record));require(len(encoded(result))<=40000);return result


def from_config(value):
    from .receipt_review_column_cutover import unpack_archive
    return checked(unpack_archive(value) if type(value) is dict and value.get('schema')=='receipt-column-ui-archive-gzip-v1' else value)


def stable_ui(value):
    if isinstance(value,(list,tuple)):return [stable_ui(v) for v in value]
    if type(value) is not dict:return value
    warning=value.get('description')=='KakeiboAI 確認: 固定項目・原本・計算結果の誤編集警告'
    return {k:stable_ui(v) for k,v in value.items() if k not in {'effectiveValue','formattedValue','effectiveFormat'}
            and not (warning and k=='unprotectedRanges')}


def catalog_observation(catalog,rid=None):
    result=deepcopy(catalog);tables=result['valueRanges'];require(len(tables)>=2)
    rows=tables[1].get('values',[])
    if rid is not None:
        matches=[row for row in rows[1:] if row and row[0]==rid];require(len(matches)<=1)
        tables[1]['values']=[row for i,row in enumerate(rows) if i==0 or not row or row[0]!=rid]
    return result


def source_baselines(root,record):
    selected=list(record['baselines']);r=record['registration']
    if r is not None and not any(b['source']==r['entry']['source'] for b in selected):
        baseline=identity.lookup(root,r['entry']['source']);require(baseline is not None);selected.append(baseline)
    return selected


def check_observations(root,record):
    selected=source_baselines(root,record)
    require(set(record['observed_sources'])=={digest(b['source']) for b in selected})
    for b in selected:
        proof=record['observed_sources'][digest(b['source'])]
        require(identity.verify(b,[proof['owner']]*2,[proof['service_account']]*2)==proof)
        if b in record['baselines']:require(proof['owner']==b['owner'] and proof['service_account']==b['service_account'])


def require(value):
    if not value:raise StateError('receipt_source_restoration_changed')


def checked(record):
    try:
        require(type(record) is dict and set(record)=={'schema','native_file_id','review_spreadsheet_id','before_native_sha256','before_root_digest','before_receiver_root_digest',
            'baselines','registration','observations','observed_sources','approval_reference'} and record['schema']==SCHEMA
            and all(re.fullmatch('[A-Za-z0-9_-]{10,150}',record[k]) for k in ('native_file_id','review_spreadsheet_id'))
            and record['native_file_id']!=record['review_spreadsheet_id']
            and type(record['approval_reference']) is str and 1<=len(record['approval_reference'])<=1000
            and set(record['observations'])==OBSERVATIONS
            and all(type(v) is str and re.fullmatch('[a-f0-9]{64}',v) for v in
                    [record['before_native_sha256'],record['before_root_digest'],record['before_receiver_root_digest'],*record['observations'].values()])
            and type(record['baselines']) is list and 0<=len(record['baselines'])<=10
            and (record['baselines'] or record['registration'] is not None))
        require(type(record['observed_sources']) is dict and 1<=len(record['observed_sources'])<=10
                and digest(record['observed_sources'])==record['observations']['originals_sha256'])
        for key,proof in record['observed_sources'].items():
            require(re.fullmatch('[a-f0-9]{64}',key) and set(proof)=={'baseline_digest','owner','service_account'}
                    and re.fullmatch('[a-f0-9]{64}',proof['baseline_digest'])
                    and identity.observation(proof['owner'])==proof['owner']
                    and identity.observation(proof['service_account'])==proof['service_account'])
        for baseline in record['baselines']:identity.check(baseline)
        require(len({digest(b['source']) for b in record['baselines']})==len(record['baselines']))
        r=record['registration']
        if r is not None:
            from .receipt_review_cases import check_case,request_id
            require(type(r) is dict and set(r)=={'entry','snapshot','before_request','trigger_evidence_digest'})
            entry=r['entry'];request_id(entry['request_id'])
            from .receipt_review_purposes import check_case as purpose_case
            (purpose_case if entry.get('schema')=='receipt-review-purpose-v1' else check_case)(entry)
            from .receipt_review_purposes import validate_snapshot
            from .receipt_review_cases import validate_snapshot as general_snapshot
            (validate_snapshot if entry.get('schema')=='receipt-review-purpose-v1' else general_snapshot)(r['snapshot'],entry)
            require((entry.get('kind')=='pdf_accounting' or entry['schema']=='receipt-review-b1')
                    and not entry.get('hold_reason') and re.fullmatch('[a-f0-9]{64}',r['trigger_evidence_digest'])
                    and (not record['baselines'] or any(b['source']==entry['source'] for b in record['baselines'])))
    except (KeyError,TypeError,ValueError):raise StateError('receipt_source_restoration_changed') from None
    return record


def preflight(native,record):
    from .receipt_hosted import ReceiptOwner
    checked(record);state=ReceiptOwner(native).read()
    require(state['financial_write_enabled'] is False and state['stopped'] is False
            and native.transport.binding.file_id==record['native_file_id']
            and sha256(native.payload).hexdigest()==record['before_native_sha256']
            and digest(native.value)==record['before_root_digest']
            and digest(record) not in native.value.get(HISTORY,{}))
    value=deepcopy(native.value)
    from .receipt_shared_sources import KEY,all_bindings
    bindings=all_bindings(value[KEY]) if KEY in value else []
    for baseline in record['baselines']:
        source=baseline['source'];known=state['records'].get(source['source_id'])
        require(any(b['metadata']==baseline['legacy_metadata'] for b in bindings)
                or known is not None and known['source']==source)
        value=identity.add_baseline(value,baseline)
    check_observations(value,record)
    r=record['registration']
    if r is not None:
        require(identity.lookup(value,r['entry']['source']) is not None)
        rid=r['entry']['request_id'];request=state['requests'].get(rid)
        if r['entry']['schema']=='receipt-review-b1':
            require(request is None and r['before_request'] is None and state['records'][r['entry']['source']['source_id']]['entry']==r['entry'])
        else:
            require(request==r['before_request'] and request['state']=='draft' and request['phase']=='intake'
                    and request['entry_digest']==digest(r['entry']) and 'posting' not in request)
        previous=[from_config(h['record_packed']) for h in value.get(HISTORY,{}).values()]
        require(not any(p['registration']['entry']['request_id']==rid for p in previous if p['registration'] is not None))
    return value


COMPLETION_SCHEMA='receipt-source-restoration-delivered-readback-v1'


def completion_record(value):
    require(type(value) is dict and set(value)=={'schema','record_packed','before_native_sha256','before_root_digest','row_digest','peer_properties','failed_run_id','approval_reference','financial_sha256','financial_metadata_sha256','financial_evidence_digest'}
        and value['schema']==COMPLETION_SCHEMA and type(value['failed_run_id']) is str and re.fullmatch('[1-9][0-9]{0,19}',value['failed_run_id'])
        and type(value['approval_reference']) is str and 1<=len(value['approval_reference'])<=1000
        and all(type(value[k]) is str and re.fullmatch('[a-f0-9]{64}',value[k]) for k in ('before_native_sha256','before_root_digest','row_digest','financial_sha256','financial_metadata_sha256','financial_evidence_digest')))
    record=from_config(value['record_packed']);require(record['registration'] is not None)
    peers=value['peer_properties'];rid=record['registration']['entry']['request_id']
    required={'RECEIPT_REVIEW_CONFIG_JSON','RECEIPT_REVIEW_LAYOUT_JSON','RECEIPT_REVIEW_REGISTER_ENABLED'}
    require(type(peers) is dict and required<=set(peers) and len(peers)<=1000 and len(encoded(peers))<=50000
        and all(type(v) is str for v in peers.values()) and digest(peers)==record['observations']['script_peer_sha256']
        and 'RECEIPT_REVIEW_RECOVERED:'+rid not in peers)
    for key,text in peers.items():
        if key in required:continue
        require(re.fullmatch(r'RECEIPT_REVIEW_(?:RECOVERED|REGISTRATION_FAILURE):[a-f0-9-]{36}',key))
        if key.startswith('RECEIPT_REVIEW_RECOVERED:'):require(re.fullmatch('[a-f0-9]{64}',text))
        else:
            diagnostic=json.loads(text)
            require(type(diagnostic) is dict and set(diagnostic)=={'stage','code','at'} and all(type(v) is str for v in diagnostic.values())
                and re.fullmatch('[a-z_]{1,32}',diagnostic['stage']) and re.fullmatch('[a-z_]{1,80}',diagnostic['code'])
                and re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z',diagnostic['at']))
    return record


def completion_preflight(native,completion):
    record=completion_record(completion);key=digest(record);before=native.value
    require(native.transport.binding.file_id==record['native_file_id'] and native.spreadsheet_id==before['manifest']['spreadsheet_id']
        and sha256(native.payload).hexdigest()==completion['before_native_sha256'] and digest(before)==completion['before_root_digest']
        and before.get(HISTORY,{}).get(key)==dict(phase='started',record_packed=completion['record_packed']))
    preimage=deepcopy(before);del preimage[HISTORY][key]
    for baseline in record['baselines']:
        require(identity.lookup(before,baseline['source'])==baseline)
        del preimage[identity.KEY][digest(baseline['source'])]
    candidates=[preimage]
    for namespace in (HISTORY,identity.KEY):
        for candidate in candidates[:]:
            if namespace in candidate and not candidate[namespace]:
                value=deepcopy(candidate);del value[namespace];candidates.append(value)
    require(any(digest(value)==record['before_root_digest'] for value in candidates))
    result=deepcopy(before);result[HISTORY][key]=dict(phase='complete',record_packed=completion['record_packed'],verified=True,
        row_digest=completion['row_digest'],delivered_readback=deepcopy(completion))
    from .receipt_hosted import ReceiptOwner
    from types import SimpleNamespace
    require(ReceiptOwner(SimpleNamespace(value=result)).read()['financial_write_enabled'] is False)
    return result


def guard_history(root):
    history=root.get(HISTORY,{})
    if type(history) is not dict:raise StateError('receipt_hosted_unknown_no_retry')
    seen=set()
    for key,archive in history.items():
        try:
            record=from_config(archive['record_packed']);r=record['registration']
            require(archive['phase']=='complete' and key==digest(record) and archive['verified'] is True
                    and set(archive) in ({'phase','record_packed','verified','row_digest'},
                        {'phase','record_packed','verified','row_digest','delivered_readback'}))
            if 'delivered_readback' in archive:
                completion=archive['delivered_readback']
                require(completion_record(completion)==record and completion['record_packed']==archive['record_packed']
                    and completion['row_digest']==archive['row_digest'])
            for b in record['baselines']:require(identity.lookup(root,b['source'])==b)
            check_observations(root,record)
            if r is not None:
                require(identity.lookup(root,r['entry']['source']) is not None)
                rid=r['entry']['request_id'];require(rid not in seen and re.fullmatch('[a-f0-9]{64}',archive['row_digest']));seen.add(rid)
            else:require(archive['row_digest'] is None)
        except (KeyError,TypeError,ValueError,StateError):raise StateError('receipt_hosted_unknown_no_retry') from None


def operate(native,record,*,guard,observe,inspect,port,apply):
    value=preflight(native,record);key=digest(record);before=deepcopy(native.value)
    def check():
        status=port.status()
        require(status.get('enabled') is True and status.get('stopped') is False and status.get('processing_count')==0
                and status.get('source_identity')==identity.SCHEMA and
                status.get('registration_root_digest')==record['before_receiver_root_digest'] and
                (record['registration'] is None or status.get('registration_restoration')==SCHEMA))
        guard();require(native.transport.read()==native.payload and observe()==record['observations']);inspect()
    check();check()
    if not apply:return dict(found=len(record['baselines']),written=0,registrations=0,financial_write_count=0)
    value.setdefault(HISTORY,{})[key]=dict(phase='started',record_packed=packed(record))
    native.save(value)  # The existing durable write/readback, before the RPC.
    guard();require(native.transport.read()==native.payload)
    row=None
    if record['registration'] is not None:
        r=record['registration'];rid=r['entry']['request_id']
        answer=port.restore_registration(key,record['native_file_id'],sha256(native.payload).hexdigest())
        require(answer==dict(record_digest=key,request_id=rid,registered=True,financial_write_count=0,
                            peer_properties_sha256=record['observations']['script_peer_sha256']))
        actual=port.read(rid);require(actual['entry']==r['entry']);row=actual['row']
        require(port.pending()==[rid] and port.status()['processing_count']==0)
        require(row[:5]==[rid,r['entry']['case_id'],r['entry']['source']['source_id'],r['entry']['source']['version'],r['entry']['source']['sha256']]
                and len(row)==10 and row[5]==json.dumps(r['snapshot'],sort_keys=True,separators=(',',':'),ensure_ascii=True)
                and row[6]==digest(r['snapshot']) and row[7:9]==['受付済み',''])
    guard();actual=observe()
    if row is None:require(actual==record['observations'])
    # The Script independently verifies that only its one-shot fence property
    # changed. Accounting, original identity, registry, UI inputs stay exact.
    require({k:v for k,v in actual.items() if k!='script_peer_sha256'}==
            {k:v for k,v in record['observations'].items() if k!='script_peer_sha256'})
    require(native.value==value and native.transport.read()==native.payload)
    result=deepcopy(value);result[HISTORY][key]=dict(phase='complete',record_packed=packed(record),verified=True,row_digest=digest(row) if row else None)
    require({k:v for k,v in result.items() if k not in {HISTORY,identity.KEY}}==
            {k:v for k,v in before.items() if k not in {HISTORY,identity.KEY}})
    native.save(result);guard_history(native.value);guard()
    return dict(found=len(record['baselines']),written=0,registrations=int(row is not None),financial_write_count=0)


def complete_delivered(native,completion,*,guard,observe,inspect,apply):
    require(type(apply) is bool)
    proposed=completion_preflight(native,completion);record=completion_record(completion);r=record['registration']
    expected=deepcopy(record['observations']);peers=deepcopy(completion['peer_properties'])
    expected.update({k:completion[k] for k in ('financial_sha256','financial_metadata_sha256')})
    peers['RECEIPT_REVIEW_RECOVERED:'+r['entry']['request_id']]=digest(record);expected['script_peer_sha256']=digest(peers)
    before=native.payload
    for _ in range(2):
        guard();require(native.transport.read()==before and observe()==expected);inspect()
    if apply:
        native.save(proposed) # One acknowledgment of the already saved row; never an RPC or append.
        guard();require(native.transport.read()==native.payload and observe()==expected);inspect();guard_history(native.value)
    return dict(found=len(record['baselines']),written=0,registrations=0,financial_write_count=0)


def run_context(settings,native,record,*,authority,port,observer,apply,completion=None):
    """Reuse existing read-only observers; selected only by source_operation."""
    from .google_clients import read_only_drive_service,read_only_sheets_service
    from .receipt_parent_recovery import financial_observation
    from .receipt_review_column_cutover import read_grid
    reader=read_only_drive_service();sheets=read_only_sheets_service()
    r=record['registration'];registry=None
    if r is not None and r['entry'].get('kind')=='pdf_accounting':
        from .receipt_pdf_review import open_reviews
        registry=open_reviews(authority.env,settings).store
    def sources():
        result={}
        baselines=source_baselines(native.value,record)
        for baseline in baselines:
            sid=baseline['source']['source_id'];owners=[];accounts=[]
            for _ in range(2):
                reply=port.session.get('https://www.googleapis.com/drive/v3/files/'+sid,
                    params=dict(fields=identity.FIELDS),timeout=30,allow_redirects=False)
                require(reply.status_code==200);owners.append(reply.json())
                accounts.append(reader.files().get(fileId=sid,fields=identity.FIELDS).execute(num_retries=0))
            proof=identity.verify(baseline,owners,accounts)
            require(proof==record['observed_sources'][digest(baseline['source'])])
            result[digest(baseline['source'])]=proof
        return result
    def observe():
        financial=financial_observation(settings,sheets)
        book=observer.book_metadata();grid=read_grid(observer)
        catalog=catalog_observation(observer.catalog(),r['entry']['request_id'] if r else None)
        return dict(financial,ui_sha256=digest(dict(grid=stable_ui(grid),catalog=catalog)),
            other_sheets_sha256=digest([s for s in book['sheets'] if s['properties']['title']!='確認']),
            originals_sha256=digest(sources()),script_peer_sha256=port.status()['source_binding_operator']['peer_properties_sha256'],
            registry_sha256=digest(registry.load()) if registry else digest(None))
    def inspect():
        require(port.pending()==([r['entry']['request_id']] if completion else []) and port.status()['processing_count']==0)
        if r is None:return
        entry=r['entry'];rid=entry['request_id'];status=port.registration_status(rid)
        require(status['target_request_count']==int(completion is not None) and status['registration_enabled'] is True and status['backend_enabled'] is True and status['stopped'] is False
                and port.lookup_case(entry['case_id'],rid)==entry)
        if completion:
            actual=port.read(rid);require(actual['entry']==entry and digest(actual['row'])==completion['row_digest'])
            row=actual['row']
            require(len(row)==10 and row[:5]==[rid,entry['case_id'],entry['source']['source_id'],entry['source']['version'],entry['source']['sha256']]
                and row[5]==json.dumps(r['snapshot'],sort_keys=True,separators=(',',':'),ensure_ascii=True)
                and row[6]==digest(r['snapshot']) and row[7:9]==['受付済み',''])
        if registry:
            from .receipt_purpose_owner import observe_pdf
            require(observe_pdf(registry,'pdf_accounting',entry['native_ref']['key'])==json.loads(entry['native_snapshot_json']))
            matches=[u for page in registry.load()['pages'].values() for key,u in page['units'].items() if key==entry['native_ref']['key']]
            require(len(matches)==1 and matches[0].get('intent') is None and matches[0].get('posting_authority') is None and matches[0]['status']!='imported')
            from .pdf_intake_runner import ledger_source_id
            sid=ledger_source_id(entry['native_ref']['key'])
        else:sid=entry['source']['source_id']
        financial=financial_observation(settings,sheets)
        require(financial=={k:record['observations'][k] for k in ('financial_sha256','financial_metadata_sha256')})
        from .sheets import SheetsDB
        db=SheetsDB(settings.spreadsheet_id,service=sheets,read_retry_attempts=1)
        ids={sid,'receipt:'+sid,'R-'+sid}
        for title in ('レシート','支出明細','取込データ'):
            require(not any(any(type(v) is str and v in ids for v in row) for row in db.get_raw("'"+title+"'!A:Z")))
    if completion is None:return operate(native,record,guard=authority.check,observe=observe,inspect=inspect,port=port,apply=apply)
    require(completion_record(completion)==record)
    return complete_delivered(native,completion,guard=authority.check,observe=observe,inspect=inspect,apply=apply)
