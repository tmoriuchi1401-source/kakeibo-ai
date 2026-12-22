"""Real existing ScriptLock/UI/claim + backend, with synthetic fixed metadata."""
from copy import deepcopy
from types import SimpleNamespace
import json

import pytest

from app import receipt_shared_sources as shared
from app import receipt_review_purposes as purposes
from app.receipt_pdf_review import PDFReviews
from app.receipt_purpose_owner import NativePurposeServices,make_pdf_case
from app.receipt_reimport_production import digest as manifest_digest
from app.page_receipt_model import digest
from app.drive_run_state import StateError
from test_receipt_pdf_review import setup_pdf,PDF_RAW
from test_receipt_shared_sources import fixture,ACTOR,SA,OWNER
from test_receipt_purpose_owner import register
from test_receipt_hosted import restored


def owned_rig(monkeypatch,kind):
    from app.receipt_confirmation import ReceiptConfirmation,review_id
    from app.receipt_intake_review import IntakeReviews
    from test_receipt_purpose_owner import rig as native_rig
    runtime,transport,ai,port,accounting,args,parent,_,medical,_=native_rig(monkeypatch,'medical')
    value=deepcopy(runtime.owner.store.value);value['manifest']['owner_email']=ACTOR
    key=next(iter(value['confirmation_items']));item=value['confirmation_items'][key]
    if kind=='intake':
        value['confirmation_items'].pop(key);item.update(kind='intake',inputs=['']*7+['一般の買物'],gate={'classification':'unknown'})
        key=review_id('intake',item['source']);value['confirmation_items'][key]=item
    runtime.owner.store.expected_digest=manifest_digest(value['manifest']);runtime.owner.store.save(value)
    transport.binding=SimpleNamespace(file_id='existing-owned-synthetic-native')
    _,plan,_,_,_,_,_=fixture()
    owned=[]
    for i in range(4):
        source=item['source'] if i==0 else dict(source_id='owned-synthetic-source-'+str(i),sha256=str(i)*64,version='1',mime_type='application/pdf')
        metadata=dict(id=source['source_id'],sha256Checksum=source['sha256'],mimeType=source['mime_type'],version='17',
            parents=['historical-owned-original-folder'],trashed=False,size='123',owners=[dict(emailAddress=ACTOR)],
            permissions=[dict(type='user',emailAddress=ACTOR,role='owner'),dict(type='user',emailAddress=SA,role='writer')])
        owned.append(dict(metadata=shared.metadata(metadata),evidence_digest='e'*64,native_refs=[dict(namespace='receipt_confirmation',
            key=key if i==0 else 'existing-owned-key-'+str(i),snapshot_digest=digest(item) if i==0 else str(i)*64,source_digest=digest(source))]))
    plan['owned_bindings']=owned;plan.pop('digest');plan['digest']=digest(plan)
    value=deepcopy(runtime.owner.store.value);value[shared.KEY]=plan;runtime.owner.store.save(value)
    def metadata(sid):return deepcopy(next(b['metadata'] for b in shared.all_bindings(plan) if b['metadata']['id']==sid))
    bindings=shared.SharedSourceBindings(read_installed=lambda:json.loads(transport.read())[shared.KEY],expected_digest=plan['digest'],
        actor_email=ACTOR,service_account_email=SA,read_identities=lambda:dict(actor_email=ACTOR,service_account_email=SA),
        owner_metadata=metadata,sa_metadata=metadata,native_file_id=transport.binding.file_id)
    def forbidden(*_):pytest.fail('fixed historical source must not fall back to inbox or original-byte reader')
    service=ReceiptConfirmation(runtime.owner.store,medical.db,forbidden)
    if kind=='medical':
        entry=purposes.make_medical_case(service,key,source_binding=bindings)
        services=NativePurposeServices(medical=service,sources=bindings)
    else:
        intake=IntakeReviews(service,shared_sources=bindings);entry=intake.make_case(key)
        services=NativePurposeServices(intake=intake)
    runtime.purpose_services=services;args['purpose_services']=services
    port.state['config']={'owner_email':ACTOR,'folder_id':'different-current-inbox-folder'}
    port.state.setdefault('properties',{})['RECEIPT_REVIEW_SHARED_SOURCES_JSON']=json.dumps(dict(schema=shared.KEY,native_file_id=transport.binding.file_id,digest=plan['digest']))
    port.bootstrap_transport=transport;original_call=port.call
    flags=dict(drive_metadata_by_id={b['metadata']['id']:deepcopy(b['metadata']) for b in shared.all_bindings(plan)})
    def call(command):
        port.state.update(deepcopy(flags))
        try:return original_call(command)
        finally:port.state.update(deepcopy(flags))
    port.call=call
    port.bound_source_flags=flags
    return runtime,transport,ai,port,accounting,args,parent,service,entry,key,bindings


