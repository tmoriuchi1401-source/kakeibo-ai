"""Actual Script + existing backend/materializer; synthetic IO only."""
from copy import deepcopy
from hashlib import sha256
import json

import pytest

from app import receipt_source_identity as identity,receipt_source_restoration as restoration
from app.drive_run_state import StateError
from app.page_receipt_model import digest
from test_receipt_hosted_connection import script


def baseline(source,metadata,old=None):
    current=deepcopy(metadata)
    for p in current['permissions']:p['id']='synthetic-'+digest(p['emailAddress'])[:20]
    current.update(headRevisionId='synthetic-content-revision',properties={},appProperties={})
    current=identity.observation(current)
    value=dict(schema=identity.SCHEMA,source=deepcopy(source),legacy_metadata=deepcopy(old or identity.legacy(current)),
        owner=current,service_account=deepcopy(current),approval_reference='Synthetic explicit baseline adoption',evidence_digest='e'*64)
    value['digest']=digest(value);return identity.check(value)


def recover_fixture(runtime,bridge,entry,service,*,metadata,flags,register,fault=None,separate=False,numeric=False):
    from app.receipt_shared_sources import KEY
    from app.receipt_review_layout import from_column
    native=runtime.owner.store;bound=service.shared_sources
    if numeric:
        value=deepcopy(native.value)
        value['legacy_numeric_evidence']={'integer_float':1.0,'fraction':0.625,'negative_zero':-0.0,'exponent':1e-5}
        native.save(value)
    bridge.registration_status=lambda rid:bridge.call(dict(action='registration_status',request_id=rid,verify_source=False))
    old=next(b['metadata'] for b in native.value[KEY]['bindings'] if b['metadata']['id']==entry['source']['source_id'])
    current=baseline(entry['source'],metadata,old)
    current['owner']['version']=current['service_account']['version']=str(int(old['version'])+1)
    current['digest']=digest({k:v for k,v in current.items() if k!='digest'});identity.check(current)
    metadata.clear();metadata.update(deepcopy(current['owner']))
    flags['drive_metadata_by_id'][metadata['id']]=deepcopy(metadata)
    bound.read_identity_root=lambda:deepcopy(native.value)
    bound.owner_metadata=lambda sid:deepcopy(metadata)
    bound.sa_metadata=lambda sid:deepcopy(metadata)
    with pytest.raises(StateError,match='review_shared_source_binding_changed'):register()
    rid=entry['request_id'];assert bridge.pending()==[] and bridge.registration_status(rid)['target_request_count']==0
    diagnostic=bridge.registration_status(rid)['registration_failure']
    assert diagnostic['stage']=='source' and diagnostic['code']=='review_shared_source_binding_changed'
    col=bridge.state['column_grid'][0].index(entry['case_id'])
    row=from_column([r[col] for r in bridge.state['column_grid']],entry)
    snapshot=bridge.call(dict(action='snapshot',row=row,entry=entry))
    record=dict(schema=restoration.SCHEMA,native_file_id=native.transport.binding.file_id,
        review_spreadsheet_id=json.loads(bridge.state['properties']['RECEIPT_REVIEW_CONFIG_JSON'])['spreadsheet_id'],before_native_sha256=sha256(native.payload).hexdigest(),
        before_root_digest=digest(native.value),before_receiver_root_digest=bridge.status()['registration_root_digest'],baselines=[current],
        registration=dict(entry=entry,snapshot=snapshot,before_request=deepcopy(native.value['receipt_hosted_v1']['requests'][rid]),
                          trigger_evidence_digest=digest('Synthetic real trigger failure evidence')),observations={},
        observed_sources={digest(entry['source']):identity.verify(current,[metadata]*2,[metadata]*2)},
        approval_reference='Synthetic fixed one-shot restoration approval')
    def observe():
        return {k:(bridge.status()['source_binding_operator']['peer_properties_sha256'] if k=='script_peer_sha256' else
                   digest({digest(entry['source']):identity.verify(current,[metadata]*2,[metadata]*2)}) if k=='originals_sha256' else 'a'*64)
                for k in restoration.OBSERVATIONS}
    record['observations']=observe();restoration.checked(record)
    if numeric:assert record['before_receiver_root_digest']!=record['before_root_digest']
    bridge.restoration_record=record
    def inspect():
        restoration.require(bridge.pending()==[] and bridge.registration_status(rid)['target_request_count']==0)
    if separate:
        adoption=deepcopy(record);adoption['registration']=None
        assert restoration.operate(native,adoption,guard=lambda:None,observe=observe,inspect=inspect,port=bridge,apply=True)['registrations']==0
        record.update(baselines=[],before_native_sha256=sha256(native.payload).hexdigest(),before_root_digest=digest(native.value),
                      before_receiver_root_digest=bridge.status()['registration_root_digest'])
        record['observations']=observe();restoration.checked(record);bridge.restoration_record=record
    bridge.restore_registration=lambda key,fid,payload:bridge.call(dict(action='restore_registration',
        command=dict(record_digest=key,file_id=fid,payload_sha256=payload)))
    if fault=='wrong_root':
        invoke=bridge.restore_registration
        bridge.restore_registration=lambda key,fid,payload:invoke(key,'unapproved-synthetic-root',payload)
    if fault=='source_after_reservation':
        invoke=bridge.restore_registration
        def source_race(*args):
            changed=deepcopy(metadata);changed['version']=str(int(changed['version'])+1)
            flags['drive_metadata_by_id'][changed['id']]=changed
            return invoke(*args)
        bridge.restore_registration=source_race
    if fault=='receiver_digest':record['before_receiver_root_digest']='0'*64
    if fault=='missing_receiver_digest':
        read_status=bridge.status
        bridge.status=lambda:{k:v for k,v in read_status().items() if k!='registration_root_digest'}
    before=deepcopy(native.value);calls=len(bridge.calls)
    assert restoration.operate(native,record,guard=lambda:None,observe=observe,inspect=inspect,port=bridge,apply=False)['registrations']==0
    assert native.value==before and 'restore_registration' not in bridge.calls[calls:]
    if fault=='late':
        bridge.state['requests'].append([rid,entry['case_id'],entry['source']['source_id'],entry['source']['version'],entry['source']['sha256'],
            json.dumps(snapshot,sort_keys=True,separators=(',',':'),ensure_ascii=True),digest(snapshot),'受付済み','','2026-01-01T00:00:00.000Z'])
    if fault=='input':
        from app.receipt_review_layout import fields
        at=next(i for i,(_,key) in enumerate(fields()) if key=='amount')
        bridge.state['column_grid'][at][col]=200
    if fault=='lost':
        invoke=bridge.restore_registration
        def lost(*args):invoke(*args);raise TimeoutError('Synthetic lost response')
        bridge.restore_registration=lost
    if fault=='old_receiver':
        read_status=bridge.status
        def old_status():
            value=read_status();value.pop('source_identity');return value
        bridge.status=old_status
    if fault=='disabled_receiver':
        config=json.loads(bridge.state['properties']['RECEIPT_REVIEW_CONFIG_JSON']);config['enabled']=False
        bridge.state['properties']['RECEIPT_REVIEW_CONFIG_JSON']=json.dumps(config)
        record['observations']=observe()
    def guard():restoration.require(fault!='writer')
    result=restoration.operate(native,record,guard=guard,observe=observe,inspect=inspect,port=bridge,apply=True)
    assert result['registrations']==1 and result['financial_write_count']==0
    assert {k:v for k,v in native.value.items() if k not in {identity.KEY,restoration.HISTORY}}=={k:v for k,v in before.items() if k not in {identity.KEY,restoration.HISTORY}}
    assert bridge.registration_status(rid)['target_request_count']==1
    if numeric:
        assert json.dumps(native.value['legacy_numeric_evidence'],sort_keys=True)==json.dumps(before['legacy_numeric_evidence'],sort_keys=True)
    bridge.restoration_record=record;bridge.restoration_result=result
    with pytest.raises(StateError):restoration.operate(native,record,guard=lambda:None,observe=observe,inspect=inspect,port=bridge,apply=True)


