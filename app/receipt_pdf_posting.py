"""One explicitly approved PDF Unit through existing native writer/store.

An existing zero-write registration remains immutable. A separately approved
financial intent uses the same UUID, parent authority and native registry CAS.
No old claim, OIDC/MAC fabrication, AI, new store, source action or retry.
Production wiring/configuration and financial execution require owner approval.
"""
from copy import deepcopy
from dataclasses import asdict
from hashlib import sha256
import base64,json,re,sys,time,zlib

from .drive_run_state import StateError
from .page_receipt_model import digest
from .receipt_reimport_production import encoded
from . import receipt_review_purposes as p
from .receipt_review_layout import MAX_ITEMS
from .receipt_execution_diagnostics import mark
from .receipt_storage import MAX_TEXT_UNITS, StorageCapacityError, text_units

SCHEMA='receipt-pdf-posting-plan-v1'
INTENT='receipt-pdf-posting-intent-v1'
BUNDLE='receipt-pdf-native-plan-v1'
LINK_BUNDLE='receipt-pdf-registered-purchase-link-v1'
PREVIEW_TRACE='KAKEIBO_RECEIPT_PDF_PREVIEW '
CAPACITY_TRACE='KAKEIBO_RECEIPT_PDF_ROOT_CAPACITY '
LEGACY_MAX_BYTES=1_000_000
TIMESTAMP_SAMPLE='2000-01-01T00:00:00.000Z'


def require(value):
    if not value:raise StateError('receipt_pdf_posting_changed')


def _hash(value):return type(value) is str and re.fullmatch('[a-f0-9]{64}',value) is not None


def effect(plan):
    fields={'operations','digest','total','receipt_count','item_count','import_count'}
    linked=type(plan) is dict and 'purchase_link' in plan
    require(type(plan) is dict and set(plan)==fields|({'purchase_link'} if linked else set()))
    operations=plan['operations'];require(type(operations) is list and len(operations)==3)
    require([r['table'] for r in operations]==['レシート','支出明細','取込データ']
        and all(set(r)=={'table','rows'} and type(r['rows']) is list for r in operations)
        and all(type(plan[k]) is int for k in ('receipt_count','item_count','import_count'))
        and len(operations[0]['rows'])==len(operations[2]['rows'])==plan['receipt_count']==plan['import_count']==1
        and (len(operations[1]['rows'])==plan['item_count']==0 if linked else 1<=len(operations[1]['rows'])==plan['item_count']<=MAX_ITEMS)
        and type(plan['total']) is int and 1<=plan['total']<=99999999
        and (linked or sum(r[4] for r in operations[1]['rows'])==plan['total'])
        and plan['digest']==digest(operations))
    if linked:
        from .receipt_purchase_link import MODE
        from .receipt_reimport import _money
        link=plan['purchase_link']
        require(type(link) is dict and link.get('mode')==MODE and link.get('digest')==digest({k:v for k,v in link.items() if k!='digest'})
            and [t for t,row in link['rows']]==['レシート','取込データ']
            and link['rows']==[[op['table'],row] for op in operations for row in op['rows']]
            and link['parsed']['total']==plan['total']
            and _money(link['payment']['expense_row'][4])==plan['total']
            and link['steps']==[dict(title=t,row=row,mode='append') for t,row in link['rows']])
    return dict(rows_digest=plan['digest'],receipt_count=1,expense_rows=plan['item_count'],import_count=1,total=plan['total'])


def validate_plan(plan):
    from .receipt_purpose_owner import check_request
    require(type(plan) is dict and set(plan)=={'schema','native_file_id','spreadsheet_id','entry','request','row','effect',
        'registry_binding_digest','source_binding_digest','review_binding_digest','approval_reference','not_before','expires_at'} and plan['schema']==SCHEMA)
    require(all(type(plan[k]) is str and re.fullmatch('[A-Za-z0-9_-]{10,150}',plan[k]) for k in ('native_file_id','spreadsheet_id'))
        and _hash(plan['registry_binding_digest']) and _hash(plan['source_binding_digest']) and _hash(plan['review_binding_digest'])
        and type(plan['approval_reference']) is str and 1<=len(plan['approval_reference'])<=1000
        and type(plan['not_before']) is type(plan['expires_at']) is int and 0<plan['not_before']<plan['expires_at']<=plan['not_before']+86400
        and len(encoded(plan))<=180000)
    entry=p.check_case(plan['entry']);request=plan['request'];row=plan['row']
    require(entry['kind']=='pdf_accounting' and not entry['hold_reason'] and entry['purpose']=='ACCOUNTING_POST' and 'posting' not in request)
    check_request(request,entry['request_id'])
    require(type(row) is list and len(row)==10 and all(type(v) is str for v in row)
        and request['state']=='complete' and request['phase']=='registration' and request['result']['issues']==[]
        and request['result']['state']=='検証済み・未記帳' and request['entry_digest']==digest(entry)
        and request['native_ref']==entry['native_ref'] and request['case_id']==entry['case_id']
        and row[:5]==[entry['request_id'],entry['case_id'],entry['source']['source_id'],entry['source']['version'],entry['source']['sha256']]
        and row[7]=='検証済み・未記帳' and json.loads(row[8])==request['result'])
    snapshot=json.loads(row[5]);p.validate_snapshot(snapshot,entry)
    require(digest(snapshot)==row[6]==request['snapshot_digest'] and snapshot['inputs']['action']=='原本と全商品を確認')
    # Financial rows come from the existing materializer, including validated
    # printed tax. Original item IDs stay fixed separately; post() compares the
    # complete fresh native effect before creating any intent or native claim.
    expected=plan['effect']
    require(type(expected) is dict and set(expected)=={'rows_digest','receipt_count','expense_rows','import_count','total'}
        and _hash(expected['rows_digest']) and type(expected['receipt_count']) is type(expected['import_count']) is int
        and expected['receipt_count']==expected['import_count']==1 and type(expected['expense_rows']) is int
        and 1<=expected['expense_rows']<=MAX_ITEMS
        and type(expected['total']) is int and 1<=expected['total']<=99999999)
    require(type(snapshot['inputs']['amount']) is int and snapshot['inputs']['amount']==expected['total'])
    return plan


