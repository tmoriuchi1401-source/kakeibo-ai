"""Fixed OFF inbox cutover using the existing owner, store, ScriptLock and parent.

No financial writer, original operation, new resource/authentication or retry.
Installing this temporary configuration and changing the existing receiver and
GitHub binding/Secret require separate production approval.
"""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path

from . import receipt_normal_scope as s
from .drive_run_state import StateError
from .page_receipt_model import digest
from .receipt_reimport_production import encoded
from .receipt_execution_diagnostics import mark

require=s.require


def peers(root,*,storage_migration=None):
    value=deepcopy(root);value.pop(s.HISTORY,None)
    value['receipt_hosted_v1'].pop('review_only_plan',None)
    if storage_migration is not None:
        from .receipt_storage import MARKER,enabled
        s.storage_configuration({s.STORAGE:storage_migration})
        if MARKER in value:require(enabled(value));value.pop(MARKER)
    return value


def configuration(env):
    try:info=json.loads(env.get('GOOGLE_RECEIPT_OWNER_TOKEN_JSON','null'))
    except (TypeError,ValueError):raise StateError('receipt_hosted_unknown_no_retry') from None
    config=info.get('review_normal_cutover') if type(info) is dict else None
    if config is None:return None
    require(type(config) is dict and set(config) in (s.CONFIG,s.CONFIG|{s.STORAGE}) and config['schema']==s.SCHEMA
        and not any(k in info for k in ('review_manual_posting','review_pdf_posting','review_column_cutover',
            'review_column_restore','review_validation_reconciliation','review_draft_reconciliation',
            'review_source_binding_installation','review_shared_source_intake_reconciliation'))
        and info.get('review_shared_source_migration',False) is False)
    s.storage_configuration(config)
    return config


def selected_configuration(env):
    if (env.get('GITHUB_EVENT_NAME')!='workflow_dispatch' or env.get('MANUAL_SCOPE')!='drive_receipts'
            or env.get('MANUAL_MODE') not in {'preview','apply'}):return None
    return configuration(env)


def execution_request(env):
    from .receipt_source_operation import execution_request as check
    check(env)
    require(env.get('RECEIPT_REVIEW_ONLY_PARENT_SHA256') and env.get('RECEIPT_SCAN_PLAN'))


def record(root,config,observations,phase='started',*,script_peers_digest):
    from .receipt_review_column_cutover import pack_archive
    plan=deepcopy(root['receipt_hosted_v1']['review_only_plan'])
    requests={e['request_id']:root['receipt_hosted_v1']['requests'][e['request_id']] for e in plan['entries']}
    text=json.dumps(requests,sort_keys=True,separators=(',',':'),ensure_ascii=True,allow_nan=False)
    return dict(phase=phase,config=deepcopy(config),legacy_plan=plan,
        legacy_requests_packed=pack_archive(dict(requests_json=text)),readback=None,before_observation_digest=digest(observations),
        before_script_peers_digest=script_peers_digest)


def preflight(native,config,settings):
    from .receipt_hosted import ReceiptOwner
    from .drive_receipts import normalize_folder_id
    ReceiptOwner(native).read()
    storage=s.storage_configuration(config)
    if storage is not None:
        from .receipt_storage import MARKER
        require(not native.storage_enabled and MARKER not in native.value
            and sha256(native.payload).hexdigest()==storage['before_native_sha256'])
    require(s.HISTORY not in native.value and native.transport.binding.file_id==config['native_file_id']
        and settings.spreadsheet_id==native.spreadsheet_id
        and normalize_folder_id(settings.receipt_drive_folder_id)==config['after_binding']['folder_id']
        and digest(peers(native.value))==config['evidence']['native_peers_digest'])
    proposed=deepcopy(native.value);archive=record(proposed,config,{},'complete',script_peers_digest='0'*64)
    archive['readback']=proof(archive);proposed['receipt_hosted_v1'].pop('review_only_plan')
    proposed[s.HISTORY]={digest(config):archive}
    if storage is not None:
        from .receipt_storage import MARKER,SCHEMA
        proposed[MARKER]=dict(schema=SCHEMA)
    s.completed(proposed)
    if storage is not None:
        from .receipt_storage import encode_root
        require(len(encoded(encode_root(proposed)))<=1000000)
        proposed.pop(MARKER)
    # Started temporarily retains the old live plan too. Check the larger size.
    proposed['receipt_hosted_v1']['review_only_plan']=deepcopy(archive['legacy_plan'])
    require(len(encoded(proposed))<=1000000)