def test_safe_noncontent_version_admits_same_source_without_authority_and_pins_execution():
    from test_receipt_shared_sources import fixture
    service,plan,source,ref,owner,sa,_=fixture()
    logical=service.verify(ref,source)['source'];old=plan['bindings'][0]['metadata'];record=baseline(logical,old)
    root={identity.KEY:{digest(logical):record}}
    service.read_identity_root=lambda:root
    current=deepcopy(record['owner']);current['version']=str(int(current['version'])+1)
    owner.side_effect=lambda _:deepcopy(current);sa.side_effect=lambda _:deepcopy(current)
    result=service.verify(ref,source)
    assert result['source']==logical and result['observation']['owner']['version']==current['version']
    assert result['financial_authority'] is result['ai_authority'] is result['source_action_authority'] is False
    current['version']=str(int(current['version'])+1)
    with pytest.raises(StateError):service.verify(ref,source)


@pytest.mark.parametrize('fault',['hash','revision','size','owner','folder','permissions','expiry','inheritance','unknown_attribute','private_property','public_property','public','missing','race','rollback'])
def test_content_security_missing_baseline_and_concurrency_refuse_in_both_validators(fault):
    from test_receipt_shared_sources import fixture
    service,plan,source,ref,_,_,_=fixture();logical=service.verify(ref,source)['source'];old=plan['bindings'][0]['metadata']
    record=baseline(logical,old);changed=deepcopy(record['owner']);second=None
    if fault=='hash':changed['sha256Checksum']='b'*64
    if fault=='revision':changed['headRevisionId']='different-content-revision'
    if fault=='size':changed['size']='124'
    if fault=='owner':changed['owners'][0]['emailAddress']='other@synthetic.invalid'
    if fault=='folder':changed['parents']=['different-synthetic-folder']
    if fault=='permissions':changed['permissions'][0]['role']='reader'
    if fault=='expiry':changed['permissions'][0]['expirationTime']='2026-12-31T00:00:00Z'
    if fault=='inheritance':changed['inheritedPermissionsDisabled']=True
    if fault=='unknown_attribute':changed['permissions'][0]['new_security_attribute']='unknown'
    if fault=='private_property':changed['appProperties']={'state':'changed'}
    if fault=='public_property':changed['properties']={'privacy':'changed'}
    if fault=='public':changed['permissions'].append(dict(type='anyone',role='reader'))
    if fault=='missing':changed.pop('headRevisionId')
    if fault=='rollback':changed['version']='1'
    if fault=='race':second=deepcopy(changed);second['version']=str(int(changed['version'])+1)
    values=[changed,second or deepcopy(changed)]
    with pytest.raises(StateError):identity.verify_reader(record,values,'owner')
    reply=script([dict(action='identity_verify',record=record,metadata=values)])
    assert reply['writes']==0
    if fault=='private_property':assert not reply['errors'] and 'appProperties' not in reply['outputs'][0]['metadata']
    else:assert reply['errors']