def configuration(env):
    try:info=json.loads(env.get('GOOGLE_RECEIPT_OWNER_TOKEN_JSON','null'))
    except (TypeError,ValueError):raise StateError('receipt_pdf_posting_changed') from None
    value=info.get('review_pdf_posting') if type(info) is dict else None
    if value is None:return None
    require(not any(info.get(k) is not None for k in ('review_manual_posting','review_draft_reconciliation','review_validation_reconciliation',
        'review_column_cutover','review_column_restore','review_source_binding_installation','review_shared_source_operation',
        'review_shared_source_intake_reconciliation'))
        and info.get('review_shared_source_migration',False) is False)
    try:
        require(type(value) is dict and set(value)=={'schema','record_b64z','record_digest'} and value['schema']==SCHEMA+'-config'
            and type(value['record_b64z']) is str and len(value['record_b64z'])<=44000)
        compressed=base64.b64decode(value['record_b64z'],validate=True);require(len(compressed)<=32768)
        decoder=zlib.decompressobj();raw=decoder.decompress(compressed,180001)
        require(len(raw)<=180000 and decoder.eof and not decoder.unconsumed_tail and not decoder.unused_data)
        record=json.loads(raw);require(digest(record)==value['record_digest']);return validate_plan(record)
    except (TypeError,ValueError,zlib.error):raise StateError('receipt_pdf_posting_changed') from None


def pack_plan(plan):
    validate_plan(plan)
    return dict(schema=SCHEMA+'-config',record_digest=digest(plan),record_b64z=base64.b64encode(zlib.compress(encoded(plan),9)).decode('ascii'))


def check_bundle(plan):
    from .pdf_intake_authority import page_key
    require(type(plan) is dict and set(plan)=={'schema','entry','snapshot','page_key','unit_id','unit_digest','page','native_plan',
        'native_snapshot','confirmation','categories','before_registry_digest','before_ledger_digest','registry_binding_digest','source_binding_digest',
        'before_financial_digest','before_financial_metadata_digest','review_binding','digest'}
        and type(plan['native_plan']) is dict and plan['schema'] in {BUNDLE,LINK_BUNDLE} and (plan['schema']==LINK_BUNDLE)==('purchase_link' in plan['native_plan']) and plan['digest']==digest({k:v for k,v in plan.items() if k!='digest'}))
    entry=p.check_case(plan['entry']);p.validate_snapshot(plan['snapshot'],entry)
    receiver=plan['review_binding']
    require(type(receiver) is dict and set(receiver)=={'script_id','deployment_id','owner_email','spreadsheet_id','folder_id'}
        and all(type(receiver[k]) is str and re.fullmatch('[A-Za-z0-9_-]{10,150}',receiver[k]) for k in receiver if k!='owner_email')
        and type(receiver['owner_email']) is str and re.fullmatch(r'[^@\s]+@[^@\s]+',receiver['owner_email']))
    require(entry['kind']=='pdf_accounting' and not entry['hold_reason'] and plan['unit_id']==entry['native_ref']['key']
        and plan['page_key']==page_key(plan['page']) and plan['page']['source']['source_file_id']==entry['source']['source_id']
        and plan['page']['source']['source_content_hash']==entry['source']['sha256']
        and plan['page']['automatic_classification'] not in {'medical','payroll'}
        and plan['page']['human_page_kind'] not in {'medical','payroll'} and plan['page']['clearly_sensitive'] is False
        and (plan['page']['automatic_classification']=='normal' or plan['page']['human_page_kind']=='general_receipt')
        and not (plan['page']['automatic_classification']=='normal' and plan['page']['human_page_kind']=='unknown')
        and plan['page']['observation_complete'] is True and all(_hash(plan[k]) for k in ('unit_digest','before_registry_digest','before_ledger_digest',
            'registry_binding_digest','source_binding_digest','before_financial_digest','before_financial_metadata_digest')))
    observed=json.loads(entry['native_snapshot_json']);proof=plan['confirmation'];native_snapshot=plan['native_snapshot']
    require(plan['page']==observed['page'] and plan['page_key']==observed['page_key']
        and plan['unit_digest']==observed['unit_digest'] and type(proof) is dict
        and set(proof)=={'request_id','candidate_digest','snapshot_digest','input_digest','identity_digest','actor_id','verified_at','authority_digest'}
        and proof['request_id']==entry['request_id'] and proof['candidate_digest']==observed['items_view']['record_digest']
        and proof['snapshot_digest']==digest(native_snapshot) and all(_hash(proof[k]) for k in ('candidate_digest','snapshot_digest','input_digest','identity_digest','actor_id','authority_digest'))
        and type(proof['verified_at']) is int and proof['verified_at']>0
        and [r['item_id'] for r in native_snapshot['items']]==observed['items_view']['item_ids'])
    require(len(encoded({k:v for k,v in plan.items() if k!='digest'}))<=180000)
    effect(plan['native_plan'])
    if plan['schema']==LINK_BUNDLE:
        from .pdf_intake_runner import ledger_source_id
        linked=plan['native_plan']['purchase_link'];source=entry['source']
        require(linked['source']==dict(source,source_id=ledger_source_id(plan['unit_id']),classification='normal',transaction_kind='purchase')
            and linked['receipt_uri']=='https://drive.google.com/file/d/'+source['source_id']+'/view#page='+str(plan['page']['page_number']))
    return plan


