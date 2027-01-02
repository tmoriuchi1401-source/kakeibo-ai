"""Evidence-bound plan for the same untouched, technically held PDF draft.

This module has no save, RPC, writer, AI or approval capability. A plan is not
permission to update an active Sheet. The existing quiescent metadata owner and
ScriptLock must preserve the predecessor before applying any reviewed plan.
"""
from copy import deepcopy
from hashlib import sha256
import json
import re
from .drive_run_state import StateError
from .page_receipt_model import digest
from . import receipt_review_layout as layout,receipt_review_purposes as purposes

SCHEMA='receipt-pdf-held-draft-refresh-v1'
PREPARED_SCHEMA='receipt-pdf-unsigned-prepared-refresh-v1'
BATCH_SCHEMA='receipt-pdf-held-draft-refresh-batch-v1'
PREPARED_HOLD='native_pdf_existing_confirmation_hold'
TECHNICAL={'native_pdf_unit_item_capacity','native_pending_unknown_no_retry',PREPARED_HOLD}
SELECTION='review_column_refresh'


def require(value):
    if not value:raise StateError('receipt_pdf_draft_refresh_changed')


def preserved_row(old,new,before):
    """Retain same-case common edits; item/fixed-field edits stop refresh."""
    from .receipt_normal_candidate import default_row
    require(type(before)is list and len(before)==layout.WIDTH)
    baseline=default_row(old,layout.WIDTH);result=default_row(new,layout.WIDTH)
    editable={7}|{purposes.COLUMNS[name]for name in purposes.KINDS['pdf_accounting'][3]}
    require(all(value==baseline[i]for i,value in enumerate(before)if i not in editable|{4,5,6}))
    for i in editable:
        require(purposes.literal(before[i]))
        if before[i]!=baseline[i]:result[i]=deepcopy(before[i])
    return result


def signature(value):
    from .receipt_review_capacity_restore import snapshot_digest
    return snapshot_digest(value)


def case_row(entry):
    purposes.check_case(entry);source=entry['source']
    return [entry['case_id'],source['source_id'],source['version'],source['sha256'],
        json.dumps(entry,sort_keys=True,separators=(',',':'),ensure_ascii=True,allow_nan=False),digest(entry),entry['request_id']]


def observation(before,entry):
    """GET-only full REST input observation; not update or posting authority."""
    from .receipt_review_column_migration import scalar,METADATA_KEY
    from .receipt_normal_candidate import default_row
    purposes.check_case(entry);fields=layout.fields();cells=before['cells']
    require(len(cells)>=len(fields)and all(scalar(cells[r][0])==label for r,(label,_)in enumerate(fields)))
    columns=[c for c,cell in enumerate(cells[0])if scalar(cell)==entry['case_id']]
    require(len(columns)==1 and columns[0]>0);col=columns[0]
    tags=[d for meta in before['column_metadata']for d in meta.get('developerMetadata',[])
        if d.get('metadataKey')==METADATA_KEY and d.get('metadataValue')==entry['case_id']]
    require(len(tags)==1 and tags[0].get('visibility')=='DOCUMENT'and tags[0].get('location')==dict(locationType='COLUMN',
        dimensionRange=dict(sheetId=before['properties']['sheetId'],dimension='COLUMNS',startIndex=col,endIndex=col+1)))
    values=[];formula_inputs=0
    for r,(_,key)in enumerate(fields):
        cell=cells[r][col];formula='formulaValue'in cell.get('userEnteredValue',{})
        if formula and key not in {4,5,6,'item_count'}:formula_inputs+=1
        values.append(''if formula and key in {4,5,6}and not cell.get('effectiveValue')else scalar(cell))
    row=layout.from_column(values,entry);inputs=lambda row:[v for i,v in enumerate(row)if i not in {4,5,6}]
    return dict(entry=deepcopy(entry),row=row,entry_digest=digest(entry),input_digest=digest(inputs(row)),
        untouched=not formula_inputs and inputs(row)==inputs(default_row(entry,layout.WIDTH)),
        formula_inputs=formula_inputs,financial_write_count=0)