def test_missing_adoption_cannot_be_inferred_from_equal_hash_or_current_revision():
    from test_receipt_shared_sources import fixture
    service,_,source,ref,owner,sa,_=fixture();current=deepcopy(owner.side_effect(source['source_id']));current['version']='18'
    current['headRevisionId']='synthetic-revision'
    owner.side_effect=lambda _:deepcopy(current);sa.side_effect=lambda _:deepcopy(current)
    with pytest.raises(StateError):service.verify(ref,source)


@pytest.mark.parametrize('preview',[False,True])
@pytest.mark.parametrize('storage',[False,True,'separate'])
@pytest.mark.parametrize('numeric',[False,True])
def test_recovery_reaches_existing_validator_writer_readback_and_same_case_result(monkeypatch,preview,storage,numeric):
    from test_receipt_pdf_posting import financial_args
    from app import receipt_pdf_posting as posting
    values,args=financial_args(monkeypatch,2,recovery='separate' if storage=='separate' else 'storage' if storage else True,numeric=numeric)
    runtime,bridge,entry,service,db,accounting,ai,parent,bundle,scope=values
    from app import receipt_source_operation as operation
    record=bridge.restoration_record
    config=dict(review_source_binding_installation=restoration.packed(record),
                review_shared_sources=json.loads(bridge.state['properties']['RECEIPT_REVIEW_SHARED_SOURCES_JSON']))
    env=dict(GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(config),GITHUB_EVENT_NAME='workflow_dispatch',MANUAL_SCOPE='drive_receipts',MANUAL_MODE='apply')
    assert restoration.from_config(config['review_source_binding_installation'])==record
    assert operation.selected_configuration(env)['mode']=='restore'
    assert operation.selected_configuration(dict(env,GITHUB_EVENT_NAME='schedule')) is None
    from app.receipt_pdf_posting import configuration as financial_configuration
    with pytest.raises(StateError):financial_configuration(dict(env,GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(dict(config,review_pdf_posting=posting.pack_plan(scope)))))
    assert bridge.restoration_result['financial_write_count']==0 and not db.writes
    if preview:
        from app.receipt_hosted_writer import ReviewOnlyReceiptAuthority
        parent.complete('receipts',dict(written=0),0)
        env=dict(args['authority'].env,MANUAL_MODE='preview',RECEIPT_REVIEW_ONLY_PARENT_SHA256=sha256(parent.payload).hexdigest())
        env['GOOGLE_RECEIPT_OWNER_TOKEN_JSON']=json.dumps(dict(review_pdf_posting=posting.pack_plan(scope)))
        env.pop('RECEIPT_PARENT_ATTEMPT');args.update(authority=ReviewOnlyReceiptAuthority(env,parent),apply=False)
        before=deepcopy((runtime.owner.store.value,service.store.load(),db.data,parent.value,bridge.state))
        assert posting.post(runtime,scope,**args)['written']==0
        assert (runtime.owner.store.value,service.store.load(),db.data,parent.value,bridge.state)==before
        return
    assert posting.post(runtime,scope,**args)['written']==1
    assert len(db.data['支出明細'])==2 and len(db.writes)==3
    assert bridge.read(entry['request_id'])['row'][7]=='記帳済み'
    assert not runtime.owner.read()['financial_write_enabled'] and ai.analyze_receipt.call_count==0
    calls=len(db.writes)
    with pytest.raises(StateError):posting.post(runtime,scope,**args)
    assert len(db.writes)==calls