def writing_result(rid,snapshot_digest,plan):
    return dict(request_id=rid,snapshot_digest=snapshot_digest,purpose='ACCOUNTING_POST',state='記帳照合中',issues=[],
        posting_authority=False,financial_write_count=None,plan_digest=plan['digest'])


def posted_result(rid,snapshot_digest,plan,readback):
    return dict(request_id=rid,snapshot_digest=snapshot_digest,purpose='ACCOUNTING_POST',state='記帳済み',issues=[],
        posting_authority=False,financial_write_count=effect(plan['native_plan'])['expense_rows']+2,plan_digest=plan['digest'],
        exact_readback=True,native_plan_digest=plan['native_plan']['digest'],receipt_unit_id=plan['unit_id'])


def check_intent(value,request,rid):
    from .receipt_purpose_owner import check_request
    require(type(value) is dict and value.get('schema')==INTENT)
    base={'schema','phase','approval_digest','native_file_id','before_request','before_row','plan','plan_json'};phase=value.get('phase')
    require(phase in {'writer_started','publishing','complete'} and
        (set(value) in (base,base|{'writing_row'}) if phase=='writer_started' else
         set(value)==base|{'writing_row','readback','result'}|({'finished_row'} if phase=='complete' else set())))
    before=value['before_request'];require('posting' not in before);check_request(before,rid)
    require(before['state']=='complete' and before['result']['state']=='検証済み・未記帳' and before['result']['issues']==[]
        and {k:v for k,v in request.items() if k!='posting'}==before and _hash(value['approval_digest'])
        and type(value['native_file_id']) is str and re.fullmatch('[A-Za-z0-9_-]{10,150}',value['native_file_id']))
    plan=check_bundle(value['plan']);entry=plan['entry'];row=value['before_row']
    require(value['plan_json']==json.dumps({k:v for k,v in plan.items() if k!='digest'},
        ensure_ascii=True,sort_keys=True,separators=(',',':'),allow_nan=False))
    require(entry['request_id']==rid and digest(entry)==before['entry_digest'] and digest(plan['snapshot'])==before['snapshot_digest']
        and type(row) is list and len(row)==10 and row[:5]==[rid,entry['case_id'],entry['source']['source_id'],entry['source']['version'],entry['source']['sha256']]
        and json.loads(row[5])==plan['snapshot'] and row[6]==before['snapshot_digest']
        and row[7]=='検証済み・未記帳' and json.loads(row[8])==before['result'])
    if 'writing_row' in value:
        row=value['writing_row'];require(row[:7]==value['before_row'][:7] and row[7]=='記帳照合中' and json.loads(row[8])==writing_result(rid,before['snapshot_digest'],plan))
    if phase!='writer_started':
        readback=value['readback'];require(type(readback) is dict and set(readback)=={'plan_digest','native_plan_digest','ledger_digest','registry_digest','exact_readback','write_count'}
            and readback.get('exact_readback') is True and readback.get('plan_digest')==plan['digest']
            and readback.get('native_plan_digest')==plan['native_plan']['digest'] and _hash(readback['ledger_digest']) and _hash(readback['registry_digest'])
            and type(readback['write_count']) is int and readback['write_count']==effect(plan['native_plan'])['expense_rows']+2
            and value['result']==posted_result(rid,before['snapshot_digest'],plan,readback))
    if phase=='complete':
        row=value['finished_row'];require(row[:7]==value['before_row'][:7] and row[7]=='記帳済み' and json.loads(row[8])==value['result'])


