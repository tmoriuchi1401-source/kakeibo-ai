"""Synthetic exact-state recovery; no production credentials or live effects."""
import base64,json
from copy import deepcopy
from datetime import datetime, timedelta
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import Mock
import pytest
from app import receipt_stopped_parent_recovery as p,receipt_capacity_derived_steps as steps
from app.page_receipt_model import digest
from app.drive_run_state import StateError
from app.production_ledger import ProductionLedger
from app.production_ledger import _encode
from app.receipt_reimport_production import ReimportStore
from test_receipt_reimport_production import MemoryTransport


def historical_original(sid):
    mail = 'owner@example.test'
    metadata = dict(id=sid, mimeType='application/pdf', parents=['synthetic-historical-folder'],
                    version='17', trashed=False, size='1024', sha256Checksum='a'*64,
                    headRevisionId='synthetic-revision', owners=[dict(emailAddress=mail)],
                    permissions=[dict(id='owner-permission', type='user', role='owner', emailAddress=mail)],
                    permissionIds=['owner-permission'], ownedByMe=True, capabilities=dict(canShare=True))
    source = dict(source_id=sid, mime_type=metadata['mimeType'], version=metadata['version'],
                  sha256=metadata['sha256Checksum'])
    return metadata, source, mail


@pytest.mark.parametrize('fault', [None, 'missing_acl', 'foreign_owner', 'not_owned', 'no_share_capability',
                                   'hidden_permission', 'other_role', 'public_acl', 'duplicated_catalog',
                                   'other_id', 'other_mime', 'other_version', 'other_content'])
def test_owner_only_maintenance_requires_authoritative_acl_and_exact_catalog_identity(fault):
    from app import receipt_source_identity as identity
    value, source, mail = historical_original('synthetic-legacy-file')
    expected = [source]
    with pytest.raises(StateError, match='review_source_identity_changed'):
        identity.observation(value)
    if fault == 'missing_acl': value.pop('permissions')
    elif fault == 'foreign_owner': mail = 'other@example.test'
    elif fault == 'not_owned': value['ownedByMe'] = False
    elif fault == 'no_share_capability': value['capabilities'] = {}
    elif fault == 'hidden_permission': value['permissionIds'].append('unobserved-permission')
    elif fault == 'other_role': value['permissions'][0]['role'] = 'writer'
    elif fault == 'public_acl': value['permissions'].append(dict(id='public', type='anyone', role='reader'))
    elif fault == 'duplicated_catalog': expected.append(source)
    elif fault == 'other_id': source['source_id'] = 'synthetic-other-file'
    elif fault == 'other_mime': source['mime_type'] = 'image/png'
    elif fault == 'other_version': source['version'] = '18'
    elif fault == 'other_content': source['sha256'] = 'b'*64
    if fault:
        with pytest.raises(StateError, match='review_source_identity_changed'):
            identity.historical_maintenance_observation(value, owner_email=mail, catalog_sources=expected)
    else:
        full = identity.historical_maintenance_observation(value, owner_email=mail, catalog_sources=expected)
        assert {k: full[k] for k in value} == value
        current = dict(value, properties={'added': 'property'})
        assert digest(identity.historical_maintenance_observation(current, owner_email=mail,
                                                                 catalog_sources=expected)) != digest(full)