def approval_configuration(native,before_binding,normal_folder,evidence,reference,*,owner_quiescence_confirmed,storage_approval_reference=None):
    """Read-only proposal; a nonempty reference is not production permission."""
    plan=native.value['receipt_hosted_v1']['review_only_plan']
    requests={e['request_id']:native.value['receipt_hosted_v1']['requests'][e['request_id']] for e in plan['entries']}
    result=dict(schema=s.SCHEMA,approval_reference=reference,manifest_digest=digest(native.value['manifest']),
        legacy_plan_digest=plan['digest'],legacy_requests_digest=digest(requests),before_binding=deepcopy(before_binding),
        after_binding=dict(before_binding,folder_id=normal_folder),native_file_id=native.transport.binding.file_id,
        owner_quiescence_confirmed=owner_quiescence_confirmed,evidence=deepcopy(evidence))
    if storage_approval_reference is not None:
        from .receipt_storage import SCHEMA
        result[s.STORAGE]=dict(schema=SCHEMA,before_native_sha256=sha256(native.payload).hexdigest(),approval_reference=storage_approval_reference)
        s.storage_configuration(result)
    return result


def proof(archive):
    config=archive['config']
    result=dict(binding=deepcopy(config['after_binding']),legacy_requests_digest=config['legacy_requests_digest'],
        legacy_plan_digest=config['legacy_plan_digest'],observations_digest=archive['before_observation_digest'],
        script_peers_digest=archive['before_script_peers_digest'],verified=True,financial_write_count=0)
    storage=s.storage_configuration(config)
    if storage is not None:result['storage_format']=storage['schema']
    return result


def status_matches(status,config,*,after,on,stopped,script_peers_digest):
    binding=config['after_binding' if after else 'before_binding']
    expected=dict(binding={k:v for k,v in binding.items() if k!='deployment_id'},backend_enabled=on,
        registration_enabled=on,stopped=stopped,script_peers_digest=script_peers_digest,financial_write_count=0)
    from .receipt_storage import SCHEMA
    if 'native_storage_reader' in status:expected['native_storage_reader']=SCHEMA
    if s.storage_configuration(config) is not None and status.get('native_storage_reader')!=SCHEMA:return False
    return status==expected


def cutover(native,config,settings,*,observe,evidence,status,guard,port,apply,before_rpc=None):
    """One pause/apply/resume, with a native fence before every side effect."""
    require(type(apply) is bool);preflight(native,config,settings);guard()
    storage=s.storage_configuration(config)
    def check_reader(*,on,stopped):
        if storage is None:return
        if not on:
            # Backend status remains forbidden while OFF. The existing locked
            # maintenance status reports capability; apply reads the new Root
            # independently before any receiver folder change.
            require(status_matches(status(),config,after=False,on=False,stopped=True,script_peers_digest=script_peers_digest));return
        current=port.status()
        require(current.get('native_storage_reader')==storage['schema'] and current.get('financial_write_count')==0
            and current.get('processing_count')==0 and current.get('enabled') is on and current.get('stopped') is stopped
            and current.get('binding')=={k:v for k,v in config['before_binding'].items() if k!='deployment_id'})
    check_reader(on=True,stopped=False)
    initial_status=status();script_peers_digest=initial_status.get('script_peers_digest')
    import re
    require(type(script_peers_digest) is str and re.fullmatch('[a-f0-9]{64}',script_peers_digest))
    matches=lambda **kwargs:status_matches(status(),config,script_peers_digest=script_peers_digest,**kwargs)
    require(evidence()==config['evidence'] and status_matches(initial_status,config,after=False,on=True,stopped=False,script_peers_digest=script_peers_digest))
    before=observe();guard();require(observe()==before and evidence()==config['evidence'])
    if not apply:return dict(found=len(native.value['receipt_hosted_v1']['review_only_plan']['entries']),written=0,needs_review=0,unchanged=0,failure=0)
    key=digest(config);whole=deepcopy(native.value);archive=record(whole,config,before,script_peers_digest=script_peers_digest)
    whole[s.HISTORY]={key:archive};require(len(encoded(whole))<=1000000)
    guard();mark('state_install');native.save(whole);s.checked(native.value,'started')
    def invoke(action):
        if before_rpc is not None:before_rpc(before)
        guard();mark('owner')
        require(port.normal_scope(action,key,native.transport.binding.file_id,sha256(native.payload).hexdigest())==
            dict(record_digest=key,action=action,financial_write_count=0))
        guard();mark('readback')
    invoke('pause');require(matches(after=False,on=False,stopped=True))
    require(observe()==before and evidence()==config['evidence'])
    if storage is not None:
        from .receipt_reimport_production import ReimportStore
        from .receipt_storage import MARKER
        check_reader(on=False,stopped=True);guard()
        before_migration=deepcopy(native.value);native.migrate_storage()
        fresh=ReimportStore(native.transport,native.expected_digest,native.spreadsheet_id)
        decoded=deepcopy(fresh.value);decoded.pop(MARKER)
        require(fresh.storage_enabled and encoded(decoded)==encoded(before_migration))
        guard();check_reader(on=False,stopped=True)
        require(matches(after=False,on=False,stopped=True) and observe()==before and evidence()==config['evidence'])
    whole=deepcopy(native.value);whole['receipt_hosted_v1'].pop('review_only_plan');whole[s.HISTORY][key]['phase']='switched'
    guard();native.save(whole);s.checked(native.value,'switched')
    invoke('apply');require(matches(after=True,on=False,stopped=True))
    require(observe()==before and evidence()==config['evidence'])
    whole=deepcopy(native.value);whole[s.HISTORY][key].update(phase='verified',readback=proof(archive))
    guard();native.save(whole);s.checked(native.value,'verified')
    invoke('resume');require(matches(after=True,on=True,stopped=False))
    require(observe()==before and evidence()==config['evidence']);guard()
    whole=deepcopy(native.value);whole[s.HISTORY][key]['phase']='complete';native.save(whole);s.completed(native.value);guard()
    return dict(found=len(archive['legacy_plan']['entries']),written=0,needs_review=0,unchanged=0,failure=0)


