"""Actual Sheet Script and literal 40-slot readback, wholly invented inputs."""
from copy import deepcopy
import json
import pytest

from app import receipt_pdf_intake_proof as proof,receipt_review_purposes as purposes,receipt_source_identity as identity
from app.receipt_purpose_owner import make_pdf_case
from app.receipt_existing_parent_recovery import deliver_fenced
from app.receipt_review_column_cutover import read_grid
from app.receipt_source_operation import verify_intake_view
from app.drive_run_state import StateError
from app.page_receipt_model import digest
from test_receipt_scan_pdf_reviews import rig
from test_receipt_source_restoration import baseline
from test_receipt_column_cutover import ScriptObserver


def fixture(monkeypatch):
    runtime,_,ai,port,accounting,_,parent,service,db,metadata,key,uid,_,_,_=rig(monkeypatch,'normal')
    registry=service.store.load()
    from test_pdf_intake_authority import page as normal_page
    from app.pdf_intake_registry import page_key
    for old_key,page in list(registry['pages'].items()):
        if page['page']['automatic_classification']=='normal':continue
        value=normal_page(page['page']['page_number'],source_id=metadata['id'],classification='normal')
        registry['pages'].pop(old_key);page['page']=value;registry['pages'][page_key(value)]=page
    registry['generation']+=1;service.store.save(registry)
    entry=make_pdf_case(service,'pdf_accounting',uid)
    old=make_pdf_case(service,'pdf_structure',metadata['id'])
    from app import receipt_review_layout as layout
    # The Script fixture starts with logical A labels. Seed the corresponding
    # Google CellData once; a real values write always retains this literal.
    port.state['column_cells']={str(i+1)+':1':dict(userEnteredValue=dict(stringValue=label))
        for i,(label,_)in enumerate(layout.fields())}
    port.intake(old,purposes.make_row(old))
    memo=next(i for i,(label,_)in enumerate(layout.fields())if label=='途中メモ')
    port.state['column_grid'][memo][1]='Retained invented memo and UUID'
    port.state['column_cells'].setdefault(str(memo+1)+':2',{})['userEnteredValue']=dict(stringValue='Retained invented memo and UUID')
    full=deepcopy(metadata);owner=full['owners'][0]['emailAddress']
    full['permissions']=[dict(id='synthetic-owner',type='user',emailAddress=owner,role='owner'),
        dict(id='synthetic-sa',type='user',emailAddress='fixture-sa@synthetic.invalid',role='writer')]
    pinned=baseline(entry['source'],full)
    root=identity.add_baseline(runtime.owner.store.value,pinned)
    def request(e,state):return dict(schema='receipt-native-review-request-v1',state=state,phase='intake',kind=e['kind'],purpose=e['purpose'],
        case_id=e['case_id'],native_ref=e['native_ref'],entry_digest=digest(e),snapshot_digest=e['baseline_digest'])
    root['receipt_hosted_v1']['requests'][old['request_id']]=request(old,'draft')
    before=deepcopy(root);root['receipt_hosted_v1']['requests'][entry['request_id']]=request(entry,'started')
    observer=ScriptObserver(port);book,grid=read_grid(observer);catalog=observer.catalog()
    view=proof.canonical_view(book,grid,catalog)
    record=dict(entry=entry,new_request_ids=[entry['request_id']],native_logical_sha256=digest(root),
        before_native_logical_sha256=digest(before),registry_sha256=digest(registry),before_registry_sha256=digest(registry),
        case_count=len(catalog['valueRanges'][0]['values'])-1,before_ui_sha256=digest(view),grouping_before=proof.grouping(view))
    return dict(root=root,registry=registry,record=record,observer=observer,port=port,ai=ai,accounting=accounting,db=db,
        before=(book,grid,catalog),entry=entry,parent=parent,old=old)


def verify(k,delivered):
    book,grid=read_grid(k['observer'])
    return proof.verify(k['root'],k['registry'],book,grid,k['observer'].catalog(),k['record'],delivered=delivered)