def intent_payload(native,rid,intent):
    value=deepcopy(native.value);value['receipt_hosted_v1']['requests'][rid]['posting']=deepcopy(intent)
    check_intent(intent,value['receipt_hosted_v1']['requests'][rid],rid)
    fixed_fields=[]
    if 'writing_row' in intent:
        fixed_fields.append((('posting','writing_row',9),24))
    if 'readback' in intent:
        fixed_fields.extend((('posting','readback',key),64) for key in ('registry_digest','ledger_digest'))
    if 'finished_row' in intent:
        fixed_fields.append((('posting','finished_row',9),24))
    try:
        payload=native.prepare_payload(value,sized_request=rid,fixed_fields=fixed_fields)
    except StorageCapacityError:
        raise StateError('receipt_pdf_posting_root_capacity') from None
    size=(len(payload),text_units(payload))
    if size[1]>MAX_TEXT_UNITS or (not native.storage_enabled and size[0]>LEGACY_MAX_BYTES):
        raise StateError('receipt_pdf_posting_root_capacity')
    return value,payload,size


def save_intent(native,rid,intent,expected_size):
    value,payload,size=intent_payload(native,rid,intent)
    if size!=expected_size:
        raise StateError('receipt_pdf_posting_root_capacity_changed')
    native._write(value,payload)


def expected_row(before,result):
    return [*before[:7],result['state'],encoded(result).decode('utf-8'),TIMESTAMP_SAMPLE]


