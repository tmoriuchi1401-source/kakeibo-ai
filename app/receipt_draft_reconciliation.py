"""Explicit, archived reconciliation of two UNREGISTERED legacy drafts.

No source mutation, financial writer, parent release, nonce replacement or
automatic retry. Ordinary intake/registration guards remain exact. The fixed
private record and deployment require separate operator approval.
"""
from copy import deepcopy
from hashlib import sha256
import base64
import json
import re
import zlib

from .drive_run_state import StateError
from .page_receipt_model import digest
from . import receipt_review_purposes as p
from .receipt_reimport_production import encoded
from .receipt_execution_diagnostics import mark

SCHEMA='receipt-draft-reconciliation-v1'
HISTORY='receipt_draft_reconciliation_history'
OLD_RECEIPT_BLOCK='未反映: レシートは商品別明細の修正・検証が必要です。この操作では総額1行の記帳になるため停止しました'


def require(value):
    if not value:raise StateError('receipt_draft_reconciliation_changed')


def configuration(env):
    info=json.loads(env.get('GOOGLE_RECEIPT_OWNER_TOKEN_JSON','null'))
    value=info.get('review_draft_reconciliation') if type(info) is dict else None
    if type(value) is dict and value.get('schema')=='receipt-draft-reconciliation-config-v1':
        try:
            require(set(value)=={'schema','record_b64z','record_digest'} and type(value['record_b64z']) is str
                and len(value['record_b64z'])<=44000)
            compressed=base64.b64decode(value['record_b64z'],validate=True);require(len(compressed)<=32768)
            decoder=zlib.decompressobj();raw=decoder.decompress(compressed,180001)
            require(len(raw)<=180000 and decoder.eof and not decoder.unconsumed_tail and not decoder.unused_data)
            record=json.loads(raw);require(digest(record)==value['record_digest'])
            return validate_record(record)
        except (ValueError,TypeError,zlib.error):raise StateError('receipt_draft_reconciliation_changed') from None
    return value


def pack_record(record):
    """Fit the fixed evidence in the existing credential Secret, no new store."""
    validate_record(record)
    return dict(schema='receipt-draft-reconciliation-config-v1',record_digest=digest(record),
        record_b64z=base64.b64encode(zlib.compress(encoded(record),9)).decode('ascii'))


def replacement(old, current_source, current_before, existing_payment=None):
    """Only version and three generated review cells can differ; keep UUID."""
    p.check_case(old)
    require(old['kind']=='legacy_manual' and not old['hold_reason'])
    source=old['source'];require(set(current_source)==set(source))
    require({k:v for k,v in source.items() if k!='version'}=={k:v for k,v in current_source.items() if k!='version'})
    require(re.fullmatch('[1-9][0-9]*',current_source['version']) is not None
        and int(current_source['version'])>int(source['version']))
    proof=json.loads(old['native_snapshot_json']);before=proof['before']
    require(set(before)==set(current_before) and all(before[k]==current_before[k] for k in before if k!='review_rows'))
    require(len(before['review_rows'])==len(current_before['review_rows'])==1)
    a,b=before['review_rows'][0],current_before['review_rows'][0]
    require(len(a)==len(b)==22 and all(a[n]==b[n] for n in range(22) if n not in {7,9,16}))
    require(a[16]=='' and b[16] in {'',OLD_RECEIPT_BLOCK})
    proof['before']=deepcopy(current_before)
    evidence=proof['evidence'];evidence['current_source']['version']=current_source['version']
    if existing_payment is not None:
        from .receipt_legacy_posting import check_existing_payment
        require('verified_existing_payment' not in evidence)
        check_existing_payment(existing_payment,before['import_rows'][0])
        evidence['verified_existing_payment']=deepcopy(existing_payment)
    # Retain the old raw row width and every owner input, including blank cells.
    for n in (7,9,16):evidence['review_row'][n]=b[n]
    proof['evidence_digest']=digest(evidence)
    new=deepcopy(old);new['source']=deepcopy(current_source)
    new['native_snapshot_json']=json.dumps(proof,ensure_ascii=True,sort_keys=True,separators=(',',':'))
    new['native_ref']['snapshot_digest']=digest(proof)
    new['baseline_digest']=digest({k:v for k,v in new.items() if k not in {'request_id','baseline_digest'}})
    return p.check_case(new)


