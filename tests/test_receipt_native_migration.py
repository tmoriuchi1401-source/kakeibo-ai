"""Bounded, metadata-only native staging via the actual Script receiver."""
from copy import deepcopy
import json
import pytest
from app import receipt_shared_sources as shared
from app.receipt_confirmation import ReceiptConfirmation,review_id,TITLE,HEADERS
from app.receipt_intake_review import IntakeReviews
from app.page_receipt_model import digest
from app.drive_run_state import StateError
from test_shared_original_script_boundary import owned_rig


def rig(monkeypatch):
    runtime,transport,ai,port,accounting,args,parent,service,_,medical_key,bound=owned_rig(monkeypatch,'medical')
    value=deepcopy(runtime.owner.store.value);plan=value[shared.KEY]
    legacy_rows=[]
    for b in shared.all_bindings(plan):
        m=b['metadata']
        old=value['confirmation_items'][medical_key]
        if m['id']==old['source']['source_id']:item=old;key=medical_key
        else:
            source=dict(source_id=m['id'],sha256=m['sha256Checksum'],mime_type=m['mimeType'],version='1')
            key=review_id('intake',source)
            item=dict(kind='intake',source=source,folder_id=m['parents'][0],status='waiting',reason='retained',
                gate=dict(classification='unknown'),inputs=['']*8)
            value['confirmation_items'][key]=item
        ui=[key,item['kind'],'waiting','retained original','','','',*item['inputs'],'retained result']
        item['presentation']=ui[:2]+ui[3:7];legacy_rows.append(ui)
        b['native_refs']=[dict(namespace='receipt_confirmation',key=key,snapshot_digest=digest(item),source_digest=digest(item['source']))]
    service.db.rows[TITLE]=legacy_rows;service.db.headers[TITLE]=HEADERS
    plan.pop('digest');plan['digest']=digest(plan);runtime.owner.store.save(value)
    bound.expected_digest=plan['digest'];bound.stage_enabled=True
    port.state['properties']['RECEIPT_REVIEW_SHARED_SOURCES_JSON']=json.dumps(dict(schema=shared.KEY,native_file_id=transport.binding.file_id,digest=plan['digest']))
    intake=IntakeReviews(ReceiptConfirmation(runtime.owner.store,service.db,service.verify_source),shared_sources=bound)
    runtime.purpose_services.intake=intake
    return runtime,transport,ai,port,accounting,args,parent,service,bound


def test_every_native_case_is_staged_once_in_bounded_batches_without_registering_or_minting_replacements(monkeypatch):
    runtime,_,ai,port,accounting,_,parent,service,bound=rig(monkeypatch)
    before=deepcopy((service.items,service.db.rows,parent.value));counts=[]
    for _ in range(6):
        assert runtime.process_pending()==0;counts.append(runtime.last_staged_count)
    assert counts==[2,2,2,2,1,0]
    state=runtime.owner.read();original=deepcopy(state['requests'])
    assert len(original)==9 and len(port.state['cases'])==10
    assert all(r['state']=='draft' for r in original.values())
    assert not port.state['requests'][1:] and port.calls.count('claim')==0
    assert runtime.process_pending()==0 and runtime.owner.read()['requests']==original
    assert (service.items,service.db.rows,parent.value)==before
    assert ai.analyze_receipt.call_count==accounting.calls==0 and not service.db.writes


def test_disabled_selector_does_not_stage_any_fixed_or_arbitrary_case(monkeypatch):
    runtime,_,_,port,_,_,_,_,bound=rig(monkeypatch);bound.stage_enabled=False
    before=deepcopy(runtime.owner.store.value)
    assert runtime.process_pending()==0 and runtime.last_staged_count==0
    assert runtime.owner.store.value==before and port.calls.count('intake')==0


def test_all_native_references_are_checked_before_the_first_case_write(monkeypatch):
    runtime,_,_,port,_,_,_,service,_=rig(monkeypatch)
    value=deepcopy(runtime.owner.store.value);item=next(i for i in value['confirmation_items'].values() if i['kind']=='intake')
    item['inputs'][7]='retained newer owner decision';runtime.owner.store.save(value)
    before=deepcopy(runtime.owner.store.value)
    with pytest.raises(StateError,match='snapshot_changed'):runtime.process_pending()
    assert runtime.owner.store.value==before and port.calls.count('intake')==0 and not service.db.writes


