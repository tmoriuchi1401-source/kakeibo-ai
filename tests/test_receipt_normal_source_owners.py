"""Existing principals, actual receiver, no live credentials or permission IO."""
from copy import deepcopy
from hashlib import sha256

import pytest

from app import receipt_source_identity as identity,receipt_review_purposes as purpose
from app.page_receipt_model import digest
from app.drive_run_state import StateError
from test_receipt_normal_scope import rig
from test_receipt_source_restoration import baseline


def prepare(runtime):
    # The historical UI-only fixture omitted the production manifest's SA.
    from app.receipt_normal_scope import HISTORY
    from app.receipt_reimport_production import digest as manifest_digest
    root=deepcopy(runtime.owner.store.value)
    root['manifest']['sa_email']=root['receipt_shared_source_bindings_v1']['service_account_email']
    archive=next(iter(root[HISTORY].values()));archive['config']['manifest_digest']=digest(root['manifest'])
    root[HISTORY]={digest(archive['config']):archive}
    runtime.owner.store.expected_digest=manifest_digest(root['manifest']);runtime.owner.store.save(root)
    root=runtime.owner.store.value;folder=identity.proposed_owner_policy(root)['folder_id']
    metadata=deepcopy(root['receipt_shared_source_bindings_v1']['bindings'][0]['metadata'])
    metadata.update(id='synthetic-new-shared-original',version='1',parents=[folder],sha256Checksum=sha256(b'unchanged').hexdigest())
    source=dict(source_id=metadata['id'],version='1',sha256=metadata['sha256Checksum'],mime_type='application/pdf',classification='unknown')
    observed=baseline(source,metadata)
    return root,source,observed


def test_policy_requires_explicit_adoption_and_only_existing_installed_owners(monkeypatch):
    runtime,*_=rig(monkeypatch);root,source,b=prepare(runtime);before=deepcopy(root)
    with pytest.raises(StateError):identity.admitted_owner(root,b['owner'],b['owner']['parents'][0])
    policy=identity.proposed_owner_policy(root);assert len(policy['owners'])==2 and root==before
    changed=deepcopy(root);changed[identity.OWNER_POLICY]=policy
    assert identity.admitted_owner(changed,b['owner'],policy['folder_id']) is True
    initial=identity.initial_observation(source,[b['owner']]*2,[b['service_account']]*2)
    assert initial['source']['classification']=='unknown' and 'financial_authority'not in initial and root==before
    with pytest.raises(StateError):identity.initial_capture(source,[b['owner']]*2,[b['service_account']]*2)


@pytest.mark.parametrize('change',['new_owner','actor_access','sa_access','expiry','folder','policy','content','revision','race'])
def test_unknown_principal_or_changed_security_content_and_execution_are_denied(monkeypatch,change):
    runtime,*_=rig(monkeypatch);root,source,b=prepare(runtime)
    root=deepcopy(root);root[identity.OWNER_POLICY]=identity.proposed_owner_policy(root);metadata=deepcopy(b['owner'])
    if change=='new_owner':
        old=metadata['owners'][0]['emailAddress'];metadata['owners'][0]['emailAddress']='unapproved@synthetic.invalid'
        for p in metadata['permissions']:
            if p['emailAddress']==old:p['emailAddress']='unapproved@synthetic.invalid'
    if change in {'actor_access','sa_access'}:
        email=root['manifest']['owner_email'if change=='actor_access'else'sa_email']
        next(p for p in metadata['permissions']if p['emailAddress']==email)['role']='reader'
    if change=='expiry':metadata['permissions'][0]['expirationTime']='2099-01-01T00:00:00Z'
    if change=='folder':metadata['parents']=['synthetic-other-folder']
    if change=='policy':root[identity.OWNER_POLICY]['owners'].append('unapproved@synthetic.invalid')
    if change=='content':metadata['sha256Checksum']='f'*64
    if change=='revision':metadata['headRevisionId']='changed-content-revision'
    if change=='race':metadata['version']='2'
    with pytest.raises(StateError):
        identity.admitted_owner(root,metadata,b['owner']['parents'][0])
        identity.verify_reader(b,[metadata,metadata],'owner',pin=identity.verify_reader(b,[b['owner']]*2,'owner'))