def test_parent_observer_requests_and_pins_full_acl_with_shared_metadata_compatibility(monkeypatch):
    from app import (google_clients, pdf_intake_production, receipt_hosted_review, receipt_purpose_owner,
                     receipt_review_capacity_restore, receipt_review_column_cutover, receipt_source_identity as identity)
    first = 'synthetic-legacy-file'
    second = 'synthetic-shared-file'
    original, source, mail = historical_original(first)
    shared, shared_source, _ = historical_original(second)
    shared['permissions'].append(dict(id='reader-permission', type='user', role='reader', emailAddress='reader@example.test'))
    shared['permissionIds'].append('reader-permission')
    entries = [dict(request_id=f'synthetic-request-{i}', source=row) for i, row in enumerate([source, shared_source])]
    cases = [['header'], *[['', '', '', '', json.dumps(entry)] for entry in entries]]
    catalog = dict(valueRanges=[dict(values=cases), dict(values=[])])
    plan = dict(cases=[dict(entry=entry) for entry in entries], catalog_rows=cases, request_rows=[])
    operation = dict(config=dict(backup={}, spreadsheet_id='synthetic-review-sheet'), readback={'verified': True})
    status = dict(stopped=True, registration_enabled=False, backend_enabled=False)
    owner = SimpleNamespace(catalog=Mock(return_value=catalog), registration_status=Mock(return_value=status))
    originals = {first: original, second: shared}
    session = Mock(spec=['get'])
    session.get.side_effect = lambda url, **_: SimpleNamespace(status_code=200,
        json=lambda: deepcopy(originals[url.rsplit('/', 1)[1]]))
    manifest = dict(owner_email=mail, sa_email='sa@example.test')
    native = SimpleNamespace(value=dict(manifest=manifest))
    settings = SimpleNamespace(spreadsheet_id='synthetic-accounting-sheet')
    monkeypatch.setattr(receipt_purpose_owner, 'review_source_folder', lambda *_: 'synthetic-active-folder')
    monkeypatch.setattr(receipt_hosted_review, 'open_registration_observer', lambda *_: owner)
    monkeypatch.setattr(receipt_hosted_review, '_open_port', lambda *_: (
        SimpleNamespace(session=session), dict(spreadsheet_id=operation['config']['spreadsheet_id'])))
    monkeypatch.setattr(steps.c.backup, 'load', Mock())
    monkeypatch.setattr(steps.c, 'check_plan', Mock())
    monkeypatch.setattr(steps.c, 'independent_readback', lambda *_: operation['readback'])
    monkeypatch.setattr(receipt_review_capacity_restore, 'archive_plan', lambda *_: plan)
    monkeypatch.setattr(receipt_review_column_cutover, 'read_grid', lambda *_: ({}, {}))
    monkeypatch.setattr(google_clients, 'read_only_sheets_service', Mock())
    monkeypatch.setattr(pdf_intake_production, 'open_ownership_registry', lambda *_: SimpleNamespace(load=dict))
    monkeypatch.setattr(p, 'financial_observation', lambda *_: dict(financial_sha256='b'*64, financial_metadata_sha256='c'*64))
    view = p.open_observation(dict(KAKEIBO_STATE_FOLDER_ID='synthetic-state-folder'), settings, native,
                              operation, len(entries), keep_stopped=True)
    expected_owner = identity.historical_maintenance_observation(original, owner_email=mail, catalog_sources=[source])
    assert identity.historical_maintenance_observation(shared, owner_email=mail, catalog_sources=[shared_source]) == identity.observation(shared)
    expected_sources = {first: expected_owner, second: identity.observation(shared)}
    observed = view['observe']()
    assert observed['sources_sha256'] == digest(expected_sources)
    assert set(observed) == set(p.OBS)
    assert session.get.call_count == 2
    for call in session.get.call_args_list:
        assert call.kwargs == dict(params=dict(fields=identity.HISTORICAL_MAINTENANCE_FIELDS),
                                   timeout=35, allow_redirects=False)
    original['parents'] = ['synthetic-moved-folder']
    assert view['observe']()['sources_sha256'] != observed['sources_sha256']