@pytest.mark.parametrize('fault',['lost','late','input','writer','source_after_reservation','wrong_root','old_receiver','disabled_receiver','receiver_digest','missing_receiver_digest'])
def test_recovery_unknown_or_late_effect_never_retries_or_posts(monkeypatch,fault):
    from test_shared_original_script_boundary import rig
    from test_receipt_column_layout import ColumnScriptReview
    from app.receipt_purpose_owner import make_pdf_case
    runtime,transport,ai,old,accounting,args,parent,service,_,db,meta,flags=rig(monkeypatch,'pdf_accounting',item_count=1,classification='normal')
    service.read_categories=db.categories;uid=next(uid for p in service.store.load()['pages'].values() for uid in p['units'])
    entry=make_pdf_case(service,'pdf_accounting',uid);bridge=ColumnScriptReview();bridge.state['config']=old.state['config']
    bridge.bootstrap_transport=transport;bridge.flags=flags
    config=json.loads(bridge.state['properties']['RECEIPT_REVIEW_CONFIG_JSON']);config.update(old.state['config'])
    bridge.state['properties']['RECEIPT_REVIEW_CONFIG_JSON']=json.dumps(config)
    bridge.state['properties']['RECEIPT_REVIEW_SHARED_SOURCES_JSON']=old.state['properties']['RECEIPT_REVIEW_SHARED_SOURCES_JSON']
    runtime.review=bridge;runtime.stage_native(entry)
    with pytest.raises((StateError,TimeoutError)):
        recover_fixture(runtime,bridge,entry,service,metadata=meta,flags=flags,
                        register=lambda:bridge.register_case(entry,dict(action='原本と全商品を確認',amount=100)),fault=fault)
    assert not db.writes and ai.analyze_receipt.call_count==0
    if fault in {'old_receiver','disabled_receiver','receiver_digest','missing_receiver_digest'}:assert restoration.HISTORY not in runtime.owner.store.value
    from app.receipt_hosted import ReceiptOwner
    if fault in {'lost','input','source_after_reservation','wrong_root'}:
        assert bridge.registration_status(entry['request_id'])['target_request_count']==int(fault=='lost')
        with pytest.raises(StateError,match='unknown_no_retry'):ReceiptOwner(runtime.owner.store)
        calls=len(bridge.calls)
        with pytest.raises(StateError):restoration.operate(runtime.owner.store,bridge.restoration_record,guard=lambda:None,
            observe=lambda:pytest.fail('unknown cannot observe then resend'),inspect=lambda:None,port=bridge,apply=True)
        assert len(bridge.calls)==calls