def rig(monkeypatch,kind='pdf_metadata',item_count=None,classification='unknown',unsigned_prepared=False):
    runtime,transport,ai,port,accounting,args,parent,old,original,db,meta=setup_pdf(monkeypatch,kind,item_count=item_count,classification=classification)
    if unsigned_prepared:
        from app import receipt_item_review as native_items
        from app.pdf_intake_runner import PageIntake
        assert kind=='pdf_accounting'and classification=='normal'
        key,record=next((k,r)for k,r in old.store.load()['pages'].items()if r['units']);uid=next(iter(record['units']))
        unit=record['units'][uid];current=native_items.fields(unit['candidate']['record'])
        current.update(action='記帳する',amount=item_count*100+50,memo='Preserved unsigned input')
        current['items'][0].update(name='Corrected original product',amount=150,quantity=2)
        frozen=native_items.snapshot(native_items.card(unit['candidate']['record'],categories=db.categories()),current)
        denied=lambda *_:pytest.fail('no AI or issuer in input preparation')
        runner=PageIntake(old.store,lambda _:PDF_RAW,db,SimpleNamespace(verify=denied),denied)
        assert runner.prepare_manual(key,uid,frozen)['status']=='awaiting_authenticated_confirmation'
        state=old.store.load();state['pages'][key]['units'][uid]['candidate']['ui_projected']=True
        state['generation']+=1;old.store.save(state)
        original=make_pdf_case(old,kind,uid)
    metadata=deepcopy(meta);metadata['owners']=[dict(emailAddress=OWNER)]
    metadata['permissions']=[dict(type='user',emailAddress=mail,role=role) for mail,role in ((OWNER,'owner'),(ACTOR,'writer'),(SA,'writer'))]
    native=runtime.owner.store;value=deepcopy(native.value);value['manifest']['owner_email']=ACTOR
    native.expected_digest=manifest_digest(value['manifest']);native.save(value)
    transport.binding=SimpleNamespace(file_id='existing-synthetic-native-file')
    observed=json.loads(original['native_snapshot_json']);source=observed['source'] if kind=='pdf_structure' else observed['page']['source']
    _,plan,_,_,owner_reader,sa_reader,identities=fixture(native_source=source,native_ref=original['native_ref'],observed=metadata)
    value=deepcopy(native.value);value[shared.KEY]=plan;native.save(value)
    bindings=shared.SharedSourceBindings(read_installed=lambda:json.loads(transport.read())[shared.KEY],expected_digest=plan['digest'],
        actor_email=ACTOR,service_account_email=SA,read_identities=identities,owner_metadata=owner_reader,sa_metadata=sa_reader,
        native_file_id=transport.binding.file_id)
    config=deepcopy(old.config);config['owner_digest']=digest(ACTOR)
    service=PDFReviews(old.store,lambda _:deepcopy(metadata),config,shared_sources=bindings)
    entry=make_pdf_case(service,kind,original['native_ref']['key'])
    services=NativePurposeServices(pdf=service);runtime.purpose_services=services;args['purpose_services']=services
    port.state['config']['owner_email']=ACTOR
    port.state.setdefault('properties',{})['RECEIPT_REVIEW_SHARED_SOURCES_JSON']=json.dumps(dict(schema=shared.KEY,native_file_id=transport.binding.file_id,digest=plan['digest']))
    port.bootstrap_transport=transport;original_call=port.call
    flags=dict(drive_metadata_by_id={metadata['id']:metadata})
    def call(command):
        port.state.update(deepcopy(flags))
        try:return original_call(command)
        finally:port.state.update(deepcopy(flags))
    port.call=call
    return runtime,transport,ai,port,accounting,args,parent,service,entry,db,metadata,flags


@pytest.mark.parametrize('kind,inputs',[('pdf_metadata',dict(action='種類を確認',kind='医療')),
    ('pdf_metadata',dict(action='種類を確認',kind='一般（非医療）')),('pdf_structure',dict(partition='[[1,2],[3]]'))])