@pytest.fixture(scope='module')
def completed():
    from app import receipt_storage as storage
    import test_receipt_capacity_derived_steps as fixtures
    original=fixtures.setup
    def physical_normal_setup(patch):
        result=original(patch);native=result[0]
        value=deepcopy(native.value);value[storage.MARKER]=dict(schema=storage.SCHEMA)
        value['receipt_hosted_v1'].pop('review_only_plan')
        # Seed the isolated physical normal owner BEFORE its pause preimage is
        # captured. Keep object/transport identities used by real Script ports.
        native.transport.payload=storage.encoded(storage.encode_root(value))
        parsed=ReimportStore(native.transport,native.expected_digest,native.spreadsheet_id)
        native.__dict__.update(parsed.__dict__)
        return result
    with pytest.MonkeyPatch.context()as patch:
        patch.setattr(fixtures,'setup',physical_normal_setup)
        native,config,approval,args,_,port,observer,plan,_,parent,_=fixtures.interrupted_fixture(patch)
        with pytest.MonkeyPatch.context()as first:
            first.setattr(steps,'MAX_NEW_STEPS',0)
            assert steps.run(native,config,approval,**args,keep_stopped=True)['written']==0
        from app import receipt_stopped_capacity_parent as stopped
        pending=ProductionLedger(MemoryTransport(parent.payload),parent.binding)
        pending.begin('receipts','e'*32);pending.fail('receipts')
        approval=fixtures.resume_approval(native,config,observer)
        packet=dict(schema=stopped.SCHEMA,approval_reference='Synthetic separately approved STOP controls only',
            parent_exact_b64=base64.b64encode(pending.payload).decode(),parent_sha256=sha256(pending.payload).hexdigest(),
            financial_rebase=None,**{k:approval[k]for k in ('before_native_sha256','record_digest','operation_digest')})
        packet['evidence_reference']=digest(packet);approval['approval_reference']=stopped.reference(packet)
        assert steps.run(native,config,approval,**args,keep_stopped=True,maintenance=packet)['written']==0
        assert native.value[steps.c.HISTORY][digest(config)]['phase']=='verified'
        return native,config,parent,deepcopy(port.state),deepcopy(port.flags),deepcopy(plan),args


def rig(completed,mode='apply'):
    old,config,old_parent,*_=completed
    transport=MemoryTransport(old.payload);transport.binding=deepcopy(old.transport.binding)
    native=ReimportStore(transport,old.expected_digest,old.spreadsheet_id)
    parent=ProductionLedger(MemoryTransport(old_parent.payload),old_parent.binding)
    initial=parent.payload
    parent.begin('receipts','e'*32);parent.fail('receipts')
    # The original schedule also completed unrelated stages. Keep those exact.
    parent.begin('bank','f'*32);parent.complete('bank',dict(found=1,written=0),2.0)
    parent.transport.writes=0
    operation=native.value[steps.c.HISTORY][digest(config)]
    record=dict(schema=p.SCHEMA,approval_reference='Synthetic separate zero-business-effect reconciliation',
        mode=mode,dispatch_floor=100,failed_run=90,failed_sha='a'*40,failed_event='schedule',
        failure_boundary='native_preflight_before_business_effects',confirmed_no_business_effects=True,
        failure_evidence_sha256='b'*64,parent_sha256=sha256(parent.payload).hexdigest(),parent_attempt='e'*32,
        initial_parent_exact_b64=base64.b64encode(initial).decode(),native_file_id=transport.binding.file_id,
        native_sha256=sha256(native.payload).hexdigest(),manifest_digest=digest(native.value['manifest']),
        capacity_record_digest=digest(config),capacity_operation_digest=digest(operation),case_count=operation['cases'],
        paused_record_digest=next(iter(native.value['receipt_capacity_financial_pause_history'])),
        resumption_count=len(operation['derived_steps']['resumptions']),
        parent_binding={k:getattr(parent.binding,k)for k in ('spreadsheet_id','folder_id','file_id')},
        **{k:'c'*64 for k in p.OBS})
    record['evidence_reference']=digest(record)
    observed={k:record[k]for k in p.OBS}
    args=dict(record=record,native=native,parent=parent.transport,binding=parent.binding,observe=lambda:deepcopy(observed),
        guard=Mock(),apply=mode=='apply',operator=dict(run_id=101,sha='d'*40,attempt=1),before_send=Mock())
    return args,transport,parent,observed