def ui_evidence(observer):
    """Independent native grid GET, stable IDs and all 40 logical slots."""
    from .receipt_review_column_cutover import read_grid
    from . import receipt_review_layout as layout
    catalog=observer.catalog();metadata,chunks=read_grid(observer)
    require(observer.catalog()==catalog)
    tables=catalog['valueRanges'];case_rows=tables[0].get('values',[]);request_rows=tables[1].get('values',[])
    entries=[json.loads(row[4]) for row in case_rows[1:]];latest={e['case_id']:e for e in entries}
    props=chunks[0]['sheets'][0]['properties'];grid=props['gridProperties'];height=len(layout.fields())
    require(props['title']=='確認' and grid['rowCount']>=height and grid.get('frozenRowCount')==4 and grid.get('frozenColumnCount')==1
        and not any(t.get('metadataKey')=='receipt_review_case_column_v1' for chunk in chunks for t in chunk['sheets'][0].get('developerMetadata',[])))
    cells=[[{} for _ in range(grid['columnCount'])] for _ in range(grid['rowCount'])]
    columns={}
    for chunk in chunks:
        for block in chunk['sheets'][0].get('data',[]):
            for i,row in enumerate(block.get('rowData',[]),block.get('startRow',0)):
                for j,cell in enumerate(row.get('values',[]),block.get('startColumn',0)):cells[i][j]=cell
            for j,item in enumerate(block.get('columnMetadata',[]),block.get('startColumn',0)):
                require(j not in columns or columns[j]==item);columns[j]=item
    tags=[tag for item in columns.values() for tag in item.get('developerMetadata',[])]
    def scalar(cell):
        # Same current column-reader contract: an empty calculated result has
        # no effectiveValue. Never reinterpret its formula as a literal input.
        value=cell.get('effectiveValue',{})
        require(type(value) is dict and (not value or len(value)==1 and next(iter(value)) in {'stringValue','numberValue','boolValue'}))
        return next(iter(value.values())) if value else ''
    values=[[scalar(cell) for cell in row] for row in cells]
    require(all(values[i][0]==label for i,(label,_) in enumerate(layout.fields()))
        and all(v=='' for row in values[height:] for v in row))
    end=len(values[0])
    while end>1 and values[0][end-1]=='':end-=1
    rows=[];seen=set();matched_tags=[]
    for col in range(1,end):
        column=[row[col] for row in values[:height]]
        if all(v=='' for v in column):rows.append(['']*layout.WIDTH);continue
        cid=column[0];require(cid in latest and cid not in seen);seen.add(cid)
        matches=[tag for tag in tags if tag.get('metadataKey')=='receipt_review_case_column_v1' and tag.get('metadataValue')==cid]
        require(len(matches)==1 and type(matches[0].get('metadataId')) is int and matches[0]['metadataId']>0
            and matches[0].get('visibility')=='DOCUMENT' and matches[0].get('location')==dict(
            locationType='COLUMN',dimensionRange=dict(sheetId=props['sheetId'],dimension='COLUMNS',startIndex=col,endIndex=col+1)))
        matched_tags.extend(matches);rows.append(layout.from_column(column,latest[cid]))
    require(seen==set(latest) and len([tag for tag in tags if tag.get('metadataKey')=='receipt_review_case_column_v1'])==len(matched_tags)
        and len({t['metadataId'] for t in matched_tags})==len(matched_tags))
    return dict(catalog_digest=digest(case_rows),requests_digest=digest(request_rows),
        ui_inputs_digest=digest([[v for i,v in enumerate(row) if i not in {4,5,6}] for row in rows])),dict(metadata=metadata,chunks=chunks,catalog=catalog),entries