def test_unsent_legacy_cells_cannot_be_overwritten_by_older_native_inputs(monkeypatch):
    runtime,_,_,port,_,_,_,service,_=rig(monkeypatch)
    service.db.rows[TITLE][0][7]='newer unsent owner input'
    before=deepcopy((runtime.owner.store.value,service.db.rows))
    with pytest.raises(StateError,match='snapshot_changed'):runtime.process_pending()
    assert (runtime.owner.store.value,service.db.rows)==before and port.calls.count('intake')==0


@pytest.mark.parametrize('change',['native_apply','financial_enabled','legacy_mode'])
def test_staging_never_broadens_the_financial_or_migration_boundary(monkeypatch,change):
    runtime,_,_,port,_,_,_,_,_=rig(monkeypatch)
    if change=='native_apply':runtime.native_apply=True
    if change=='legacy_mode':runtime.legacy_migration=False
    if change=='financial_enabled':
        value=deepcopy(runtime.owner.store.value);value['receipt_hosted_v1']['financial_write_enabled']=True;runtime.owner.store.save(value)
    before=deepcopy(runtime.owner.store.value)
    with pytest.raises(StateError):runtime.process_pending()
    assert runtime.owner.store.value==before and port.calls.count('intake')==0


def test_verified_intake_ack_does_not_issue_the_redundant_postwrite_lookup_that_failed_live(monkeypatch):
    runtime,_,_,port,_,_,parent,service,_=rig(monkeypatch)
    before=deepcopy((parent.value,service.items,service.db.rows))
    monkeypatch.setattr(port,'lookup_case',lambda *_:pytest.fail('redundant postwrite RPC'))
    assert runtime.process_pending()==0 and runtime.last_staged_count==2
    assert all(r['state']=='draft' for r in runtime.owner.read()['requests'].values())
    assert (parent.value,service.items,service.db.rows)==before


def test_existing_pacer_separates_new_cases_after_success_without_replaying_or_hiding_a_changed_input(monkeypatch):
    from app.receipt_native_migration import stage_bound
    from app.sheets import SheetsReadPacer
    runtime,_,_,port,_,_,_,service,bound=rig(monkeypatch);clock=[100.0];sleeps=[]
    def sleep(delay):sleeps.append(delay);clock[0]+=delay
    pacer=SheetsReadPacer(clock=lambda:clock[0],sleep=sleep,interval=61)
    assert stage_bound(runtime,bound,case_pacer=pacer)==2
    assert sleeps==[61] and port.calls.count('intake')==2
    assert all(r['state']=='draft' for r in runtime.owner.read()['requests'].values())


@pytest.mark.parametrize('fault',['missing','wrong_digest','lost_reply','old_receiver'])
def test_unverified_or_lost_ack_never_closes_or_replays_started_intake(monkeypatch,fault):
    runtime,_,_,port,_,_,_,_,_=rig(monkeypatch);original=port.intake
    def intake(entry,row):
        reply=original(entry,row)
        if fault=='missing':return dict(case_id=entry['case_id'])
        if fault=='wrong_digest':return dict(reply,entry_digest='0'*64)
        raise TimeoutError('synthetic readback delivery unknown')
    if fault=='old_receiver':
        status=port.status;monkeypatch.setattr(port,'status',lambda:{k:v for k,v in status().items() if k!='native_intake_ack'})
    else:monkeypatch.setattr(port,'intake',intake)
    before=deepcopy(runtime.owner.store.value)
    with pytest.raises((StateError,TimeoutError)):runtime.process_pending()
    after=deepcopy(runtime.owner.store.value)
    if fault=='old_receiver':assert after==before and port.calls.count('intake')==0
    else:
        assert any(r['state']=='started' for r in after['receipt_hosted_v1']['requests'].values())
        with pytest.raises(StateError,match='unknown_no_retry'):runtime.process_pending()
        assert runtime.owner.store.value==after and port.calls.count('intake')==1