def validate(plan):
    from .receipt_purpose_owner import check_request
    from .receipt_normal_candidate import default_row
    try:
        require(type(plan)is dict and set(plan)=={'schema','before_entry','before_request','before_row','before_input_digest',
            'entry','request','row','registry_digest','registry_file_id','registry_payload_sha256','unit_digest','unit_snapshot_digest','capacity',
            'posting_authority','financial_write_count','digest'}and plan['schema']in {SCHEMA,PREPARED_SCHEMA}
            and plan['digest']==signature({k:v for k,v in plan.items()if k!='digest'})
            and plan['posting_authority']is False and type(plan['financial_write_count'])is int and plan['financial_write_count']==0
            and type(plan['capacity'])is int and plan['capacity']==layout.MAX_ITEMS)
        old,new=plan['before_entry'],plan['entry'];purposes.check_case(old);purposes.check_case(new)
        prepared=plan['schema']==PREPARED_SCHEMA
        require(prepared is (old['hold_reason']==PREPARED_HOLD))
        require(old['kind']==new['kind']=='pdf_accounting'and old['hold_reason']in TECHNICAL and not new['hold_reason']
            and all(old[k]==new[k]for k in ('schema','case_id','kind','purpose','source','original_url','display','request_id'))
            and new['source']is not None and new['source']['classification']in {'normal','unknown'}
            and new['native_ref']['namespace']==old['native_ref']['namespace']=='pdf_registry'
            and new['native_ref']['key']==old['native_ref']['key'])
        a,b=json.loads(old['native_snapshot_json']),json.loads(new['native_snapshot_json'])
        require(all(a[k]==b[k]for k in ('page_key','page','unit_id','unit_digest'))and b['unit_digest']==plan['unit_digest']
            and b['items_capacity']==layout.MAX_ITEMS and not b['items_hold']and b['items_view']is not None
            and 1<=len(b['items_view']['item_ids'])<=layout.MAX_ITEMS
            and len(set(b['items_view']['item_ids']))==len(b['items_view']['item_ids']))
        if old['hold_reason']=='native_pdf_unit_item_capacity':
            require(a.get('items_capacity',40)==40 and a['items_hold']==old['hold_reason']and a['items_view']is None
                and len(b['items_view']['item_ids'])>40)
        elif prepared:
            require(a['items_hold']==PREPARED_HOLD and a['items_view']is None
                and b['items_view']['schema']=='native-pdf-unit-items-view-v3'
                and b['source_predecessor']=={k:a[k]for k in ('page_key','page','unit_id','unit_digest','items_view','items_hold')}
                and all(re.fullmatch('[a-f0-9]{64}',b['items_view'].get(k,''))for k in ('prepared_snapshot_digest','prepared_plan_digest')))
        else:require(a['items_hold']==''and a['items_view']['item_ids']==b['items_view']['item_ids'])
        for entry,request in ((old,plan['before_request']),(new,plan['request'])):
            check_request(request,entry['request_id'])
            require(set(request)=={'schema','state','phase','kind','purpose','case_id','native_ref','entry_digest','snapshot_digest'}
                and request['state']=='draft'and request['phase']=='intake'and request['case_id']==entry['case_id']
                and request['native_ref']==entry['native_ref']and request['entry_digest']==digest(entry)
                and request['snapshot_digest']==entry['baseline_digest'])
        inputs=lambda row:[v for i,v in enumerate(row)if i not in {4,5,6}]
        require(type(plan['before_row'])is list and len(plan['before_row'])==layout.WIDTH
            and (prepared or inputs(plan['before_row'])==inputs(default_row(old,layout.WIDTH)))
            and plan['before_input_digest']==digest(inputs(plan['before_row']))
            and (prepared or plan['row']==default_row(new,layout.WIDTH))
            and type(plan['registry_file_id'])is str and re.fullmatch('[A-Za-z0-9_-]{10,150}',plan['registry_file_id'])
            and all(type(plan[k])is str and re.fullmatch('[a-f0-9]{64}',plan[k])for k in ('registry_digest','registry_payload_sha256','unit_digest','unit_snapshot_digest')))
        if prepared:require(plan['row']==preserved_row(old,new,plan['before_row']))
    except (KeyError,ValueError,TypeError,AttributeError):raise StateError('receipt_pdf_draft_refresh_changed')from None
    return plan