def test_preview_is_read_only_and_preserves_all_fences(completed):
    args,t,parent,_=rig(completed,'preview');before=(t.payload,parent.payload)
    assert p.reconcile(**args)['mode']=='preview'
    assert (t.payload,parent.payload)==before and t.writes==parent.transport.writes==0
    args['before_send'].assert_not_called()


def test_apply_archives_exact_pending_then_releases_only_that_attempt(completed):
    args,t,parent,_=rig(completed);before=deepcopy(args['native'].value);raw=parent.payload
    expected=p.parent_proposal(raw,parent.binding,args['record'])
    result=p.reconcile(**args)
    assert result['financial_write_requests']==result['AI_requests']==0 and result['receiver_stopped']
    assert t.writes==parent.transport.writes==1 and parent.transport.read()==expected
    after=deepcopy(args['native'].value);history=after.pop(p.HISTORY)
    assert after==before and len(history)==1
    archive=history[args['record']['evidence_reference']]
    assert base64.b64decode(archive['original_parent_exact_b64'])==raw
    assert args['native'].value['receipt_hosted_v1']['financial_write_enabled']is False
    args['before_send'].reset_mock()
    assert p.reconcile(**args)['mode']=='verified_read_only'
    assert t.writes==parent.transport.writes==1
    args['before_send'].assert_not_called()


@pytest.mark.parametrize('target,after',[('root',False),('root',True),('parent',False),('parent',True)])
def test_unknown_delivery_never_replays_a_write(completed,target,after):
    args,t,parent,_=rig(completed);transport=t if target=='root'else parent.transport
    setattr(transport,'fail_after'if after else'fail_before',True)
    if target=='root'and after:
        # The existing store positively reads back this exact postimage and
        # continues once; a lost HTTP response alone is not an unknown effect.
        assert p.reconcile(**args)['mode']=='reconciled_stopped_preflight'
    else:
        with pytest.raises((OSError,StateError)):p.reconcile(**args)
    before=(t.writes,parent.transport.writes)
    # Fresh runner observes the actual saved postimage; a new dispatch cannot
    # repeat the first unanswered archive request even if it was not delivered.
    fresh=ReimportStore(t,args['native'].expected_digest,args['native'].spreadsheet_id)
    args.update(native=fresh,before_send=Mock(side_effect=StateError('synthetic_dispatch_replay')))
    if after:
        assert p.reconcile(**args)['mode']=='verified_read_only'
    else:
        with pytest.raises(StateError):p.reconcile(**args)
    assert (t.writes,parent.transport.writes)==before


@pytest.mark.parametrize('fault',['observation','parent','financial_on','root_stop','operation','file_binding','operator','guard','dispatch'])
def test_changed_state_or_authority_denies_before_writes(completed,fault):
    args,t,parent,observed=rig(completed)
    if fault=='observation':observed['ui_sha256']='0'*64
    elif fault=='parent':parent.begin('paypay','f'*32);parent.transport.writes=0
    elif fault=='financial_on':args['native'].value['receipt_hosted_v1']['financial_write_enabled']=True
    elif fault=='root_stop':args['native'].value['receipt_hosted_v1']['stopped']=True
    elif fault=='operation':args['native'].value[steps.c.HISTORY][args['record']['capacity_record_digest']]['phase']='complete'
    elif fault=='file_binding':t.binding=SimpleNamespace(file_id='different-file-id')
    elif fault=='operator':args['operator']['attempt']=True
    elif fault=='guard':args['guard'].side_effect=StateError('synthetic_denied')
    else:args['before_send'].side_effect=StateError('synthetic_replay')
    with pytest.raises(StateError):p.reconcile(**args)
    assert t.writes==parent.transport.writes==0