def validate_record(record):
    fields={'schema','native_sha256','parent_sha256','financial_sha256','financial_metadata_sha256',
        'ui_sha256','sources','changes','confirmed_no_original_edits','evidence_reference'}
    require(type(record) is dict and set(record)==fields and record['schema']==SCHEMA
        and record['confirmed_no_original_edits'] is True and type(record['evidence_reference']) is str
        and 1<=len(record['evidence_reference'])<=1000)
    require(all(type(record[k]) is str and re.fullmatch('[a-f0-9]{64}',record[k]) for k in
        ('native_sha256','parent_sha256','financial_sha256','financial_metadata_sha256','ui_sha256')))
    require(type(record['changes']) is list and len(record['changes'])==2
        and type(record['sources']) is list and len(record['sources'])==2)
    ids=[]
    for change in record['changes']:
        require(type(change) is dict and set(change)=={'before_entry','after_entry','before_ui','validation'})
        validation=change['validation']
        require(type(validation) is dict and set(validation)=={'state','duplicate_expense_ids'}
            and validation['state'] in {'validated_unposted','existing_duplicate_hold'}
            and type(validation['duplicate_expense_ids']) is list
            and len(set(validation['duplicate_expense_ids']))==len(validation['duplicate_expense_ids'])<=10
            and all(type(x) is str and re.fullmatch('[A-Za-z0-9:_-]{1,200}',x) for x in validation['duplicate_expense_ids'])
            and bool(validation['duplicate_expense_ids'])==(validation['state']=='existing_duplicate_hold'))
        old,new,row=change['before_entry'],change['after_entry'],change['before_ui']
        proof=json.loads(new['native_snapshot_json'])
        previous=json.loads(old['native_snapshot_json'])['evidence'].get('verified_existing_payment')
        payment=proof['evidence'].get('verified_existing_payment')
        require(new==replacement(old,new['source'],proof['before'],existing_payment=payment if previous is None else None))
        require(type(row) is list and len(row)==112 and row[8]=='ready:'+old['request_id']
            and row[81:96]==p.machine(old) and row[:3]==p.make_row(old)[:3])
        candidate=deepcopy(row);candidate[8]='register:'+old['request_id']
        p.snapshot_from_row(candidate,old)  # Exact input/machine binding, no request.
        ids.append((old['case_id'],old['request_id'],old['source']['source_id'],old['source']['sha256']))
        found=[s for s in record['sources'] if s.get('id')==new['source']['source_id']]
        require(len(found)==1 and found[0]['version']==new['source']['version']
            and found[0]['sha256Checksum']==new['source']['sha256'] and found[0]['mimeType']==new['source']['mime_type']
            and found[0]['trashed'] is False)
    require(all(len(set(x))==2 for x in zip(*ids)) and len(encoded(record))<=180000)
    return record


def reconcile(native, record, *, observe, guard, port, validate, apply):
    """Reserve before Script effects; archive raw preimages in existing Drive."""
    from .receipt_hosted import ReceiptOwner,KEY
    from .receipt_purpose_owner import check_review_only_plan
    mark('native');validate_record(record);guard()
    require(sha256(native.payload).hexdigest()==record['native_sha256'])
    owner=ReceiptOwner(native);state=owner.read();key=digest(record)
    require(not state['financial_write_enabled'] and not state['records'] and key not in native.value.get(HISTORY,{}))
    require(all(x.get('phase')=='complete' for x in native.value.get(HISTORY,{}).values()))
    before_entries=[x['before_entry'] for x in record['changes']]
    require(state['review_only_plan']['entries']==before_entries)
    for entry in before_entries:
        r=state['requests'].get(entry['request_id'])
        require(r is not None and r['state']=='draft' and r['phase']=='intake' and r['entry_digest']==digest(entry))
    expected={k:record[k] for k in ('financial_sha256','financial_metadata_sha256','ui_sha256','sources')}
    require(observe(False)==expected)
    for change in record['changes']:require(validate(change['after_entry'],change['before_ui'])==change['validation'])
    guard();require(observe(False)==expected)
    if not apply:return dict(found=2,written=0,unchanged=0,needs_review=2,failure=0)
    value=deepcopy(native.value)
    value.setdefault(HISTORY,{})[key]=dict(phase='started',record=deepcopy(record),
        before_plan=deepcopy(state['review_only_plan']),before_requests=deepcopy(state['requests']))
    for entry in before_entries:value[KEY]['requests'][entry['request_id']]['state']='started'
    mark('state_install');guard();native.save(value)
    # A lost response remains started. No catch/retry, forced completion or UUID.
    payload_hash=sha256(encoded(value)).hexdigest()
    mark('owner');require(port.reconcile_drafts('apply',record,native.transport.binding.file_id,payload_hash)==
        dict(record_digest=key,drafts=2,financial_write_count=0))
    actual=observe(True)
    require({k:v for k,v in actual.items() if k!='ui_sha256'}=={k:v for k,v in expected.items() if k!='ui_sha256'})
    for change in record['changes']:require(validate(change['after_entry'],change['before_ui'])==change['validation'])
    guard()
    value=deepcopy(native.value);entries=[deepcopy(x['after_entry']) for x in record['changes']]
    plan=dict(schema='receipt-hosted-review-only-plan-v1',entries=entries,digest=digest(entries))
    check_review_only_plan(plan);value[KEY]['review_only_plan']=plan
    for entry in entries:
        r=value[KEY]['requests'][entry['request_id']]
        r.update(state='draft',native_ref=deepcopy(entry['native_ref']),entry_digest=digest(entry),snapshot_digest=entry['baseline_digest'])
    value[HISTORY][key]['phase']='complete'
    mark('readback');native.save(value);ReceiptOwner(native).read();guard()
    require(port.reconcile_drafts('finish',record,native.transport.binding.file_id,sha256(encoded(value)).hexdigest())==
        dict(record_digest=key,verified=True,financial_write_count=0))
    actual=observe(False)
    require({k:v for k,v in actual.items() if k!='ui_sha256'}=={k:v for k,v in expected.items() if k!='ui_sha256'})
    guard()
    return dict(found=2,written=0,unchanged=0,needs_review=2,failure=0)