def bundle(plans,config,selected,*,catalog_rows,request_rows,source_digest):
    """Compact old/new evidence in the EXISTING private Root, not a new file."""
    from .receipt_review_column_cutover import pack_archive
    require(type(plans)is list and 1<=len(plans)<=32 and type(catalog_rows)is list and bool(catalog_rows)
        and type(request_rows)is list and bool(request_rows)
        and type(source_digest)is str and re.fullmatch('[a-f0-9]{64}',source_digest)
        and selection(dict(GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps({SELECTION:selected})),config)==selected)
    for plan in plans:validate(plan)
    target = selected.get('target_request_id')
    if target is not None:
        require([plan['entry']['request_id'] for plan in plans] == [target])
    for field in ('case_id','request_id'):
        require(len({p['entry'][field]for p in plans})==len(plans))
    require(len({(p['registry_file_id'],p['registry_payload_sha256'])for p in plans})==1)
    after=deepcopy(catalog_rows)
    for plan in plans:
        old=plan['before_entry'];matches=[i for i,row in enumerate(after[1:],1)if row[0]==old['case_id']or row[6]==old['request_id']]
        require(len(matches)==1 and after[matches[0]]==case_row(old)
            and not any(row[0]==old['request_id']or row[1]==old['case_id']for row in request_rows[1:]))
        after[matches[0]]=case_row(plan['entry'])
    # The deployed Script binds the exact packed plans, including the UUID.
    # Its wire schema stays compatible with existing journals and Script v34.
    wire_selection = {key: value for key, value in selected.items() if key != 'target_request_id'}
    value=dict(schema=BATCH_SCHEMA,config=deepcopy(config),selection=wire_selection,plans_packed=[pack_archive(p)for p in plans],
        before_catalog_digest=signature(catalog_rows),catalog_digest=signature(after),requests_digest=signature(request_rows),
        before_source_digest=source_digest,new_uuids=0,posting_authority=False,financial_write_count=0)
    value['digest']=signature(value)
    return value


def selection(env,config):
    from .receipt_review_capacity_cutover import validate_configuration
    info=json.loads(env.get('GOOGLE_RECEIPT_OWNER_TOKEN_JSON','null'))
    value=info.get(SELECTION)if type(info)is dict else None
    if value is None:return None
    validate_configuration(config)
    fields = {'record_digest','approval_reference','owner_quiescence_confirmed','receiver_lifecycle'}
    require(type(value)is dict and set(value) in (fields, fields | {'target_request_id'})
        and value['record_digest']==digest(config)and value['owner_quiescence_confirmed']is True
        and value['receiver_lifecycle']in {'already_off','pause_and_resume'}
        and type(value['approval_reference'])is str and 1<=len(value['approval_reference'])<=1000
        and not any(name in info for name in ('review_column_restore','review_column_reconciliation','review_draft_reconciliation')))
    if 'target_request_id' in value:
        from .receipt_review_cases import request_id
        try:
            request_id(value['target_request_id'])
        except ValueError:
            raise StateError('receipt_pdf_draft_refresh_changed') from None
    return deepcopy(value)


def preflight(native,config,selected):
    from .receipt_review_capacity_cutover import validate_configuration,HISTORY,SCHEMA as CUTOVER
    from .receipt_hosted import ReceiptOwner
    validate_configuration(config);ReceiptOwner(native).read()
    require(selected is not None and selection(dict(GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps({SELECTION:selected})),config)==selected)
    previous=native.value.get(HISTORY,{}).get(digest(config))
    require(native.transport.binding.file_id==config['native_file_id']and native.spreadsheet_id!=config['spreadsheet_id']
        and native.value['manifest']['owner_email']==config['backup']['owner_email']
        and native.value['receipt_hosted_v1']['financial_write_enabled']is False
        and type(previous)is dict and previous.get('schema')==CUTOVER and previous.get('phase')=='complete'
        and previous.get('config')==config and previous.get('readback',{}).get('verified')is True
        and 'restoration'not in previous
        and type(previous['readback'].get('postimage_digest'))is str
        and len(previous['readback']['postimage_digest'])==64)