@pytest.mark.parametrize('fault',['old_success_changed','extra_generation','other_pending','receipt_counts'])
def test_proposal_rejects_unexplained_parent_changes(completed,fault):
    args,_,parent,_=rig(completed);value=json.loads(parent.payload)
    if fault=='old_success_changed':value['sources']['receipts']['last_success']='2026-01-01T00:00:00+00:00'
    elif fault=='extra_generation':value['generation']+=1
    elif fault=='other_pending':value['sources']['bank'].update(phase='pending',attempt='f'*32)
    else:value['sources']['receipts']['counts']={'written':1}
    raw=json.dumps(value).encode();record=deepcopy(args['record']);record['parent_sha256']=sha256(raw).hexdigest()
    record['evidence_reference']=digest({k:v for k,v in record.items()if k!='evidence_reference'})
    with pytest.raises(StateError):p.parent_proposal(raw,parent.binding,record)


def chained(completed, count=5, mode='apply'):
    args, root, parent, _ = rig(completed, mode)
    original = parent.payload
    state = json.loads(original)
    stamp = datetime.fromisoformat(state['sources']['bank']['last_success'])
    chain = dict(anchor_exact_b64=base64.b64encode(original).decode(),
                 anchor_at=(stamp + timedelta(seconds=1)).isoformat(), edges=[])
    previous = original
    reports = {}
    for index in range(count):
        start = stamp + timedelta(minutes=5)
        stamp = start + timedelta(seconds=20)
        finish = stamp + timedelta(seconds=1)
        bank = dict(state['sources']['bank'],last_success=stamp.isoformat(),duration_seconds=2.,
                    counts=dict.fromkeys(p.bank_chain.ZERO_COUNTS | {'preview_cursor_epoch'},0))
        report = dict(scope='drive_bank',mode='apply',bank_mode='apply',success=True,
                      sources={'bank':dict(bank,status='success',confirmation_pending=False)})
        log = json.dumps(report).encode()
        state['generation'] += 2
        state['sources']['bank'] = bank
        raw = _encode(state)
        edge = dict(run=index+110,job=index+211,head='d'*40,started_at=start.isoformat(),
                    completed_at=finish.isoformat(),observed_at=(finish+timedelta(seconds=1)).isoformat(),
                    before_sha256=sha256(previous).hexdigest(),after_sha256=sha256(raw).hexdigest(),
                    log_sha256=sha256(log).hexdigest(),bank=bank)
        chain['edges'].append(edge)
        reports[edge['job']] = log
        previous = raw
    parent.transport.payload = previous
    record = args['record']
    record.update(schema=p.CHAIN_SCHEMA,bank_chain=chain,parent_sha256=sha256(previous).hexdigest())
    repin(record)
    return args,root,parent.transport,reports


def repin(record):
    record['evidence_reference']=digest({key:value for key,value in record.items() if key!='evidence_reference'})


def fake_bank_github(edges):
    replies={}
    for edge in edges:
        run,job,head,start,end=(edge[k] for k in ('run','job','head','started_at','completed_at'))
        replies[f'actions/runs/{run}']=dict(id=run,head_sha=head,head_branch='main',event='schedule',
            path=p.bank_chain.WORKFLOW,run_attempt=1,status='completed',conclusion='success',
            run_started_at=start,updated_at=end)
        replies[f'actions/runs/{run}/jobs?per_page=100']=dict(total_count=1,jobs=[
            dict(id=job,run_id=run,head_sha=head,name='production',status='completed',conclusion='success',
                 started_at=start,completed_at=end)])
    return replies


@pytest.mark.parametrize('count,mode',[(5,'preview'),(5,'apply'),(6,'apply')])
def test_bank_chain_preserves_current_parent_and_old_archive(completed,count,mode):
    args,root,parent,reports=chained(completed,count,mode)
    raw = parent.read()
    before = deepcopy(args['native'].value)
    replies=fake_bank_github(args['record']['bank_chain']['edges'])
    args['verify_bank_runs']=lambda chain,binding:p.bank_chain.verify_runs(
        chain,binding,SimpleNamespace(get=replies.__getitem__),log_reader=lambda _,job:reports[job])
    result=p.reconcile(**args)
    assert result['financial_write_requests']==result['AI_requests']==0
    if mode=='preview':
        assert root.writes==parent.writes==0 and parent.read()==raw
        return
    assert root.writes==parent.writes==1
    actual=json.loads(parent.read())
    prior=json.loads(raw)
    assert actual['generation']==prior['generation']+1
    assert actual['sources']['receipts']['phase']=='ready'
    assert dict(actual['sources'],receipts=prior['sources']['receipts'])==prior['sources']
    after=deepcopy(args['native'].value)
    archive,=after.pop(p.HISTORY).values()
    assert after==before and p.archive_checked(archive,args['record'])==archive
    assert p.reconcile(**args)['mode']=='verified_read_only' and root.writes==parent.writes==1


