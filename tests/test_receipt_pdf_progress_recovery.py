"""Completed metadata recovery, entirely synthetic and without network clients."""
import base64
from copy import deepcopy
from hashlib import sha256
import json
from types import SimpleNamespace

import pytest
from app import receipt_pdf_analysis_recovery as recovery
from app import receipt_pdf_progress_proof as proof
from app.drive_run_state import StateError
from app.page_receipt_model import digest
from app.production_ledger import ProductionLedger
from app.receipt_purpose_owner import make_pdf_case, SCHEMA as REQUEST_SCHEMA
from app.receipt_pdf_review import PDFReviews
from app.receipt_reimport_production import encoded
from app.receipt_work_window import PROGRESS
from test_pdf_intake_runner import rig
from test_pdf_intake_authority import page
from test_receipt_pdf_zero_effect_recovery import fixture as zero_fixture


def fixture(*,old_source_draft=False):
    k,_ = zero_fixture()
    runner,key,uid,db = rig()
    sid = runner.store.load()['pages'][key]['page']['source']['source_file_id']
    for number in (1,3):
        runner.store.register(page(number,classification='normal',source_id=sid))
    registry = runner.store.load()
    changed = registry['pages'][key]
    changed['status'] = 'units_observed'
    changed['analysis'] = {'payload_hash':'a'*64}
    changed['units'][uid]['status'] = 'needs_review'
    draft_sid=sid
    if old_source_draft:
        other,other_key,other_uid,_=rig(source_id='anotherPDFSource01')
        draft_sid=other.store.load()['pages'][other_key]['page']['source']['source_file_id']
        for number in (1,3):other.store.register(page(number,classification='normal',source_id=draft_sid))
        registry['pages'].update(other.store.load()['pages'])
        uid=other_uid
    old_page = deepcopy(changed)
    old_page.update(status='observed',analysis={},units={})
    before_registry = deepcopy(registry)
    before_registry['pages'][key] = old_page
    before_registry['generation'] -= 2
    # Install the captured synthetic registry without invoking any mutation.
    runner.store.io.raw = encoded(registry)
    config = dict(inbox_id='synthetic-pdf-inbox',processed_id='synthetic-pdf-processed',
                  owner_digest=digest('owner@synthetic.invalid'))
    metadata = dict(id=draft_sid,mimeType='application/pdf',parents=[config['inbox_id']],version='17',
                    size='123',trashed=False,sha256Checksum=changed['page']['source']['source_content_hash'],
                    owners=[dict(emailAddress='owner@synthetic.invalid')])
    service = PDFReviews(runner.store,lambda _:deepcopy(metadata),config)
    entry = make_pdf_case(service,'pdf_accounting',uid)
    rid = entry['request_id']
    old_root = deepcopy(k['native'].value)
    root = deepcopy(old_root)
    root['receipt_hosted_v1']['requests'][rid] = dict(schema=REQUEST_SCHEMA,state='draft',phase='intake',
        kind=entry['kind'],purpose=entry['purpose'],case_id=entry['case_id'],native_ref=entry['native_ref'],
        entry_digest=digest(entry),snapshot_digest=entry['baseline_digest'])
    root[PROGRESS] = dict(schema=1,scan=sid,pdf=sid,pages={sid:key})
    k['native'].value = root
    k['native'].payload = encoded(root)
    k['native'].transport.payload = k['native'].payload
    sheet_id = 9
    def cell(value):return dict(userEnteredValue=dict(stringValue=value))
    def view(after):
        count = 7 if after else 6
        properties = dict(sheetId=sheet_id,gridProperties=dict(rowCount=500,columnCount=count))
        book = dict(spreadsheetId='synthetic-review-different-from-financial',sheets=[dict(properties=properties)])
        ranges = [dict(sheetId=sheet_id,startRowIndex=5,endRowIndex=6,startColumnIndex=1,endColumnIndex=2)]
        if after:ranges += [dict(sheetId=sheet_id,startRowIndex=5,endRowIndex=6,startColumnIndex=2,endColumnIndex=3)]
        shape = dict(properties=properties,protectedRanges=[dict(protectedRangeId=23,warningOnly=True,
            range=dict(sheetId=sheet_id),unprotectedRanges=ranges)])
        values = [cell('case'),cell('old-case')]+([cell(entry['case_id'])] if after else [])
        data = [dict(startRow=0,rowData=[dict(values=values)]),
                dict(startRow=4,startColumn=1,rowData=[dict(values=[cell('retained input and UUID')])]),
                dict(startColumn=6 if after else 5,columnMetadata=[dict(pixelSize=200)])]
        if after:data += [dict(startRow=4,startColumn=2,rowData=[dict(values=[cell('new draft')])])]
        grid = [dict(spreadsheetId=book['spreadsheetId'],sheets=[dict(shape,data=data)])]
        rows = [['header'],['old-case','','','','{"request_id":"old-request"}']]
        if after:rows += [[entry['case_id'],'','','',json.dumps(entry)]]
        catalog = dict(valueRanges=[dict(values=rows),dict(values=[['old immutable history']])])
        return book,grid,catalog
    before_view = view(False)
    captured = view(True)
    record = k['record']
    record.pop('confirmed_no_business_effects')
    record.update(schema=proof.SCHEMA,confirmed_no_financial_effects=True,
        before_financial_sha256=record['financial_sha256'],
        before_financial_metadata_sha256=record['financial_metadata_sha256'],
        before_native_logical_sha256=digest(old_root),native_logical_sha256=digest(root),
        native_sha256=sha256(k['native'].payload).hexdigest(),registry_before_sha256=digest(before_registry),
        registry_after_sha256=digest(registry),previous_pages={key:old_page},new_request_ids=[rid],
        progress_present=False,before_progress=None,source_ids=sorted({sid,draft_sid}),case_count=2,
        before_ui_sha256=digest(proof.canonical_view(*before_view)),
        ui_sha256=digest(dict(zip(('book','grid','catalog'),captured))))
    def seal():record['evidence_reference']=digest({k:v for k,v in record.items() if k!='evidence_reference'})
    seal()
    def observe():
        proof.verify(root,registry,*captured,record)
        return {key:record[key] for key in (*recovery.OBS,'registry_after_sha256')}
    k['observe'] = observe
    return k,registry,captured,seal