def test_same_existing_registration_and_backend_validate_shared_source_without_bytes_ai_or_financial_write(monkeypatch,kind,inputs):
    runtime,transport,ai,port,accounting,args,parent,service,entry,db,_,_=rig(monkeypatch,kind)
    before=deepcopy((service.store.load(),db.data,accounting.rows,parent.value))
    status=port.status();assert status['shared_source_binding_digest']==service.shared_sources.expected_digest
    assert status['shared_source_native_file_id']==transport.binding.file_id
    runtime.stage_native(entry);rid=register(port,entry,inputs)
    result=restored(runtime,transport,args).register(rid)
    assert result['state']=='検証済み・未記帳' and result['financial_write_count']==0
    assert json.loads(port.read(rid)['row'][8])==result
    assert port.call(dict(action='registration_status',request_id=rid,verify_source=True))['source_verified'] is True
    assert (service.store.load(),db.data,accounting.rows,parent.value)==before
    assert not db.writes and accounting.calls==ai.analyze_receipt.call_count==0 and port.calls.count('claim')==1
    with pytest.raises(StateError):restored(runtime,transport,args).register(rid)


@pytest.mark.parametrize('change',['digest','native_pointer','missing_plan','metadata_owner','metadata_acl','metadata_version','metadata_hash'])
@pytest.mark.parametrize('unsigned_prepared',[False,True])
def test_binding_or_original_drift_is_denied_before_native_intake_or_registration(monkeypatch,change,unsigned_prepared):
    runtime,transport,_,port,accounting,_,_,service,entry,db,meta,flags=rig(monkeypatch,
        'pdf_accounting'if unsigned_prepared else'pdf_metadata',item_count=2 if unsigned_prepared else None,
        classification='normal'if unsigned_prepared else'unknown',unsigned_prepared=unsigned_prepared)
    if unsigned_prepared:
        service.read_categories=db.categories
        entry=make_pdf_case(service,'pdf_accounting',entry['native_ref']['key'])
    if change in {'digest','native_pointer'}:
        cfg=json.loads(port.state['properties']['RECEIPT_REVIEW_SHARED_SOURCES_JSON'])
        cfg['digest' if change=='digest' else 'native_file_id']='0'*64 if change=='digest' else 'different-native-file'
        port.state['properties']['RECEIPT_REVIEW_SHARED_SOURCES_JSON']=json.dumps(cfg)
    if change=='missing_plan':
        value=deepcopy(runtime.owner.store.value);value.pop(shared.KEY);runtime.owner.store.save(value)
    if change=='metadata_owner':meta['owners'][0]['emailAddress']='unapproved@synthetic.invalid'
    if change=='metadata_acl':meta['permissions'].append(dict(type='anyone',role='reader'))
    if change=='metadata_version':meta['version']='18'
    if change=='metadata_hash':meta['sha256Checksum']='0'*64
    if change.startswith('metadata_'):flags['drive_metadata_by_id'][meta['id']]=deepcopy(meta)
    before=deepcopy(runtime.owner.store.value)
    with pytest.raises((StateError,KeyError)):runtime.stage_native(entry)
    assert runtime.owner.store.value==before and port.calls.count('intake')==0
    assert not db.writes and accounting.calls==0


@pytest.mark.parametrize('fault',['missing','key','unit_digest','page'])
def test_prepared_presentation_cannot_rebind_a_different_native_predecessor(monkeypatch,fault):
    from app.receipt_pdf_prepared_items import source_ref
    runtime,_,_,_,accounting,_,_,service,old,db,_,_=rig(monkeypatch,'pdf_accounting',item_count=2,
        classification='normal',unsigned_prepared=True)
    service.read_categories=db.categories;entry=make_pdf_case(service,'pdf_accounting',old['native_ref']['key'])
    observed=json.loads(entry['native_snapshot_json']);reference=deepcopy(entry['native_ref'])
    assert source_ref(reference,observed)==old['native_ref']
    before=deepcopy((runtime.owner.store.value,service.store.load(),db.data))
    if fault=='missing':observed.pop('source_predecessor')
    elif fault=='key':reference['key']='different-native-unit'
    elif fault=='unit_digest':
        observed['unit_digest']=observed['source_predecessor']['unit_digest']=observed['items_view']['unit_digest']='0'*64
    else:
        observed['page']['page_number']=observed['source_predecessor']['page']['page_number']=1
    reference['snapshot_digest']=digest(observed)
    with pytest.raises(StateError):
        translated=source_ref(reference,observed)
        service.shared_sources.verify(translated,observed['page']['source'])
    assert (runtime.owner.store.value,service.store.load(),db.data)==before and not db.writes and accounting.calls==0


