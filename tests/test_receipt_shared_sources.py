"""Fixed native bindings, existing two identities, metadata-only synthetic IO."""
from copy import deepcopy
from unittest.mock import Mock

import pytest

from app import receipt_shared_sources as s
from app.page_receipt_model import digest
from app.drive_run_state import StateError

ACTOR='reviewer@synthetic.invalid';SA='accounting@synthetic.iam.gserviceaccount.com';OWNER='family@synthetic.invalid'


def fixture(*,native_source=None,native_ref=None,observed=None):
    source=native_source or dict(source_id='synthetic-source-0',version='2',sha256='a'*64,mime_type='application/pdf',classification='unknown')
    ref=native_ref or dict(namespace='receipt_confirmation',key='existing-native-key',snapshot_digest=digest(dict(source=source)))
    def metadata(i):
        return dict(id='synthetic-source-'+str(i),version='17',mimeType='application/pdf',parents=['synthetic-original-folder'],
            trashed=False,size='123',sha256Checksum=str(i+1)*64,owners=[dict(emailAddress=OWNER)],permissions=[
                dict(type='user',emailAddress=OWNER,role='owner'),dict(type='user',emailAddress=ACTOR,role='writer'),dict(type='user',emailAddress=SA,role='writer')])
    first=deepcopy(observed or metadata(0));first['id']=source.get('source_id',source.get('source_file_id'))
    first['sha256Checksum']=source.get('sha256',source.get('source_content_hash'));first=s.metadata(first)
    binding=dict(metadata=first,native_refs=[dict(**ref,source_digest=digest(source))],evidence_digest='f'*64)
    bindings=[binding]+[dict(metadata=s.metadata(metadata(i)),native_refs=[dict(namespace='pdf_registry',key='existing-'+str(i),snapshot_digest=str(i)*64,source_digest=str(i)*64)],evidence_digest='f'*64) for i in range(1,5)]
    plan=dict(schema=s.KEY,actor_email=ACTOR,service_account_email=SA,bindings=bindings);plan['digest']=digest(plan)
    state=deepcopy(plan);owner=Mock(side_effect=lambda sid:deepcopy(next(b['metadata'] for b in state['bindings'] if b['metadata']['id']==sid)))
    reader=Mock(side_effect=lambda sid:deepcopy(next(b['metadata'] for b in state['bindings'] if b['metadata']['id']==sid)))
    identities=Mock(return_value=dict(actor_email=ACTOR,service_account_email=SA))
    service=s.SharedSourceBindings(read_installed=lambda:deepcopy(state),expected_digest=plan['digest'],actor_email=ACTOR,service_account_email=SA,
        read_identities=identities,owner_metadata=owner,sa_metadata=reader)
    return service,state,source,ref,owner,reader,identities


def test_exact_original_native_and_existing_two_readers_return_no_authority_or_source_mutation():
    service,plan,source,ref,owner,reader,identities=fixture();before=deepcopy((plan,source,ref))
    answer=service.verify(ref,source)
    assert answer['source']['version']=='17' and source['version']=='2' # Explicit installed old/new reference; no silent mutation.
    assert answer['source']['classification']=='unknown'
    assert not any(answer[k] for k in ('financial_authority','ai_authority','source_action_authority'))
    assert owner.call_count==reader.call_count==2 and identities.call_count==1
    assert (plan,source,ref)==before


def test_fixed_foreign_source_cannot_enter_the_owned_legacy_medical_path():
    service,_,source,ref,owner,reader,_=fixture()
    with pytest.raises(StateError):service.verify_medical(ref,source)
    assert owner.call_count==reader.call_count==0


@pytest.mark.parametrize('change',['file','hash','native_key','snapshot','native_version','uninstalled'])
def test_unbound_file_or_native_snapshot_is_denied_before_any_provider_metadata_read(change):
    service,plan,source,ref,owner,reader,_=fixture()
    if change=='file':source['source_id']='arbitrary-other-shared-file'
    if change=='hash':source['sha256']='b'*64
    if change=='native_key':ref['key']='arbitrary-other-native'
    if change=='snapshot':ref['snapshot_digest']='b'*64
    if change=='native_version':source['version']='3'
    if change=='uninstalled':plan['digest']='0'*64
    with pytest.raises(StateError):service.verify(ref,source)
    assert owner.call_count==reader.call_count==0