@pytest.mark.parametrize('old_source_draft',[False,True])
def test_completed_analysis_and_new_draft_are_retained_during_exact_parent_release(old_source_draft):
    k,registry,captured,_ = fixture(old_source_draft=old_source_draft)
    root = deepcopy(k['native'].value)
    all_before = deepcopy((registry,captured))
    initial = json.loads(base64.b64decode(k['record']['initial_parent_exact_b64']))
    assert recovery.reconcile(**{**k,'apply':False})['parent_write_requests'] == 0
    result = recovery.reconcile(**k)
    assert result['mode'] == 'completed_pdf_metadata_progress'
    assert result['parent_write_requests'] == result['native_archive_write_requests'] == 1
    assert result['financial_write_requests'] == result['registry_write_requests'] == 0
    assert (registry,captured) == all_before
    assert all(k['native'].value[key] == value for key,value in root.items())
    after = ProductionLedger(k['parent'],k['binding']).value
    initial['generation'] += 3
    assert after == initial
    assert recovery.reconcile(**k)['parent_write_requests'] == 0


@pytest.mark.parametrize('fault',['input','uuid','history','catalog','editor','old_range','extra_registry',
    'financial_intent','authority','financial_off','stopped','native_started','parent_count','finance_digest',
    'decision','unknown_schema','wrong_old_root','wrong_old_registry','wrong_old_ui'])
def test_even_resealed_evidence_cannot_hide_extra_effects_or_weaken_fences(fault):
    k,registry,captured,seal = fixture()
    record = k['record'];root = k['native'].value
    key = next(iter(record['previous_pages']))
    unit = next(iter(registry['pages'][key]['units'].values()))
    sheet = captured[1][0]['sheets'][0]
    if fault in {'input','uuid'}:sheet['data'][1]['rowData'][0]['values'][0]['userEnteredValue']['stringValue']=fault
    elif fault=='history':captured[2]['valueRanges'][1]['values'][0][0]='changed'
    elif fault=='catalog':captured[2]['valueRanges'][0]['values'][1][0]='changed'
    elif fault=='editor':sheet['protectedRanges'][0]['editors']={'users':['another@synthetic.invalid']}
    elif fault=='old_range':sheet['protectedRanges'][0]['unprotectedRanges'][0]['endRowIndex']=8
    elif fault=='extra_registry':registry['pages'][key]['authority']={'single_page_ai':{'unexpected':True}}
    elif fault=='financial_intent':unit['intent']={'status':'dispatching'}
    elif fault=='authority':unit['posting_authority']={}
    elif fault=='financial_off':root['receipt_hosted_v1']['financial_write_enabled']=False
    elif fault=='stopped':root['receipt_hosted_v1']['stopped']=True
    elif fault=='native_started':next(iter(root['receipt_hosted_v1']['requests'].values()))['state']='started'
    elif fault=='parent_count':
        value=json.loads(k['parent'].read());value['sources']['receipts']['counts']={'unproven':1}
        k['parent'].payload=encoded(value);record['parent_sha256']=sha256(k['parent'].payload).hexdigest()
    elif fault=='finance_digest':record['financial_sha256']='0'*64
    elif fault=='decision':record['confirmed_no_financial_effects']=False
    elif fault=='unknown_schema':record['schema']='unrecognized'
    elif fault=='wrong_old_root':record['before_native_logical_sha256']='0'*64
    elif fault=='wrong_old_registry':record['registry_before_sha256']='0'*64
    else:record['before_ui_sha256']='0'*64
    record.update(native_logical_sha256=digest(root),registry_after_sha256=digest(registry),
        ui_sha256=digest(dict(zip(('book','grid','catalog'),captured))))
    if fault in {'financial_off','stopped'}:
        before=deepcopy(root);before.pop(PROGRESS)
        before['receipt_hosted_v1']['requests'].clear()
        record['before_native_logical_sha256']=digest(before)
    k['native'].payload=encoded(root);k['native'].transport.payload=k['native'].payload
    record['native_sha256']=sha256(k['native'].payload).hexdigest();seal()
    raw=k['parent'].read();native_writes=k['native'].transport.writes;parent_writes=k['parent'].writes
    with pytest.raises((StateError,ValueError)):recovery.reconcile(**k)
    assert k['parent'].read()==raw and k['native'].transport.writes==native_writes and k['parent'].writes==parent_writes