def run_from_environment(settings, env):
    """Existing metadata-only Cloud receipt run and common production lock."""
    from .receipt_confirmation_production import open_context
    from .receipt_hosted import production_authority,pdf_source_unowned
    from .receipt_hosted_writer import ReviewOnlyReceiptAuthority
    from .receipt_hosted_review import open_registration_observer,_open_port
    from .google_clients import read_only_drive_service,read_only_sheets_service
    from .receipt_parent_recovery import observation
    from .receipt_purpose_owner import open_services,review_only_configuration
    from .receipt_legacy_posting import manual_plan
    record=validate_record(configuration(env))
    require(env.get('GITHUB_EVENT_NAME')=='workflow_dispatch' and env.get('GITHUB_RUN_ATTEMPT')=='1'
        and env.get('GITHUB_ACTOR')==env.get('GITHUB_TRIGGERING_ACTOR')==env.get('GITHUB_REPOSITORY','').split('/')[0]
        and env.get('RUNNER_DEBUG')!='1')
    authority=production_authority(settings,env)
    require(type(authority) is ReviewOnlyReceiptAuthority)
    def guard():
        authority.check();require(sha256(authority.ledger.transport.read()).hexdigest()==record['parent_sha256'])
    guard();_,native,_,verify=open_context(env,True)
    manifest=native.value['manifest'];folder=manifest['folder_id']
    require(review_only_configuration(env)==native.value['receipt_hosted_v1']['review_only_plan'])
    require(all(s['parents']==[folder] and s['owners']==[{'emailAddress':manifest['owner_email']}] for s in record['sources']))
    observer=open_registration_observer(env,manifest,settings.spreadsheet_id,folder)
    port,_=_open_port(env,manifest,settings.spreadsheet_id,folder)
    reader=read_only_drive_service();sheets=read_only_sheets_service()
    services=open_services(settings,native,verify,env)._get('legacy')
    def validate(entry,row):
        metadata=verify(entry['source'],folder)
        require(metadata['version']==entry['source']['version'] and services['owner_check'](entry['source']) is True
            and pdf_source_unowned(settings,env,entry['source']) is True)
        amended=deepcopy(row);amended[81:96]=p.machine(entry);amended[8]='register:'+entry['request_id']
        inputs=p.validate_snapshot(p.snapshot_from_row(amended,entry),entry)
        result=manual_plan(entry,inputs,services['db'],services['readers'])
        require(result['financial_write_count']==0 and (result['state']=='検証済み・未記帳' and not result['issues']
            or result['state']=='保留' and result['issues']==['existing_receipt_duplicate']))
        return dict(state='existing_duplicate_hold' if result['issues'] else 'validated_unposted',
            duplicate_expense_ids=result['duplicate_expense_ids'])
    return reconcile(native,record,observe=lambda stopped:observation(settings,env,record,reader,sheets,observer,expected_stop=stopped),
        guard=guard,port=port,validate=validate,apply=True)