def prepare(service,entry,request,observation,*,capacity):
    """Fresh native source evidence may repair a display hold, never item errors.

    Keep the predecessor entry/request/row in the plan so its eventual durable
    owner can retain that full history before any effect. Capacity refreshes
    require untouched defaults. Unsigned preparation refreshes retain common
    edits, while item/fixed edits and input formulas still block refresh.
    """
    from .receipt_pdf_review import PDFReviews
    from .receipt_purpose_owner import check_request,observe_pdf,make_pdf_case
    from .receipt_normal_candidate import default_row
    purposes.check_case(entry);check_request(request,entry['request_id'])
    prepared=entry['hold_reason']==PREPARED_HOLD
    require(type(service)is PDFReviews and type(capacity)is int and capacity==layout.MAX_ITEMS
        and service.item_capacity==capacity and entry['kind']=='pdf_accounting'
        and entry['hold_reason']in TECHNICAL and entry['source']is not None
        and request['state']=='draft'and request['phase']=='intake'
        and set(request)=={'schema','state','phase','kind','purpose','case_id','native_ref','entry_digest','snapshot_digest'}
        and request['case_id']==entry['case_id']and request['native_ref']==entry['native_ref']
        and request['entry_digest']==digest(entry)and request['snapshot_digest']==entry['baseline_digest'])
    require(type(observation)is dict and set(observation)=={'entry','row','entry_digest','input_digest','untouched','formula_inputs','financial_write_count'}
        and observation['entry']==entry and observation['entry_digest']==digest(entry)
        and type(observation['untouched'])is bool and (prepared or observation['untouched']is True)
        and type(observation['formula_inputs'])is int and observation['formula_inputs']==0
        and type(observation['financial_write_count'])is int and observation['financial_write_count']==0
        and type(observation['row'])is list and len(observation['row'])==layout.WIDTH)
    inputs=lambda row:[value for i,value in enumerate(row)if i not in {4,5,6}]
    expected=default_row(entry,layout.WIDTH)
    require((prepared or inputs(observation['row'])==inputs(expected))
        and observation['input_digest']==digest(inputs(observation['row'])))
    if prepared:preserved_row(entry,entry,observation['row'])
    uid=entry['native_ref']['key'];before=service.store.load()
    registry_file_id=getattr(service.store.io,'config',{}).get('file_id')
    require(type(registry_file_id)is str and re.fullmatch('[A-Za-z0-9_-]{10,150}',registry_file_id))
    registry_payload_sha256=sha256(service.store.payload).hexdigest()
    from .receipt_inbox_confirmation import complete_pdf_privacy
    records=[r for r in before['pages'].values()if r['page']['source']['source_file_id']==entry['source']['source_id']]
    require(complete_pdf_privacy(entry['source'],records))
    units=[r['units'][uid]for r in before['pages'].values()if uid in r['units']]
    require(len(units)==1 and (prepared or not units[0]['candidate'].get('ui_projected'))
        and not units[0]['candidate'].get('confirmation_journal'))
    old=json.loads(entry['native_snapshot_json']);old_capacity=old.get('items_capacity',layout.PRIOR_ITEMS)
    require(old_capacity in {layout.PRIOR_ITEMS,layout.MAX_ITEMS}
        and old==observe_pdf(service.store,'pdf_accounting',uid,item_capacity=old_capacity))
    require(old['page']['automatic_classification']=='normal'and old['page']['observation_complete']is True
        and old['page']['clearly_sensitive']is False and old['page'].get('human_page_kind')not in {'medical','payroll','unknown'})
    fresh=make_pdf_case(service,'pdf_accounting',uid)
    fresh['request_id']=entry['request_id'];purposes.check_case(fresh)
    require(not fresh['hold_reason']and fresh['source']==entry['source']
        and fresh['case_id']==entry['case_id']and fresh['purpose']==entry['purpose']
        and fresh['original_url']==entry['original_url'])
    new=json.loads(fresh['native_snapshot_json'])
    require(new['items_capacity']==capacity and all(new[k]==old[k]for k in ('page_key','page','unit_id','unit_digest'))
        and new['items_hold']==''and new['items_view']is not None)
    if entry['hold_reason']=='native_pdf_unit_item_capacity':
        require(old_capacity==layout.PRIOR_ITEMS and old['items_hold']=='native_pdf_unit_item_capacity'
            and old['items_view']is None and layout.PRIOR_ITEMS<len(new['items_view']['item_ids'])<=capacity)
    elif prepared:
        require(old['items_hold']==PREPARED_HOLD and old['items_view']is None
            and new['items_view']['schema']=='native-pdf-unit-items-view-v3')
    else:
        require(old['items_hold']=='')
    require(service.store.load()==before)
    successor=deepcopy(request);successor.update(native_ref=deepcopy(fresh['native_ref']),entry_digest=digest(fresh),snapshot_digest=fresh['baseline_digest'])
    check_request(successor,entry['request_id'])
    result=dict(schema=PREPARED_SCHEMA if prepared else SCHEMA,before_entry=deepcopy(entry),before_request=deepcopy(request),before_row=deepcopy(observation['row']),
        before_input_digest=observation['input_digest'],entry=fresh,request=successor,
        row=preserved_row(entry,fresh,observation['row'])if prepared else default_row(fresh,layout.WIDTH),
        registry_digest=digest(before),registry_file_id=registry_file_id,registry_payload_sha256=registry_payload_sha256,
        unit_digest=old['unit_digest'],unit_snapshot_digest=signature(units[0]),capacity=capacity,
        posting_authority=False,financial_write_count=0)
    result['digest']=signature(result);validate(result)
    require(len(json.dumps(result,ensure_ascii=True,separators=(',',':'),allow_nan=False))<=256*1024)
    return result