@pytest.mark.parametrize('kind',['medical','payroll','unknown','sensitive','incomplete','human_medical'])
def test_target_source_privacy_must_still_pass_even_with_matching_snapshot_hashes(kind):
    k,registry,captured,seal=fixture();record=k['record']
    # Change a different page of the same source, and bind both old/new hashes.
    key=next(key for key in registry['pages'] if key not in record['previous_pages'])
    p=registry['pages'][key]['page']
    if kind in {'medical','payroll','unknown'}:p['automatic_classification']=kind
    elif kind=='sensitive':p['clearly_sensitive']=True
    elif kind=='incomplete':p['observation_complete']=False
    else:p['human_page_kind']='medical'
    from app.pdf_intake_authority import review_identity
    p['review_identity']=review_identity(p)
    old=deepcopy(registry);old['generation']-=2;old['pages'].update(record['previous_pages'])
    record.update(registry_after_sha256=digest(registry),registry_before_sha256=digest(old));seal()
    with pytest.raises(StateError):recovery.reconcile(**k)
    assert k['native'].transport.writes==0


@pytest.mark.parametrize('delivered',[False,True])
def test_lost_parent_ack_reads_actual_delivery_without_replaying_archive(delivered):
    k,_,_,_=fixture();write=k['parent'].write;transport=k['native'].transport
    def lost(payload):
        if delivered:write(payload)
        raise TimeoutError('synthetic response loss')
    k['parent'].write=lost
    with pytest.raises(TimeoutError):recovery.reconcile(**k)
    native_writes=transport.writes
    k['parent'].write=write
    answer=recovery.reconcile(**k)
    assert answer['native_archive_write_requests']==0 and answer['parent_write_requests']==(0 if delivered else 1)
    assert transport.writes==native_writes


def test_permission_order_is_irrelevant_but_multiplicity_and_acl_are_retained():
    k,_,captured,_=fixture();sheet=captured[1][0]['sheets'][0]
    first=proof.canonical_view(*captured)
    sheet['protectedRanges'][0]['unprotectedRanges'].reverse()
    assert proof.canonical_view(*captured)==first
    sheet['protectedRanges'][0]['unprotectedRanges'].append(deepcopy(sheet['protectedRanges'][0]['unprotectedRanges'][0]))
    assert proof.canonical_view(*captured)!=first


@pytest.mark.parametrize('fault',['unknown_data','unknown_row','conflict','other_document'])
def test_grid_canonicalization_rejects_unknown_or_conflicting_capture(fault):
    _,_,captured,_=fixture();book,grid,catalog=captured
    if fault=='unknown_data':grid[0]['sheets'][0]['data'][0]['unknown']=True
    elif fault=='unknown_row':grid[0]['sheets'][0]['data'][0]['rowData'][0]['unknown']=True
    elif fault=='other_document':grid[0]['spreadsheetId']='financial-book'
    else:
        duplicate=deepcopy(grid[0]['sheets'][0]['data'][0]);duplicate['rowData'][0]['values'][0]={'note':'conflict'}
        grid[0]['sheets'][0]['data'].append(duplicate)
    with pytest.raises(StateError):proof.canonical_view(book,grid,catalog)


def test_existing_operator_dispatches_the_new_schema_only_through_its_guarded_branch(monkeypatch):
    from app import receipt_parent_recovery as parent
    selected={'schema':proof.SCHEMA}
    monkeypatch.setattr(parent,'configuration',lambda env:selected)
    calls=[]
    monkeypatch.setattr(recovery,'run_from_environment',lambda env,**kw:calls.append((env,kw)))
    env={'synthetic':'no network or credentials'}
    parent._run_from_environment(env,apply=False)
    assert calls==[(env,{'apply':False})]