def test_real_script_known_shared_intake_uses_full_baseline_keeps_unknown_and_has_no_registration(monkeypatch):
    runtime,transport,ai,port,db,*_=rig(monkeypatch,columns=True)
    root,source,b=prepare(runtime);key='synthetic-native-shared-question'
    item=dict(kind='intake',source={k:v for k,v in source.items()if k!='classification'},status='waiting',inputs=['']*8,
        folder_id=b['owner']['parents'][0],reason='Synthetic local privacy UNKNOWN',gate=dict(classification='sensitive_unknown',extraction='extracted',reason='synthetic'))
    entry=purpose.make_case('intake',key,item,source=source,hold_reason='',
        original_url='https://drive.google.com/file/d/'+source['source_id']+'/view',draft=dict(action='',kind='',note=''),choices=['種類を確認','保留する'])
    port.flags['drive_metadata_by_id']=port.state.pop('drive_metadata_by_id',{})
    port.flags['drive_metadata_by_id'][source['source_id']]=deepcopy(b['owner'])
    old_ui=deepcopy((port.state['cases'],port.state['requests'],port.state['column_grid']))
    # The old owned-source guard refuses this source before adding a case.
    with pytest.raises(RuntimeError,match='review_source_mismatch'):port.intake(entry,purpose.make_row(entry))
    assert (port.state['cases'],port.state['requests'],port.state['column_grid'])==old_ui
    whole=identity.add_baseline(root,b);whole[identity.OWNER_POLICY]=identity.proposed_owner_policy(root)
    runtime.owner.store.save(whole)
    from app.receipt_existing_parent_recovery import deliver_fenced
    from test_receipt_column_cutover import ScriptObserver
    deliver_fenced(ScriptObserver(port),port,entry)
    assert port.lookup_case(entry['case_id'],entry['request_id'])==entry and port.pending()==[]
    assert port.state['requests']==old_ui[1] and runtime.owner.store.value['receipt_source_identity_baselines_v1'][digest(source)]['source']['classification']=='unknown'
    assert db.calls==ai.analyze_receipt.call_count==0


@pytest.mark.parametrize('change',['none','metadata_version','race','permission','content','folder'])
def test_native_pdf_resolver_reuses_only_pinned_existing_family_baseline(monkeypatch,change):
    runtime,*_=rig(monkeypatch);root,source,b=prepare(runtime)
    root=identity.add_baseline(root,b);root[identity.OWNER_POLICY]=identity.proposed_owner_policy(root);before=deepcopy(root)
    native=dict(source_file_id=source['source_id'],source_content_hash=source['sha256'],page_count=3)
    observed=deepcopy(b['service_account']);basic_keys=('id','mimeType','parents','version','trashed','size','sha256Checksum','owners')
    pins={}
    if change=='race':identity.normal_pdf_source(root,native,{k:observed[k]for k in basic_keys},[observed]*2,pins)
    if change in {'race','metadata_version'}:observed['version']='2'
    if change=='permission':next(p for p in observed['permissions']if p['emailAddress']==root['manifest']['owner_email'])['role']='reader'
    if change=='content':observed['sha256Checksum']='f'*64
    if change=='folder':observed['parents']=['different-normal-folder']
    basic={k:observed[k]for k in basic_keys}
    if change in {'none','metadata_version'}:
        assert identity.normal_pdf_source(root,native,basic,[observed]*2,pins)==source
        assert identity.pdf_original(root,dict(source,version='2'))==source  # No duplicate baseline or old-version rewrite.
    else:
        with pytest.raises(StateError):identity.normal_pdf_source(root,native,basic,[observed]*2,pins)
    assert root==before