def test_shared_source_owner_does_not_become_an_authorized_sheet_editor(monkeypatch):
    runtime,_,_,port,accounting,_,_,_,entry,db,_,flags=rig(monkeypatch)
    runtime.stage_native(entry);flags['editor_override']=OWNER
    with pytest.raises(StateError,match='editor_unverified'):register(port,entry,dict(action='種類を確認',kind='医療'))
    assert len(port.state['requests'])==1 and not db.writes and accounting.calls==0


def test_fixed_shared_intake_uses_existing_metadata_request_and_preserves_old_native_answer(monkeypatch):
    from app.receipt_confirmation import ReceiptConfirmation,review_id
    from app.receipt_intake_review import IntakeReviews
    runtime,transport,ai,port,accounting,args,parent,pdf,old_entry,db,_,_=rig(monkeypatch)
    source=json.loads(old_entry['native_snapshot_json'])['page']['source']
    original=dict(source_id=source['source_file_id'],version='1',sha256=source['source_content_hash'],mime_type='application/pdf')
    key=review_id('intake',original)
    item=dict(kind='intake',source=original,folder_id='old-synthetic-folder',status='waiting',reason='old retained reason',
        inputs=['']*7+['一般の買物'],gate=dict(classification='unknown',reason='insufficient_evidence',extraction='unknown'))
    value=deepcopy(runtime.owner.store.value);value.setdefault('confirmation_items',{})[key]=item
    plan=value[shared.KEY];ref=dict(namespace='receipt_confirmation',key=key,snapshot_digest=digest(item),source_digest=digest(original))
    binding=next(b for b in plan['bindings'] if b['metadata']['id']==original['source_id']);binding['native_refs']=[ref]
    plan.pop('digest');plan['digest']=digest(plan);runtime.owner.store.save(value)
    before=deepcopy(item)
    previous=pdf.shared_sources
    bindings=shared.SharedSourceBindings(read_installed=lambda:json.loads(transport.read())[shared.KEY],expected_digest=plan['digest'],
        actor_email=ACTOR,service_account_email=SA,read_identities=previous.read_identities,
        owner_metadata=previous.owner_metadata,sa_metadata=previous.sa_metadata,native_file_id=transport.binding.file_id)
    service=IntakeReviews(ReceiptConfirmation(runtime.owner.store,db,lambda *_:pytest.fail('ordinary-owner fallback forbidden')),shared_sources=bindings)
    entry=service.make_case(key);assert entry['source']['version']!='1'
    services=NativePurposeServices(intake=service);runtime.purpose_services=services;args['purpose_services']=services
    port.state['properties']['RECEIPT_REVIEW_SHARED_SOURCES_JSON']=json.dumps(dict(schema=shared.KEY,native_file_id=transport.binding.file_id,digest=plan['digest']))
    runtime.stage_native(entry);rid=register(port,entry,dict(action='種類を確認',kind='医療'))
    result=restored(runtime,transport,args).register(rid)
    assert result['state']=='検証済み・未記帳' and result['financial_write_count']==0
    assert service.observe(key)==before and json.loads(port.read(rid)['row'][8])==result
    assert port.call(dict(action='registration_status',request_id=rid,verify_source=True))['source_verified'] is True
    assert ai.analyze_receipt.call_count==accounting.calls==0 and not db.writes


def test_real_binding_opener_can_observe_its_inflight_request_without_reopening_mutation_owner(monkeypatch):
    from unittest.mock import Mock
    from app.receipt_hosted import ReceiptOwner
    runtime,transport,_,port,_,_,_,pdf,entry,_,metadata,_=rig(monkeypatch)
    runtime.stage_native(entry)
    value=deepcopy(runtime.owner.store.value);value['receipt_hosted_v1']['requests'][entry['request_id']].update(state='started',phase='registration')
    runtime.owner.store.save(value)
    before=transport.read()
    # The normal mutation owner's replay/UNKNOWN fence MUST still reject it.
    with pytest.raises(StateError,match='unknown_no_retry'):ReceiptOwner(runtime.owner.store)
    native=runtime.owner.store;settings=SimpleNamespace(spreadsheet_id=native.spreadsheet_id)
    monkeypatch.setattr('app.receipt_confirmation_production.open_context',lambda *_:(settings,native,None,None))
    monkeypatch.setattr('app.receipt_purpose_owner.review_source_folder',lambda *_:'synthetic-bound-folder')
    session=Mock()
    def reply(url,**_):
        value={'user':{'emailAddress':ACTOR}} if url.endswith('/about') else deepcopy(metadata)
        return SimpleNamespace(status_code=200,json=lambda:value)
    session.get.side_effect=reply
    monkeypatch.setattr('app.receipt_hosted_review._open_port',lambda *_:(SimpleNamespace(session=session),{}))
    reader=Mock();reader.about.return_value.get.return_value.execute.return_value={'user':{'emailAddress':SA}}
    reader.files.return_value.get.return_value.execute.side_effect=lambda **_:deepcopy(metadata)
    monkeypatch.setattr('app.google_clients.read_only_drive_service',lambda:reader)
    env={'GOOGLE_RECEIPT_OWNER_TOKEN_JSON':json.dumps({'review_shared_sources':dict(schema=shared.KEY,native_file_id=transport.binding.file_id,digest=pdf.shared_sources.expected_digest)})}
    opened=shared.open_existing(env,settings)
    observed=json.loads(entry['native_snapshot_json'])['page']['source']
    proof=opened.verify(entry['native_ref'],observed)
    assert proof['financial_authority'] is proof['ai_authority'] is False
    assert transport.read()==before
    with pytest.raises(StateError,match='unknown_no_retry'):ReceiptOwner(native)