@pytest.mark.parametrize('change',['owner','folder','version','hash','writer','sa_role','public','deleted','identity','race'])
def test_fresh_permission_source_or_identity_drift_fails_closed(change):
    service,_,source,ref,owner,reader,identities=fixture();value=deepcopy(owner.side_effect(source['source_id']))
    if change=='owner':value['owners'][0]['emailAddress']='other@synthetic.invalid'
    if change=='folder':value['parents']=['other-original-folder']
    if change=='version':value['version']='18'
    if change=='hash':value['sha256Checksum']='b'*64
    if change=='writer':value['permissions']=[p for p in value['permissions'] if p['emailAddress']!=ACTOR]
    if change=='sa_role':next(p for p in value['permissions'] if p['emailAddress']==SA)['role']='reader'
    if change=='public':value['permissions'].append(dict(type='anyone',role='reader'))
    if change=='deleted':value['permissions'][0]['deleted']=True
    if change=='identity':identities.return_value['actor_email']='other@synthetic.invalid'
    if change=='race':
        first=deepcopy(value);value['version']='18';owner.side_effect=[first,value]
    else:owner.side_effect=lambda _:deepcopy(value)
    with pytest.raises(StateError):service.verify(ref,source)


def test_known_medical_source_never_becomes_general_or_gains_ai_permission():
    source=dict(source_id='synthetic-source-0',version='2',sha256='a'*64,mime_type='application/pdf',classification='medical')
    service,_,_,ref,_,_,_=fixture(native_source=source)
    answer=service.verify(ref,source);assert answer['source']['classification']=='medical' and answer['ai_authority'] is False


@pytest.mark.parametrize('env',[{},dict(GOOGLE_RECEIPT_OWNER_TOKEN_JSON='{}')])
def test_absent_opt_in_does_not_open_native_store_or_any_google_client(monkeypatch,env):
    monkeypatch.setattr('app.receipt_confirmation_production.open_context',lambda *a:pytest.fail('ordinary owner path must remain unchanged'))
    assert s.open_existing(env,object()) is None


@pytest.mark.parametrize('value',[[],True,{},dict(schema=s.KEY,native_file_id='arbitrary-native-file',digest='wrong')])
def test_bad_pointer_cannot_open_or_grant_access_to_any_shared_original(monkeypatch,value):
    import json
    monkeypatch.setattr('app.receipt_confirmation_production.open_context',lambda *a:pytest.fail('invalid opt-in reached native opener'))
    with pytest.raises(StateError):s.open_existing(dict(GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(dict(review_shared_sources=value))),object())


@pytest.mark.parametrize('kind,inputs',[('pdf_metadata',dict(action='種類を確認',kind='医療')),('pdf_structure',dict(partition='[[1,2],[3]]'))])
def test_real_existing_pdf_validator_uses_fixed_shared_binding_without_changing_registry_or_items(monkeypatch,kind,inputs):
    from test_receipt_pdf_review import setup_pdf
    from app.receipt_purpose_owner import observe_pdf,make_pdf_case
    from app.receipt_pdf_review import PDFReviews
    from app import receipt_review_purposes as p
    runtime,_,ai,port,accounting,_,parent,old,entry,db,meta=setup_pdf(monkeypatch,kind)
    observed=observe_pdf(old.store,kind,entry['native_ref']['key'])
    source=observed['source'] if kind=='pdf_structure' else observed['page']['source']
    metadata=deepcopy(meta);metadata['owners']=[dict(emailAddress=OWNER)]
    metadata['permissions']=[dict(type='user',emailAddress=mail,role=role) for mail,role in ((OWNER,'owner'),(ACTOR,'writer'),(SA,'writer'))]
    bindings,_,_,_,_,_,_=fixture(native_source=source,native_ref=entry['native_ref'],observed=metadata)
    config=deepcopy(old.config);config['owner_digest']=digest(ACTOR)
    service=PDFReviews(old.store,lambda _:deepcopy(metadata),config,shared_sources=bindings)
    case=make_pdf_case(service,kind,entry['native_ref']['key']);assert not case['hold_reason'] and case['case_id']==entry['case_id']
    from app.receipt_purpose_owner import NativePurposeServices
    runtime.purpose_services=NativePurposeServices(pdf=service)
    before_native=deepcopy(runtime.owner.store.value)
    with pytest.raises(StateError,match='shared_source_receiver_upgrade_required'):runtime.stage_native(case)
    assert runtime.owner.store.value==before_native and port.calls.count('intake')==0
    row=p.make_row(case)
    for name,value in inputs.items():row[p.COLUMNS[name]]=value
    row[8]='register:'+case['request_id']
    snapshot=p.snapshot_from_row(row,case);before=deepcopy((old.store.load(),db.data,parent.value))
    answer=service.validate(snapshot,case)
    assert answer['state']=='検証済み・未記帳' and answer['ai_authority'] is False and answer['native_apply'] is False
    assert (old.store.load(),db.data,parent.value)==before and not db.writes
    assert accounting.calls==ai.analyze_receipt.call_count==0