def test_new_ordinary_receipt_captures_complete_baseline_in_same_existing_reservation(monkeypatch):
    from test_receipt_hosted import setup,RAW,SID
    runtime,transport,ai,port,writer,gate,args=setup(monkeypatch,mismatch=True)
    calls=[]
    def capture(source):
        calls.append(source)
        owner=runtime.owner.store.value['manifest'].get('owner_email','owner@synthetic.invalid')
        m=dict(id=source['source_id'],version=source['version'],mimeType=source['mime_type'],size=str(len(RAW)),
            sha256Checksum=source['sha256'],parents=['synthetic-inbox-folder'],owners=[dict(emailAddress=owner)],
            permissions=[dict(type='user',emailAddress=owner,role='owner'),dict(type='user',emailAddress='sa@synthetic.invalid',role='writer')],
            trashed=False,headRevisionId='initial-synthetic-revision')
        for p in m['permissions']:p['id']='synthetic-'+digest(p['emailAddress'])[:20]
        return identity.initial_capture(source,[m,deepcopy(m)],[deepcopy(m),deepcopy(m)])
    runtime.identity_observer=capture
    assert runtime.process_bytes(RAW,'image/png',SID)['status']=='needs_review'
    source=runtime.owner.read()['records'][SID]['source'];saved=identity.lookup(runtime.owner.store.value,source)
    assert saved['source']==source and saved['owner']['version']==source['version'] and len(calls)==1
    assert identity.KEY not in runtime.owner.store.value  # Stored in compressed hosted records, not growing a parallel Root list.
    reply=script([dict(action='identity_record',root=runtime.owner.store.value,source=source)])
    assert not reply['errors'] and reply['outputs']==[saved]
    assert runtime.process_bytes(RAW,'image/png',SID)['status']=='needs_review' and len(calls)==1


def test_error_status_never_echoes_injected_private_exception_or_property():
    from test_receipt_column_layout import ordinary
    from app.receipt_review_cases import make_row
    entry=ordinary(1)
    reply=script([dict(action='intake',entry=entry,row=make_row(entry)),
                  dict(action='registration_status',request_id=entry['request_id'],verify_source=False)],
        properties={'RECEIPT_REVIEW_REGISTRATION_FAILURE:'+entry['request_id']:json.dumps(dict(stage='secret-value',code='private-payload',at='2026-01-01T00:00:00.000Z'))})
    assert not reply['errors'] and 'registration_failure' not in reply['outputs'][-1]


def test_each_client_checks_its_own_private_properties_without_cross_client_substitution():
    from test_receipt_shared_sources import fixture
    service,plan,source,ref,_,_,_=fixture();logical=service.verify(ref,source)['source'];record=baseline(logical,plan['bindings'][0]['metadata'])
    record['owner']['appProperties']={'private':'owner'};record['service_account']['appProperties']={'private':'service-account'}
    record['digest']=digest({k:v for k,v in record.items() if k!='digest'})
    identity.verify(record,[record['owner']]*2,[record['service_account']]*2)
    with pytest.raises(StateError):identity.verify_reader(record,[record['service_account']]*2,'owner')
    receiver=deepcopy(record['owner']);receiver['appProperties']={'private':'third ScriptApp client'}
    reply=script([dict(action='identity_verify',record=record,metadata=[receiver,receiver])])
    assert not reply['errors'] and 'appProperties' not in reply['outputs'][0]['metadata']


def test_independent_catalog_comparison_allows_only_the_one_target_request_addition():
    old=dict(valueRanges=[dict(values=[['unchanged cases']]),dict(values=[['header'],['old-request','unchanged history']])])
    after=deepcopy(old);after['valueRanges'][1]['values'].append(['target-request','new frozen snapshot'])
    assert restoration.catalog_observation(old,'target-request')==restoration.catalog_observation(after,'target-request')
    after['valueRanges'][1]['values'][1][1]='unrelated history changed'
    assert restoration.catalog_observation(old,'target-request')!=restoration.catalog_observation(after,'target-request')
    after['valueRanges'][1]['values'].append(['target-request','duplicate'])
    with pytest.raises(StateError):restoration.catalog_observation(after,'target-request')


@pytest.mark.parametrize('attribute,value',[('pendingOwner',True),('expirationTime','2026-12-31T00:00:00Z')])
def test_initial_baseline_never_adopts_pending_owner_or_expiring_access(attribute,value):
    from test_receipt_shared_sources import fixture
    service,plan,source,ref,_,_,_=fixture();logical=service.verify(ref,source)['source'];logical['classification']='normal'
    current=baseline(dict(logical,classification='unknown'),plan['bindings'][0]['metadata'])['owner']
    current['permissions'][0][attribute]=value
    with pytest.raises(StateError):identity.initial_capture(logical,[current]*2,[current]*2)