@pytest.mark.parametrize('kind',['medical','intake'])
def test_owned_historical_folder_and_version_are_exactly_bound_without_changing_original_or_native_identity(monkeypatch,kind):
    runtime,transport,ai,port,accounting,args,parent,service,entry,key,bindings=owned_rig(monkeypatch,kind)
    before=deepcopy((service.items,service.db.rows,parent.value))
    assert entry['source']['version']=='17' and service.items[key]['source']['version']=='1'
    assert entry['native_ref']['key']==key and entry['source']['classification']==('medical' if kind=='medical' else 'unknown')
    runtime.stage_native(entry)
    values=(dict(date='2026-01-02',merchant='Synthetic manual clinic',amount=100,category='医療・保険｜病院',payment='現金') if kind=='medical'
        else dict(action='種類を確認',kind='医療'))
    rid=register(port,entry,values);result=restored(runtime,transport,args).register(rid)
    assert result['state']=='検証済み・未記帳' and result['financial_write_count']==0
    assert port.call(dict(action='registration_status',request_id=rid,verify_source=True))['source_verified']
    assert (service.items,service.db.rows,parent.value)==before
    assert ai.analyze_receipt.call_count==accounting.calls==0 and not service.db.writes


@pytest.mark.parametrize('change',['owned_count','owner','namespace','duplicate'])
def test_owned_history_binding_never_becomes_general_owner_or_folder_admission(monkeypatch,change):
    runtime,_,_,port,_,_,_,_,entry,_,_=owned_rig(monkeypatch,'medical')
    value=deepcopy(runtime.owner.store.value);plan=value[shared.KEY]
    if change=='owned_count':plan['owned_bindings'].pop()
    if change=='owner':plan['owned_bindings'][0]['metadata']['owners']=[dict(emailAddress=OWNER)]
    if change=='namespace':plan['owned_bindings'][0]['native_refs'][0]['namespace']='pdf_registry'
    if change=='duplicate':plan['owned_bindings'][1]=deepcopy(plan['owned_bindings'][0])
    plan.pop('digest');plan['digest']=digest(plan);runtime.owner.store.save(value)
    before=deepcopy(runtime.owner.store.value)
    with pytest.raises(StateError):runtime.stage_native(entry)
    assert runtime.owner.store.value==before and port.calls.count('intake')==0


def test_script_rechecks_owned_source_before_ui_write_and_unknown_is_never_replayed(monkeypatch):
    runtime,transport,ai,port,accounting,args,parent,service,entry,key,_=owned_rig(monkeypatch,'medical')
    before=deepcopy((service.items,service.db.rows,parent.value));status=port.status
    def drift_after_capability_check():
        result=status();port.bound_source_flags['drive_metadata_by_id'][entry['source']['source_id']]['version']='999';return result
    port.status=drift_after_capability_check
    with pytest.raises(StateError):runtime.stage_native(entry)
    assert len(port.state['cases'])==1 and port.calls.count('intake')==1  # Header only; no appended case.
    assert runtime.owner.store.value['receipt_hosted_v1']['requests'][entry['request_id']]['state']=='started'
    with pytest.raises(StateError,match='unknown_no_retry'):restored(runtime,transport,args)
    assert (service.items,service.db.rows,parent.value)==before and ai.analyze_receipt.call_count==accounting.calls==0
