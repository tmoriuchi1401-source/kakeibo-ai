from copy import deepcopy
from types import SimpleNamespace
import json

import pytest

from app import receipt_pdf_draft_refresh as refresh, receipt_item_review as native
from app import receipt_review_layout as layout
from app.drive_run_state import StateError
from app.pdf_intake_runner import PageIntake
from app.page_receipt_model import digest
from app.receipt_normal_candidate import default_row
from app.receipt_purpose_owner import make_pdf_case, SCHEMA
from test_pdf_intake_authority import RAW
from test_receipt_pdf_draft_refresh import rig as ordinary_rig


def rig(monkeypatch):
    service, _, _, _, db = ordinary_rig(monkeypatch, 2)
    page_key, page = next((k, p) for k, p in service.store.load()['pages'].items() if p['units'])
    uid, unit = next(iter(page['units'].items()))
    current = native.fields(unit['candidate']['record'])
    current.update(action='記帳する', amount=250, date='2026-10-08', memo='Prepared original note')
    current['items'][0].update(name='Corrected original product', amount=150, quantity=2)
    snapshot = native.snapshot(native.card(unit['candidate']['record'], categories=db.categories()), current)
    runner = PageIntake(service.store, lambda _: RAW, db,
        SimpleNamespace(verify=lambda *_: pytest.fail('no authentication issuer in preparation')),
        lambda *_: pytest.fail('no AI in preparation'))
    assert runner.prepare_manual(page_key, uid, snapshot)['status']=='awaiting_authenticated_confirmation'
    data=service.store.load();data['pages'][page_key]['units'][uid]['candidate']['ui_projected']=True
    data['generation']+=1;service.store.save(data)
    service.read_categories=None;service.item_capacity=40
    entry=make_pdf_case(service,'pdf_accounting',uid)
    assert entry['hold_reason']==refresh.PREPARED_HOLD
    service.read_categories=db.categories;service.item_capacity=100
    request=dict(schema=SCHEMA,state='draft',phase='intake',kind=entry['kind'],purpose=entry['purpose'],
        case_id=entry['case_id'],native_ref=deepcopy(entry['native_ref']),entry_digest=digest(entry),snapshot_digest=entry['baseline_digest'])
    row=default_row(entry,layout.WIDTH);row[7]='Unsent owner progress';row[99]='2026-10-09'
    observation=dict(entry=deepcopy(entry),row=row,entry_digest=digest(entry),
        input_digest=digest([v for i,v in enumerate(row)if i not in {4,5,6}]),
        untouched=False,formula_inputs=0,financial_write_count=0)
    return service,entry,request,observation,db


def test_prepared_refresh_preserves_unsent_common_edits_uuid_and_all_native_history(monkeypatch):
    from test_receipt_column_layout import script
    service,entry,request,observation,db=rig(monkeypatch)
    before=deepcopy((service.store.load(),entry,request,observation,db.data))
    plan=refresh.prepare(service,entry,request,observation,capacity=100)
    assert plan['schema']==refresh.PREPARED_SCHEMA
    assert plan['entry']['case_id']==entry['case_id']and plan['entry']['request_id']==entry['request_id']
    assert plan['row'][7]=='Unsent owner progress'and plan['row'][99]=='2026-10-09'
    assert plan['entry']['draft']['note']=='Prepared original note'
    assert plan['row'][9:12]==['Corrected original product',2,150]
    assert json.loads(plan['entry']['native_snapshot_json'])['unit_digest']==json.loads(entry['native_snapshot_json'])['unit_digest']
    reply=script([dict(action='pdf_draft_refresh_plan',value=plan)])
    assert not reply['errors']and reply['outputs']==[plan]and reply['writes']==0
    assert (service.store.load(),entry,request,observation,db.data)==before and not db.writes


@pytest.mark.parametrize('fault',['item_edit','fixed_edit','formula','registered','authority','prepared_plan'])
def test_prepared_refresh_refuses_unmapped_item_changes_or_existing_authority(monkeypatch,fault):
    service,entry,request,observation,db=rig(monkeypatch)
    if fault=='item_edit':observation['row'][9]='Owner item without native identity'
    elif fault=='fixed_edit':observation['row'][0]='different-case'
    elif fault=='formula':observation['formula_inputs']=1
    elif fault=='registered':request.update(state='complete',phase='registration',result={})
    else:
        data=service.store.load();unit=next(u for page in data['pages'].values()for u in page['units'].values())
        if fault=='authority':unit['posting_authority']={'existing':'proof'}
        else:unit['candidate']['posting']['plan_digest']='0'*64
        data['generation']+=1;service.store.save(data)
    observation['input_digest']=digest([v for i,v in enumerate(observation['row'])if i not in {4,5,6}])
    before=deepcopy((service.store.load(),db.data))
    with pytest.raises(StateError):refresh.prepare(service,entry,request,observation,capacity=100)
    assert (service.store.load(),db.data)==before and not db.writes