@pytest.mark.parametrize('fault',['missing','repeat','odd','write','other_source','pending','changed_after_check',
                                  'unverified_run','wrong_mode','wrong_log','unexpected_job','missing_verifier'])
def test_bank_chain_stops_before_any_write(completed,fault):
    args,root,parent,reports=chained(completed)
    record=args['record']
    edges=record['bank_chain']['edges']
    replies=fake_bank_github(edges)
    def verify(chain,binding):
        p.bank_chain.verify_runs(chain,binding,SimpleNamespace(get=replies.__getitem__),
                                 log_reader=lambda _,job:reports[job])
        if fault=='changed_after_check':
            state=json.loads(parent.read())
            state['generation']+=2
            parent.payload=_encode(state)
    args['verify_bank_runs']=verify
    if fault=='missing':edges.pop(2)
    if fault=='repeat':edges[1]['run']=edges[0]['run']
    if fault=='odd':edges[-1]['after_sha256']='0'*64
    if fault=='write':edges[-1]['bank']['counts']['written']=1
    if fault=='pending':edges[-1]['bank'].update(phase='pending',attempt='a'*32)
    if fault=='other_source':
        state=json.loads(parent.read())
        state['sources']['paypay']['counts']['written']=1
        parent.payload=_encode(state)
        record['parent_sha256']=sha256(parent.payload).hexdigest()
        edges[-1]['after_sha256']=record['parent_sha256']
    if fault=='unverified_run':replies[f'actions/runs/{edges[-1]["run"]}']['status']='in_progress'
    if fault=='unexpected_job':replies[f'actions/runs/{edges[-1]["run"]}/jobs?per_page=100']['total_count']=2
    if fault=='wrong_mode':
        report=json.loads(reports[edges[-1]['job']])
        report['scope']='all'
        reports[edges[-1]['job']]=json.dumps(report).encode()
        edges[-1]['log_sha256']=sha256(reports[edges[-1]['job']]).hexdigest()
    if fault=='wrong_log':reports[edges[-1]['job']]+=b' '
    if fault=='missing_verifier':args.pop('verify_bank_runs')
    repin(record)
    with pytest.raises(StateError):p.reconcile(**args)
    assert root.writes==parent.writes==0


def test_root_change_during_postarchive_observation_blocks_parent_release(completed):
    args,t,parent,observed=rig(completed)
    def observe():
        if t.writes:t.payload+=b' '
        return deepcopy(observed)
    args['observe']=observe
    with pytest.raises(StateError):p.reconcile(**args)
    assert t.writes==1 and parent.transport.writes==0


def test_noncanonical_predecessor_cannot_be_silently_normalized_by_archive(completed):
    args,t,parent,_=rig(completed)
    t.payload=json.dumps(json.loads(t.payload),indent=2).encode('utf8')
    native=ReimportStore(t,args['native'].expected_digest,args['native'].spreadsheet_id)
    record=deepcopy(args['record']);record['native_sha256']=sha256(t.payload).hexdigest()
    record['evidence_reference']=digest({k:v for k,v in record.items()if k!='evidence_reference'})
    args.update(native=native,record=record)
    with pytest.raises(StateError):p.reconcile(**args)
    assert t.writes==parent.transport.writes==0


