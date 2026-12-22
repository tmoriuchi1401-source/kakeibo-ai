"""Whole review includes non-accounting cases with intentionally blank totals."""
from copy import deepcopy
import pytest
from app import receipt_review_capacity_cutover as c,receipt_review_capacity_restore as restore
from app import receipt_review_purposes as purpose,receipt_review_layout as layout
from app import receipt_capacity_completion as completion
from app.drive_run_state import StateError
from test_receipt_capacity_script_cutover import setup
from test_receipt_capacity_backup import encoded,metadata


def mixed(monkeypatch):
    native,config,args,calls,port,observer,_,db,parent,ai=setup(monkeypatch)
    entries=[]
    for kind in ('pdf_structure','pdf_metadata','intake','medical','correction','money','hold'):
        entry=purpose.make_case(kind,'synthetic-capacity-'+kind,dict(synthetic_native_key=kind),
            hold_reason='native_pending_unknown_no_retry',draft=dict(note='Keep '+kind+' memo'))
        entries.append(entry);port.intake(entry,purpose.make_row(entry))
    plan=c.capture(observer)
    archive=dict(schema='receipt-review-capacity-backup-v1',source=c.source_guard(plan['before']),catalog_rows=plan['catalog_rows'],request_rows=plan['request_rows'],
        record=dict(captured_at='2026-01-01T00:00:00Z',source_digest=c.digest(c.source_guard(plan['before'])),catalog_digest=c.digest(plan['catalog_rows']),
            requests_digest=c.digest(plan['request_rows']),new_uuids=0,financial_write_count=0))
    packed,ref=encoded(archive);ref['owner_email']=native.value['manifest']['owner_email']
    port.flags.update(drive_metadata_by_id={ref['file_id']:metadata(ref)},drive_bytes_by_id={ref['file_id']:list(packed)})
    config=c.configuration(plan,ref,'Synthetic mixed native-purpose capacity migration',native.transport.binding.file_id,
        owner_quiescence_confirmed=True,receiver_lifecycle='pause_and_resume')
    args['load_backup']=lambda _:deepcopy(archive)
    return native,config,args,calls,port,observer,plan,db,parent,ai,entries


@pytest.mark.parametrize('partial',[False,True])
def test_all_native_purposes_preserve_blank_totals_and_never_require_accounting_formulas(monkeypatch,partial):
    native,config,args,calls,port,observer,plan,db,parent,ai,entries=mixed(monkeypatch)
    financial=deepcopy((db.rows,parent.value))
    if partial:
        port.flags['capacity_fail_before_decoration']=True
        with pytest.raises(StateError):c.cutover(native,config,**args)
        port.flags.pop('capacity_fail_before_decoration');port.capacity=100
        image,catalog,requests=restore.current(observer,after=True)
        assert completion.partial_readback(plan,image,catalog,requests)['inputs_verified']
        assert calls==['capacity_pause','capacity_apply']
    else:
        assert c.cutover(native,config,**args)['written']==0
        image,catalog,requests=restore.current(observer,after=True)
        assert c.check_readback(plan,image,catalog,requests)['verified']
        totalrow=next(i for i,(_,key)in enumerate(layout.fields())if key==4)
        case=next(case for case in plan['cases']if case['entry']==entries[0])
        assert image['cells'][totalrow][case['column']].get('userEnteredValue')==plan['before']['cells'][totalrow][case['column']].get('userEnteredValue')
        tampered=deepcopy(image);tampered['cells'][totalrow][case['column']]['userEnteredValue']=dict(formulaValue='=999')
        with pytest.raises(StateError):c.check_readback(plan,tampered,catalog,requests)
        ordinary=next(case for case in plan['cases']if case['entry']['schema']=='receipt-review-b1')
        tampered=deepcopy(image);tampered['cells'][totalrow][ordinary['column']].pop('userEnteredValue',None)
        with pytest.raises(StateError):c.check_readback(plan,tampered,catalog,requests)
    assert (db.rows,parent.value)==financial and db.calls==ai.analyze_receipt.call_count==0