def test_absent_original_uuid_then_actual_script_delivery_reconstructs_all_old_cells_and_groups(monkeypatch):
    k=fixture(monkeypatch);entry=k['entry'];before=deepcopy((k['registry'],k['root'],k['db'].data,k['parent'].value))
    assert verify(k,False)==entry
    with pytest.raises(StateError):verify(k,True)
    count=k['port'].calls.count('intake')
    deliver_fenced(k['observer'],k['port'],entry)
    assert k['port'].calls.count('intake')==count+1 and verify(k,True)==entry
    assert verify_intake_view(k['observer'].catalog(),read_grid(k['observer']),dict(case_id=entry['case_id'],
        request_id=entry['request_id'],entry_digest=digest(entry)))==entry
    assert (k['registry'],k['root'],k['db'].data,k['parent'].value)==before
    assert k['ai'].analyze_receipt.call_count==k['accounting'].calls==len(k['db'].writes)==0
    with pytest.raises(StateError):verify(k,False)


@pytest.mark.parametrize('fault',['old_memo','old_uuid','old_catalog','old_formula','privacy','medical','payroll','unknown','incomplete','ai_started','unit_intent','unit_authority','registry','baseline','pending_UUID','pending_snapshot','new_case_collision','old_root','groups'])
def test_no_resealed_packet_hides_unrelated_changes_or_privacy_and_unknown_fences(monkeypatch,fault):
    k=fixture(monkeypatch);root=k['root'];record=k['record'];pages=k['registry']['pages'];page=next(p for p in pages.values()if p['units']);unit=next(iter(page['units'].values()))
    if fault=='old_memo':
        from app.receipt_review_layout import fields
        row=next(i for i,(label,_)in enumerate(fields())if label=='途中メモ');k['port'].state['column_grid'][row][1]='Changed old input'
        k['port'].state['column_cells'].setdefault(str(row+1)+':2',{})['userEnteredValue']=dict(stringValue='Changed old input')
    if fault=='old_uuid':k['port'].state['cases'][1][6]='00000000-0000-4000-8000-000000000002'
    if fault=='old_catalog':k['port'].state['requests'].append(['unexpected old registration'])
    if fault=='old_formula':
        from app.receipt_review_layout import fields
        row=next(i for i,(_,key)in enumerate(fields())if key==4)
        k['port'].state['column_cells'].setdefault(str(row+1)+':2',{})['userEnteredValue']=dict(formulaValue='=999')
    if fault=='privacy':page['page']['clearly_sensitive']=True
    if fault in {'medical','payroll','unknown'}:page['page']['automatic_classification']=fault
    if fault=='incomplete':page['page']['observation_complete']=False
    if fault=='ai_started':page['status']='analysis_started'
    if fault=='unit_intent':unit['intent']=dict(status='started')
    if fault=='unit_authority':unit['posting_authority']=dict(unproved=True)
    if fault=='registry':k['registry']['generation']+=1
    if fault=='baseline':root[identity.KEY].clear()
    if fault=='pending_UUID':record['entry']['request_id']='00000000-0000-4000-8000-000000000001'
    if fault=='pending_snapshot':record['entry']['baseline_digest']='0'*64
    if fault=='new_case_collision':root['receipt_hosted_v1']['requests'][k['old']['request_id']]['native_ref']=deepcopy(record['entry']['native_ref'])
    if fault=='old_root':root['kept_owner_answer']='changed'
    if fault=='groups':
        from app.receipt_review_layout import foldable_ranges
        deliver_fenced(k['observer'],k['port'],k['entry'])
        record['grouping_before']['hidden']=[[foldable_ranges()[0][0],True]]
    # Even updating current digests cannot replace the independently pinned old
    # Root/UI/registry evidence. These are not permission to edit the data.
    record['native_logical_sha256']=digest(root)
    with pytest.raises((StateError,KeyError,ValueError)):verify(k,fault=='groups')


@pytest.mark.parametrize('owner',['native_records','manifest','hosted_history'])
def test_existing_whole_original_history_cannot_be_adopted_as_a_new_PDF_intake(monkeypatch,owner):
    k=fixture(monkeypatch);root=k['root'];entry=k['entry'];source=entry['source'];sid=source['source_id']
    if owner=='native_records':root['records'][sid]=dict(synthetic='already owned')
    if owner=='manifest':root['manifest']['sources'].append(dict(source=deepcopy(source)))
    if owner=='hosted_history':root['receipt_hosted_v1']['records']['synthetic-existing-owner']=dict(source=deepcopy(source))
    # Model a real preexisting owner, rather than relying on an unrelated Root
    # digest mismatch. Normal intake and the operator must both reject it.
    original=deepcopy(root);original['receipt_hosted_v1']['requests'].pop(entry['request_id'])
    k['record'].update(native_logical_sha256=digest(root),before_native_logical_sha256=digest(original))
    with pytest.raises(StateError):verify(k,False)