def test_catalog_keeps_previous_request_revision_without_counting_the_case_twice():
    rows=[['synthetic-header'],['one','','','',json.dumps(dict(source=None,case_id='synthetic-case',request_id='synthetic-old-request'))],
        ['two','','','',json.dumps(dict(source=dict(source_id='synthetic-original'),case_id='synthetic-case',request_id='synthetic-current-request'))]]
    plan=dict(cases=[dict(entry=dict(request_id='synthetic-current-request'))],catalog_rows=rows,request_rows=[['history-header']])
    catalog=dict(valueRanges=[dict(values=deepcopy(rows)),dict(values=deepcopy(plan['request_rows']))])
    entries=p.catalog_entries(catalog,plan,1)
    assert len(entries)==2 and entries[0]['source']is None
    catalog['valueRanges'][0]['values'][1][0]='Changed previous revision identity'
    with pytest.raises(StateError):p.catalog_entries(catalog,plan,1)


@pytest.mark.parametrize('fault',['mode','scope','authentication'])
def test_environment_entry_denies_before_context_or_observer(monkeypatch,fault):
    from app import receipt_confirmation_production as c,receipt_parent_recovery as existing
    # This is a parser/authentication denial test, not a fabricated identity.
    monkeypatch.setattr(c,'open_context',lambda *_:pytest.fail('Google context opened'))
    if fault=='authentication':
        monkeypatch.setattr(p,'checked',lambda r:r)
        monkeypatch.setattr(p,'execution_guard',lambda *a,**k:(_ for _ in ()).throw(StateError('synthetic_auth_denied')))
        from app import aupay_card_window_preview as api
        monkeypatch.setattr(api,'GitHub',lambda _:object())
    record=dict(schema=p.SCHEMA,mode='preview',failed_event='schedule')
    env=dict(GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(dict(receipt_parent_reconciliation=record)),
        MANUAL_SCOPE='core'if fault=='scope'else'receipt_confirmation',MANUAL_MODE='apply'if fault=='mode'else'preview')
    with pytest.raises(StateError):existing._run_from_environment(env,apply=False)


def completed_comparison(args):
    root=deepcopy(args['native'].value)
    operation=root[steps.c.HISTORY][args['record']['capacity_record_digest']]
    operation['phase']='complete';operation['derived_steps']['phase']='complete'
    from app import receipt_capacity_financial_pause as pause
    paused=root[pause.KEY][args['record']['paused_record_digest']]
    return root,paused


def test_exact_archive_is_retained_while_pause_preimage_is_verified(completed):
    from app import receipt_capacity_financial_pause as pause
    args,t,parent,_=rig(completed);p.reconcile(**args)
    root,paused=completed_comparison(args);before=deepcopy(root)
    expected=root[steps.c.HISTORY][args['record']['capacity_record_digest']]['readback']['postimage_digest']
    assert pause.restored_preimage(root,paused)==expected
    assert root==before and root['receipt_hosted_v1']['financial_write_enabled']is False
    assert root[p.HISTORY]==args['native'].value[p.HISTORY]
    assert t.writes==parent.transport.writes==1


@pytest.mark.parametrize('fault',['operator','parent_wire','parent_postimage','binding','resumption_prefix','unrelated_root','archive_namespace'])
def test_archive_projection_never_ignores_unbound_or_unrelated_changes(completed,fault):
    from app import receipt_capacity_financial_pause as pause
    args,_,_,_=rig(completed);p.reconcile(**args);root,paused=completed_comparison(args)
    key=args['record']['evidence_reference'];archive=root[p.HISTORY][key]
    if fault=='operator':archive['operator']['attempt']=2
    elif fault=='parent_wire':archive['original_parent_exact_b64']=base64.b64encode(b'unknown').decode()
    elif fault=='parent_postimage':archive['expected_parent_after_sha256']='0'*64
    elif fault=='binding':
        record=archive['record'];record['parent_binding']['folder_id']='different-synthetic-folder'
        record['evidence_reference']=digest({k:v for k,v in record.items()if k!='evidence_reference'})
        root[p.HISTORY]={record['evidence_reference']:archive}
    elif fault=='resumption_prefix':
        root[steps.c.HISTORY][args['record']['capacity_record_digest']]['derived_steps']['resumptions']=[]
    elif fault=='unrelated_root':root['unrelated_new_input']='Must remain fenced'
    else:root[p.HISTORY]['another-unbound-archive']=deepcopy(archive)
    before=deepcopy(root)
    with pytest.raises((StateError,ValueError)):pause.restored_preimage(root,paused)
    assert root==before