def prepare_scan(env):
    config=selected_configuration(env)
    if config is None:return None
    execution_request(env)
    from .receipt_confirmation_production import open_context
    settings,native,_,_=open_context(env,False);preflight(native,config,settings)
    path=Path(env['RECEIPT_SCAN_PLAN']);path.write_text(json.dumps(dict(sources=[],multipage_sources=[],hosted_receipts=True,
        review_only=True,normal_operation=s.SCHEMA)),encoding='utf-8');path.chmod(0o600)
    return dict(found=0,written=0,medical_pending=0,medical_detected=0,blocked=0,review_rows=0)


def run_from_environment(settings,env,*,apply):
    from .receipt_hosted import production_authority
    from .receipt_hosted_writer import ReviewOnlyReceiptAuthority
    from .receipt_confirmation_production import open_context
    from .receipt_hosted_review import open_registration_observer,_open_port
    from .receipt_purpose_owner import review_only_configuration
    from .receipt_review_column_cutover import original_metadata
    from .receipt_parent_recovery import financial_observation
    from .google_clients import read_only_sheets_service
    from .sheets import SheetsReadPacer
    config=selected_configuration(env);require(config is not None);execution_request(env)
    require(type(apply) is bool and apply==(env['MANUAL_MODE']=='apply'))
    authority=production_authority(settings,env);require(type(authority) is ReviewOnlyReceiptAuthority);authority.check()
    _,native,_,_=open_context(env,apply);preflight(native,config,settings)
    require(review_only_configuration(env)==native.value['receipt_hosted_v1']['review_only_plan'])
    before=config['before_binding'];folder=before['folder_id'];manifest=native.value['manifest']
    observer=open_registration_observer(env,manifest,settings.spreadsheet_id,folder,read_pacer=SheetsReadPacer())
    port,binding=_open_port(env,manifest,settings.spreadsheet_id,folder);require(binding==before)
    require(observer.book_metadata()['spreadsheetId']==before['spreadsheet_id'])
    sheets=read_only_sheets_service()
    _,_,entries=ui_evidence(observer)
    sources={e['source']['source_id']:e['source'] for e in entries if e.get('source')}
    fixed={e['source']['source_id']:e['source'] for e in native.value['receipt_hosted_v1']['review_only_plan']['entries']}
    require(all(sources.get(sid)==source for sid,source in fixed.items()))
    def observe():
        _,ui,_=ui_evidence(observer)
        return dict(ui_digest=digest(ui),**financial_observation(settings,sheets),
            originals_digest=digest(original_metadata(port,sources,fixed,folder,manifest['owner_email'])))
    def evidence():
        ui,_,_=ui_evidence(observer)
        return dict(ui,native_peers_digest=digest(peers(native.value,storage_migration=config.get(s.STORAGE))))
    def before_rpc(before_observation):
        # Reuse existing bounded read spacing. Python and Script spend the
        # same owner's Sheets quota; clear the preceding read window before
        # each one-shot Script mutation, never retry that mutation on 429.
        cooldown=SheetsReadPacer(interval=61);cooldown();cooldown()
        require(digest(original_metadata(port,sources,fixed,folder,manifest['owner_email']))==before_observation['originals_digest'])
    return cutover(native,config,settings,observe=observe,evidence=evidence,status=port.normal_scope_status,
        guard=authority.check,port=port,apply=apply,before_rpc=before_rpc)