def check_posting_row(actual,expected):
    require(type(actual) is list and len(actual)==10 and actual[:9]==expected[:9] and
        type(actual[9]) is str and re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z',actual[9]))


def projected_intents(intent,rid,row,plan,write_count):
    writing=dict(intent,writing_row=expected_row(row,writing_result(rid,row[6],plan)))
    readback=dict(plan_digest=plan['digest'],native_plan_digest=plan['native_plan']['digest'],ledger_digest='0'*64,
        registry_digest='0'*64,exact_readback=True,write_count=write_count)
    publishing=dict(writing,phase='publishing',readback=readback,result=posted_result(rid,row[6],plan,readback))
    finished=dict(publishing,phase='complete',finished_row=expected_row(row,publishing['result']))
    return intent,writing,publishing,finished


def preflight(native,scope):
    """Target evidence stays fixed; unrelated healthy state is not a baseline."""
    from .receipt_hosted import ReceiptOwner
    validate_plan(scope);state=ReceiptOwner(native).read();entry=scope['entry'];rid=entry['request_id']
    require(native.transport.binding.file_id==scope['native_file_id'] and native.spreadsheet_id==scope['spreadsheet_id']
        and state['financial_write_enabled'] is False and state['requests'].get(rid)==scope['request']
        and native.transport.read()==native.payload)
    source=entry['source'];sid=source['source_id']
    from .receipt_confirmation import closed_intake_metadata
    require(not any(s['source_id']==sid or s['sha256']==source['sha256']
        for s in native.value['manifest']['sources']) and not any(
        r.get('source',{}).get('source_id')==sid or r.get('source',{}).get('sha256')==source['sha256']
        for r in state['records'].values()))
    for key,record in native.value.get('confirmation_items',{}).items():
        if record.get('source',{}).get('source_id')==sid or record.get('source',{}).get('sha256')==source['sha256']:
            require(closed_intake_metadata(key,record,source))
    return state


def prepare(runtime,entry,*,db,observe_financial,normal_claimed=None):
    """Read-only planning with actual registered/native evidence and materializer."""
    from .receipt_registered_pdf import validate as registered
    from .receipt_pdf_review import PDFReviews
    from .pdf_intake_runner import plan as native_plan,ledger_snapshot,ledger_source_id
    from .receipt_plan.planning import check_duplicates
    from .receipt_plan.models import ReceiptResult
    from .receipt_hosted import ReceiptOwner
    from .receipt_hosted_writer import existing_source_owner
    native=runtime.owner.store;rid=entry['request_id'];frozen=runtime.review.read(rid)
    if normal_claimed is None:
        ReceiptOwner(native).read()
        require(frozen['entry']==entry and frozen['row'][7]=='検証済み・未記帳')
    else:
        from .receipt_normal_pdf_posting import normal_context
        normal_context(runtime)
        request=native.value['receipt_hosted_v1']['requests'][rid]
        require(frozen==dict(entry=entry,row=normal_claimed) and normal_claimed[7:9]==['検証中','']
            and request['state']=='started' and request['phase']=='registration' and 'posting' not in request)
    financial=observe_financial()
    require(financial['financial_sha256']==digest(financial['values']) and financial['financial_metadata_sha256']==digest(financial['metadata']))
    validated=registered(runtime,rid,entry,frozen['row'])
    require(validated['state']=='検証済み・未記帳' and validated['issues']==[])
    service=runtime.purpose_services._get('pdf');require(type(service) is PDFReviews)
    from .receipt_shared_sources import SharedSourceBindings
    bound=service.shared_sources
    if normal_claimed is None:
        require(type(bound) is SharedSourceBindings and bound.stage_enabled is False
            and bound.native_file_id==native.transport.binding.file_id and bound.contains_source(entry['source']['source_id']))
        source_digest=bound.expected_digest
    else:
        from .receipt_normal_pdf_posting import source_fingerprint
        source_digest=source_fingerprint(runtime,entry)
    observed=service.observe(entry);before=service.store.load();record=before['pages'][observed['page_key']]
    require(record['status']!='privacy_observation_changed')
    unit=record['units'][observed['unit_id']];proposal=validated['native_proposal'];categories=db.categories();ledger=ledger_snapshot(db)
    require(service.read_categories()==categories and digest(unit)==observed['unit_digest'])
    parsed=proposal['validation']['parsed'];planned=None
    if normal_claimed is not None:
        from .receipt_purchase_link import existing_purchase
        if existing_purchase(db,ReceiptResult.model_validate(parsed)) is not None:
            from .receipt_normal_pdf_posting import prepare_registered_link
            planned=prepare_registered_link(runtime,parsed,observed['unit_id'],record['page'],unit['candidate']['prepared_at'],entry['source'])
            require(planned is not None)
    if planned is None:
        planned=native_plan(parsed,observed['unit_id'],record['page'],categories,unit['candidate']['prepared_at'])
        check_duplicates(db,ledger_source_id(observed['unit_id']),ReceiptResult.model_validate(parsed))
    require(not existing_source_owner(db,entry['source']))
    result=dict(schema=LINK_BUNDLE if 'purchase_link' in planned else BUNDLE,entry=deepcopy(entry),snapshot=json.loads(frozen['row'][5]),page_key=observed['page_key'],
        unit_id=observed['unit_id'],unit_digest=digest(unit),page=deepcopy(record['page']),native_plan=planned,
        native_snapshot=deepcopy(proposal['snapshot']),confirmation=deepcopy(proposal['registration_evidence']['confirmation']),
        categories=deepcopy(categories),before_registry_digest=digest(before),before_ledger_digest=digest(ledger),
        registry_binding_digest=digest(service.store.io.config),source_binding_digest=source_digest,
        before_financial_digest=financial['financial_sha256'],before_financial_metadata_digest=financial['financial_metadata_sha256'],
        review_binding=deepcopy(runtime.review.binding))
    result['digest']=digest(result);check_bundle(result)
    require(service.store.load()==before and db.categories()==categories and ledger_snapshot(db)==ledger
        and runtime.review.read(rid)==frozen and native.transport.read()==native.payload and observe_financial()==financial)
    service.observe(entry)
    return result


def verify_financial(plan,observation):
    """Existing seven-table values/formulas: only these exact native rows added."""
    from .receipt_parent_recovery import financial_ranges
    values=deepcopy(observation['values'])
    require(observation['financial_sha256']==digest(values) and observation['financial_metadata_sha256']==digest(observation['metadata'])
        and set(values)=={'FORMULA','UNFORMATTED_VALUE'})
    identities={op['table']:{r[0] for r in op['rows']} for op in plan['native_plan']['operations']}
    wanted_rows={op['table']:{r[0]:r for r in op['rows']} for op in plan['native_plan']['operations']}
    # The existing INSERT_ROWS writer grows only its three target grids.
    # Undo that exact growth, not arbitrary metadata differences or old hashes.
    before_meta=deepcopy(observation['metadata'])
    for sheet in before_meta['sheets']:
        props=sheet['properties'];title=props['title']
        if title in identities:props['gridProperties']['rowCount']-=len(identities[title])
    require(digest(before_meta)==plan['before_financial_metadata_digest'])
    after_ranges=financial_ranges(observation['metadata']);before_ranges=financial_ranges(before_meta)
    restored={}
    def address(region):
        match=re.fullmatch(r"'((?:[^']|'')+)'!A([1-9][0-9]*):([A-Z]+)([1-9][0-9]*)",region)
        require(match is not None)
        return match[1].replace("''", "'"),int(match[2]),int(match[4])
    for render,regions in values.items():
        require([r['range'] for r in regions]==after_ranges)
        tables={}
        for region in regions:
            require(set(region) in ({'range','majorDimension'},{'range','majorDimension','values'}) and region['majorDimension']=='ROWS')
            title,start,end=address(region['range']);rows=region.get('values',[])
            require(type(rows) is list and len(rows)<=end-start+1 and all(type(r) is list for r in rows))
            tables.setdefault(title,{}).update((start+i,row) for i,row in enumerate(rows))
        for title,ids in identities.items():
            rows=tables[title];removed=[n for n,row in rows.items() if row and row[0] in ids]
            require(len(removed)==len(ids) and {rows[n][0] for n in removed}==ids)
            for n in removed:
                row=rows[n];wanted=wanted_rows[title][row[0]];width=len(wanted)
                require(row[:width]+['']*max(0,width-len(row))==wanted)
                tail=row[width:]
                if title=='支出明細' and render=='FORMULA' and tail and tail[0]:
                    from .category_navigation import return_formula,WORKFLOW
                    navigation=[s['properties']['sheetId'] for s in before_meta['sheets'] if s['properties']['title']==WORKFLOW]
                    if not navigation:
                        dependency=observation.get('category_navigation')
                        require(type(dependency)is dict and set(dependency)=={'sheetId','title'}
                            and dependency['title']==WORKFLOW and type(dependency['sheetId'])is int and dependency['sheetId']>0)
                        navigation=[dependency['sheetId']]
                    require(len(navigation)==1);workflow=navigation[0]
                    require(width==13 and tail[0]==return_formula(before_meta['spreadsheetId'],workflow))
                    tail=tail[1:]
                require(all(cell=='' for cell in tail))
            tables[title]={n-sum(i<n for i in removed):row for n,row in rows.items() if n not in removed}
        restored[render]=[]
        for region in before_ranges:
            title,start,end=address(region)
            rows=[tables[title].get(n,[]) for n in range(start,end+1)]
            while rows and not rows[-1]:rows.pop()
            item=dict(range=region,majorDimension='ROWS')
            if rows:item['values']=rows
            restored[render].append(item)
    require(digest(restored)==plan['before_financial_digest'])


def post(runtime,scope,*,db,authority,runner,observe_financial,apply):
    """One private financial attempt, existing receiver and native writer only."""
    from .receipt_hosted_writer import ProductionReceiptAuthority,ReviewOnlyReceiptAuthority
    from .receipt_hosted_review import OwnerReviewPort
    from .pdf_intake_runner import PageIntake,exact_readback,ledger_snapshot
    mark('owner');native=runtime.owner.store;preflight(native,scope)
    require(type(runtime.review) is OwnerReviewPort and type(runner) is PageIntake
        and (type(authority) is ProductionReceiptAuthority if apply else type(authority) is ReviewOnlyReceiptAuthority))
    execution_request(authority.env,scope,apply=apply);authority.check()
    entry=scope['entry'];rid=entry['request_id'];row=scope['row'];port=runtime.review
    require(port.read(rid)==dict(entry=entry,row=row))
    plan=prepare(runtime,entry,db=db,observe_financial=observe_financial)
    require(effect(plan['native_plan'])==scope['effect'] and plan['registry_binding_digest']==scope['registry_binding_digest']
        and plan['source_binding_digest']==scope['source_binding_digest'] and digest(plan['review_binding'])==scope['review_binding_digest']
        and runner.store is runtime.purpose_services._get('pdf').store
        and runner.db is db)
    require(port.post_validated('inspect',rid,scope['native_file_id'],sha256(native.payload).hexdigest())==
        dict(request_id=rid,verified=True,financial_write_count=0))
    authority.check();execution_request(authority.env,scope,apply=apply)
    intent=dict(schema=INTENT,phase='writer_started',approval_digest=digest(scope),native_file_id=scope['native_file_id'],
        before_request=deepcopy(scope['request']),before_row=deepcopy(row),plan=plan,
        plan_json=json.dumps({k:v for k,v in plan.items() if k!='digest'},ensure_ascii=True,sort_keys=True,separators=(',',':'),allow_nan=False))
    write_count=scope['effect']['expense_rows']+2
    projections=projected_intents(intent,rid,row,plan,write_count)
    sizes=[intent_payload(native,rid,state)[2] for state in projections]
    print(CAPACITY_TRACE+json.dumps(dict(stages=[dict(bytes=raw,utf16_units=units) for raw,units in sizes]),
        separators=(',',':')),file=sys.stderr,flush=True)
    if not apply:
        after=observe_financial()
        require(digest(after['values'])==after['financial_sha256']==plan['before_financial_digest']
            and digest(after['metadata'])==after['financial_metadata_sha256']==plan['before_financial_metadata_digest']
            and digest(runner.store.load())==plan['before_registry_digest']
            and port.read(rid)==dict(entry=entry,row=row) and native.transport.read()==native.payload)
        authority.check()
        evidence=dict(scope_digest=digest(scope),financial_write_count=0,**scope['effect'])
        print(PREVIEW_TRACE+json.dumps(evidence,separators=(',',':')),file=sys.stderr,flush=True)
        return dict(found=1,written=0,needs_review=1,unchanged=0,failure=0)
    authority.check();execution_request(authority.env,scope,apply=apply)
    mark('state_install');save_intent(native,rid,intent,sizes[0])
    answer=port.post_validated('begin',rid,scope['native_file_id'],sha256(native.payload).hexdigest())
    require(answer['financial_write_count']==0);check_posting_row(answer['row'],projections[1]['writing_row'])
    intent['writing_row']=answer['row'];save_intent(native,rid,intent,sizes[1])
    execution=RegisteredPDFExecution(native,scope,plan,port=port,bound=runtime.purpose_services._get('pdf').shared_sources,authority=authority)
    mark('native');result=runner.post_registered(execution,apply=True)
    require(result==dict(status='imported',write=1,items=scope['effect']['expense_rows'],total=scope['effect']['total']))
    mark('readback');execution.guard();verify_financial(plan,observe_financial())
    require(exact_readback(db,plan['native_plan'],plan['before_ledger_digest'])=='complete')
    readback=dict(plan_digest=plan['digest'],native_plan_digest=plan['native_plan']['digest'],ledger_digest=digest(ledger_snapshot(db)),
        registry_digest=digest(runner.store.load()),exact_readback=True,write_count=write_count)
    intent.update(phase='publishing',readback=readback,result=posted_result(rid,row[6],plan,readback));save_intent(native,rid,intent,sizes[2])
    answer=port.post_validated('finish',rid,scope['native_file_id'],sha256(native.payload).hexdigest());finished=answer['row']
    check_posting_row(finished,projections[3]['finished_row'])
    require(answer['financial_write_count']==0 and port.read(rid)==dict(entry=entry,row=finished))
    authority.check();require(native.transport.read()==native.payload and digest(runner.store.load())==readback['registry_digest']
        and exact_readback(db,plan['native_plan'],plan['before_ledger_digest'])=='complete')
    verify_financial(plan,observe_financial())
    intent.update(phase='complete',finished_row=finished);save_intent(native,rid,intent,sizes[3])
    return dict(found=1,written=1,needs_review=0,unchanged=0,failure=0)


def execution_request(env,scope,*,apply):
    from .receipt_manual_posting import execution_request as existing
    existing(env,scope,apply=apply)


def prepare_scan(env):
    scope=configuration(env)
    if scope is None:return None
    from pathlib import Path
    from .receipt_confirmation_production import open_context
    _,native,_,_=open_context(env,False);preflight(native,scope)
    require(env.get('RECEIPT_PARENT_ATTEMPT') and not env.get('RECEIPT_REVIEW_ONLY_PARENT_SHA256'))
    path=Path(env['RECEIPT_SCAN_PLAN'])
    path.write_text(json.dumps(dict(sources=[],multipage_sources=[],hosted_receipts=True,pdf_posting=True)),encoding='utf-8')
    path.chmod(0o600)
    return dict(found=1,written=0,medical_pending=0,medical_detected=0,blocked=0)


def open_runner(service,db,*,apply):
    """Same configured native registry and existing SA; no new resource/grant."""
    from pathlib import Path
    from .pdf_intake_registry import DriveRegistryIO,RegistryStore
    from .pdf_intake_runner import PageIntake
    from .settings import service_account_source
    old=service.store
    require(type(old) is RegistryStore and type(old.io) is DriveRegistryIO)
    if apply:
        path,info=service_account_source();info=info or json.loads(Path(path).read_bytes())
        io=DriveRegistryIO(old.io.config,info,writable=True);replacement=RegistryStore(io,io.anchor)
        require(replacement.anchor==old.anchor and replacement.load()==old.load())
        service.store=replacement
    def denied(*_):raise StateError('receipt_pdf_posting_capability_forbidden')
    return PageIntake(service.store,denied,db,None,denied,unit_limit=1)


def run_from_environment(settings,env,*,apply):
    from .receipt_hosted import production_authority,HostedReceiptPipeline
    from .receipt_hosted_writer import ReviewOnlyReceiptAuthority
    from .receipt_confirmation_production import open_context
    from .receipt_purpose_owner import open_services,review_source_folder
    from .receipt_hosted_review import open_review
    from .receipt_pipeline import ReceiptPipeline
    from .receipt_parent_recovery import financial_observation
    from .google_clients import read_only_sheets_service
    scope=validate_plan(configuration(env));execution_request(env,scope,apply=apply)
    authority=production_authority(settings,env)
    if not apply:
        require(not env.get('RECEIPT_PARENT_ATTEMPT'))
        authority=ReviewOnlyReceiptAuthority(dict(env,RECEIPT_REVIEW_ONLY_PARENT_SHA256=sha256(authority.ledger.payload).hexdigest()),authority.ledger)
    mark('parent');authority.check();mark('context');current,native,db,verify=open_context(env,apply);preflight(native,scope)
    require(current.spreadsheet_id==settings.spreadsheet_id)
    port=open_review(env,native.value['manifest'],settings.spreadsheet_id,review_source_folder(settings,native,env))
    from .sheets import SheetsReadPacer
    pacer=getattr(db,'_read_pacer',None) or SheetsReadPacer();db._read_pacer=pacer
    services=open_services(settings,native,verify,env,read_pacer=pacer)
    service=services._get('pdf');runner=open_runner(service,db,apply=apply)
    def denied(*_):raise StateError('receipt_pdf_posting_capability_forbidden')
    runtime=HostedReceiptPipeline(native,ReceiptPipeline(db,None),sources={},verify_source=denied,review=port,
        native_apply=False,purpose_services=services,legacy_migration=True)
    sheets=read_only_sheets_service()
    return post(runtime,scope,db=db,authority=authority,runner=runner,
        observe_financial=lambda:financial_observation(settings,sheets,include_values=True),apply=apply)


def preview_from_environment(env):
    from .settings import Settings
    return run_from_environment(Settings(),env,apply=False)


class RegisteredPDFExecution:
    """Checks existing private parent + exact financial intent, never issues authority."""
    def __init__(self,native,scope,plan,*,port,bound,authority,normal_runtime=None):
        self.normal_runtime=normal_runtime
        if normal_runtime is not None:
            from .receipt_normal_pdf_posting import initialize_execution
            initialize_execution(self,normal_runtime,native,scope,plan,port,bound,authority)
            return
        from .receipt_hosted_writer import ProductionReceiptAuthority
        from .receipt_hosted_review import OwnerReviewPort
        from .receipt_shared_sources import SharedSourceBindings
        validate_plan(scope);check_bundle(plan)
        require(type(authority) is ProductionReceiptAuthority and type(port) is OwnerReviewPort and type(bound) is SharedSourceBindings
            and bound.stage_enabled is False and bound.native_file_id==scope['native_file_id']
            and bound.expected_digest==scope['source_binding_digest']==plan['source_binding_digest']
            and scope['registry_binding_digest']==plan['registry_binding_digest'] and scope['entry']==plan['entry']
            and digest(plan['review_binding'])==scope['review_binding_digest'] and port.binding==plan['review_binding']
            and effect(plan['native_plan'])==scope['effect'] and plan['snapshot']==json.loads(scope['row'][5]))
        self.native,self.scope,self.plan=native,deepcopy(scope),deepcopy(plan)
        self.port,self.bound,self.authority=port,bound,authority
        self.request_id=plan['entry']['request_id'];self.claimed_registry_digest=None;self.expected_claim=None

    def guard(self):
        if self.normal_runtime is not None:
            from .receipt_normal_pdf_posting import execution_guard
            execution_guard(self)
            return
        from .receipt_manual_posting import execution_request
        from .receipt_review_layout import supported_status
        execution_request(self.authority.env,self.scope,apply=True);self.authority.check()
        require(self.native.transport.read()==self.native.payload)
        state=self.native.value['receipt_hosted_v1'];request=state['requests'][self.request_id];intent=request.get('posting')
        require(state['financial_write_enabled'] is False and state['enabled'] is True and state['stopped'] is False
            and type(intent) is dict and intent.get('schema')==INTENT and intent['phase']=='writer_started'
            and intent['approval_digest']==digest(self.scope) and intent['native_file_id']==self.scope['native_file_id']
            and intent['plan']==self.plan and 'writing_row' in intent)
        check_intent(intent,request,self.request_id)
        require(self.plan['confirmation']['actor_id']==digest(self.native.value['manifest']['owner_email']))
        status=self.port.status();binding=getattr(self.port,'binding',None)
        require(type(binding) is dict and binding==self.plan['review_binding'] and status.get('enabled') is True and status.get('stopped') is False
            and status.get('financial_write_count')==0 and supported_status(status)
            and binding['owner_email']==self.native.value['manifest']['owner_email']
            and status.get('binding')=={k:v for k,v in binding.items() if k!='deployment_id'}
            and all(status.get(k)==v for k,v in self.bound.receiver_binding().items())
            and self.port.read(self.request_id)==dict(entry=self.plan['entry'],row=intent['writing_row']))
        from .receipt_pdf_prepared_items import source_ref
        entry=self.plan['entry']
        observed=self.bound.verify(source_ref(entry['native_ref'],json.loads(entry['native_snapshot_json'])),self.plan['page']['source'])
        require(observed['source']==self.plan['entry']['source'] and observed['binding_digest']==self.scope['source_binding_digest'])

    def authorize(self,runner,key,uid,record,expected):
        self.guard()
        require(key==self.plan['page_key'] and uid==self.plan['unit_id'] and record['page']==self.plan['page']
            and runner.current_page(record['page']['source']['source_file_id'],record['page']['page_number'])==record['page']
            and expected==self.plan['native_plan'] and digest(runner.store.io.config)==self.plan['registry_binding_digest']
            and list(map(tuple,runner.db.categories()))==list(map(tuple,self.plan['categories'])))
        current=runner.store.load()
        require(digest(current)==(self.claimed_registry_digest or self.plan['before_registry_digest']))

    def before_claim(self,runner,current,before_ledger_digest,intent):
        require(self.claimed_registry_digest is None and self.expected_claim is None and digest(current)==self.plan['before_registry_digest']
            and before_ledger_digest==self.plan['before_ledger_digest'] and intent['request_id']==self.request_id
            and intent['plan']==self.plan['native_plan'] and intent['owner_plan_digest']==self.plan['digest']
            and digest(current['pages'][self.plan['page_key']]['units'][self.plan['unit_id']])==self.plan['unit_digest'])
        self.expected_claim=deepcopy(current)
        self.expected_claim['pages'][self.plan['page_key']]['units'][self.plan['unit_id']]['intent']=deepcopy(intent)
        self.expected_claim['generation']+=1

    def claim_fields(self):
        return dict(posting_origin='registered_owner_pdf_v1',approval_digest=digest(self.scope),owner_plan_digest=self.plan['digest'])

    def after_claim(self,runner,current):
        require(self.expected_claim is not None and current==self.expected_claim and runner.store.load()==current)
        self.claimed_registry_digest=digest(current)

    def after_native_complete(self,runner,current):
        from .pdf_intake_runner import ledger_source_id
        expected=deepcopy(self.expected_claim);unit=expected['pages'][self.plan['page_key']]['units'][self.plan['unit_id']]
        actual=current['pages'][self.plan['page_key']]['units'][self.plan['unit_id']]
        readback=actual.get('readback')
        require(type(readback) is dict and set(readback)=={'plan_digest','receipt_id','import_id','verified_at'}
            and readback['plan_digest']==self.plan['native_plan']['digest'] and type(readback['verified_at']) is str
            and readback['receipt_id']=='R-'+ledger_source_id(self.plan['unit_id'])
            and readback['import_id']=='receipt:'+ledger_source_id(self.plan['unit_id']))
        unit['status']='imported';unit['intent']['status']='complete';unit['readback']=deepcopy(readback);expected['generation']+=1
        require(current==expected and runner.store.load()==current)
        self.claimed_registry_digest=digest(current)