def test_real_script_finish_and_pause_comparison_keep_archive_and_financial_off(completed):
    """Actual Script RPC/readback composition, not a production resume grant.

    Existing finish is called directly with a synthetic guard. Admission for a
    real STOP-resume remains a separately implemented/approved entry.
    """
    from app import receipt_capacity_financial_pause as pause
    from test_receipt_column_layout import ColumnScriptReview
    from test_receipt_column_cutover import ScriptObserver
    args,t,_,_=rig(completed);p.reconcile(**args)
    native=ReimportStore(t,args['native'].expected_digest,args['native'].spreadsheet_id)
    port=ColumnScriptReview(100);port.state=deepcopy(completed[3]);port.flags=deepcopy(completed[4]);port.bootstrap_transport=t
    observer=ScriptObserver(port);plan=deepcopy(completed[5]);callbacks=completed[6]
    key=args['record']['capacity_record_digest'];proof=native.value[steps.c.HISTORY][key]['readback']
    before=deepcopy((native.value[p.HISTORY],port.state['requests'],port.state['cases']))
    def rpc(action):
        return port.call(dict(action='column_cutover',command=dict(action='capacity_'+action,record_digest=key,
            file_id=t.binding.file_id,payload_sha256=sha256(native.payload).hexdigest())))
    def status(on,stop):
        result=observer.registration_status(plan['cases'][0]['entry']['request_id'])
        return result['registration_enabled']is on and result['backend_enabled']is on and result['stopped']is stop
    steps.finish(native,key,proof,rpc=rpc,status=status,verify=lambda plan,on,stop:steps.c.independent_readback(observer,plan,on,stop),
        plan=plan,observe=callbacks['observe'],unrelated=callbacks['observe'](),guard=Mock())
    paused=native.value[pause.KEY][args['record']['paused_record_digest']]
    assert pause.restored_preimage(native.value,paused)==proof['postimage_digest']
    assert native.value['receipt_hosted_v1']['financial_write_enabled']is False and status(True,False)
    assert (native.value[p.HISTORY],port.state['requests'],port.state['cases'])==before


@pytest.mark.parametrize('fault',[None,'second_run','rerun','bool_attempt','wrong_head','incomplete_inventory','duplicate_id','bool_id','negative_total'])
def test_manual_dispatch_inventory_is_only_a_replay_fence(fault):
    record=dict(dispatch_floor=100);env=dict(GITHUB_RUN_ID='101',GITHUB_SHA='d'*40)
    runs=[dict(id=101,event='workflow_dispatch',head_sha='d'*40,run_attempt=1)]
    rows=dict(total_count=1,workflow_runs=runs)
    if fault=='second_run':runs.append(dict(runs[0],id=102));rows['total_count']=2
    elif fault=='rerun':runs[0]['run_attempt']=2
    elif fault=='bool_attempt':runs[0]['run_attempt']=True
    elif fault=='wrong_head':runs[0]['head_sha']='a'*40
    elif fault=='incomplete_inventory':rows['total_count']=200
    elif fault=='duplicate_id':runs.append(deepcopy(runs[0]));rows['total_count']=2
    elif fault=='bool_id':runs[0]['id']=True
    elif fault=='negative_total':rows['total_count']=-1
    github=Mock();github.get.return_value=rows
    if fault:
        with pytest.raises(StateError):p.single_dispatch(env,record,github)
    else:p.single_dispatch(env,record,github)
