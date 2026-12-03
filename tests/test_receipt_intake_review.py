"""Kind-only legacy answers use the existing Script/backend registration."""
from copy import deepcopy
import json

import pytest

from app import receipt_review_purposes as p
from app.receipt_intake_review import IntakeReviews
from app.receipt_confirmation import intake_answer,review_id,ReceiptConfirmation
from app.receipt_purpose_owner import NativePurposeServices
from app.drive_run_state import StateError
from test_receipt_purpose_owner import rig as native_rig,register
from test_receipt_hosted import restored


def rig(monkeypatch):
    runtime,transport,ai,port,accounting,args,parent,_,medical,_=native_rig(monkeypatch,'medical')
    value=deepcopy(runtime.owner.store.value);key=next(iter(value['confirmation_items']))
    item=value['confirmation_items'].pop(key);item.update(kind='intake',inputs=['']*7+['一般の買物'],
        gate=dict(classification='unknown',reason='insufficient_evidence',extraction='unknown'))
    key=review_id('intake',item['source']);value['confirmation_items'][key]=item
    runtime.owner.store.save(value)
    service=IntakeReviews(ReceiptConfirmation(runtime.owner.store,medical.db,medical.verify_source));entry=service.make_case(key)
    services=NativePurposeServices(intake=service);runtime.purpose_services=services;args['purpose_services']=services
    return runtime,transport,ai,port,accounting,args,parent,service,entry,key


@pytest.mark.parametrize('kind,action,state',[('一般（非医療）','種類を確認','検証済み・未記帳'),
    ('医療','種類を確認','検証済み・未記帳'),('給与','種類を確認','検証済み・未記帳'),
    ('対象外','種類を確認','検証済み・未記帳'),('判断不可','種類を確認','保留'),
    ('医療','保留する','保留')])
def test_one_registration_and_same_result_preserve_native_without_granting_ai_or_financial(monkeypatch,kind,action,state):
    runtime,transport,ai,port,accounting,args,parent,service,entry,key=rig(monkeypatch)
    before=deepcopy((service.observe(key),service.service.db.rows,parent.value))
    assert entry['draft']['kind']=='一般（非医療）'
    runtime.stage_native(entry);rid=register(port,entry,dict(action=action,kind=kind))
    result=restored(runtime,transport,args).register(rid)
    assert result['state']==state and result['financial_write_count']==0
    assert json.loads(port.read(rid)['row'][8])==result
    assert (service.observe(key),service.service.db.rows,parent.value)==before
    assert accounting.calls==ai.analyze_receipt.call_count==0 and not service.service.db.writes
    with pytest.raises(StateError):restored(runtime,transport,args).register(rid)


@pytest.mark.parametrize('status',['pending','superseded'])
def test_unknown_or_changed_native_is_held_without_registration(monkeypatch,status):
    runtime,_,_,_,_,_,_,service,_,key=rig(monkeypatch)
    value=deepcopy(runtime.owner.store.value);value['confirmation_items'][key]['status']=status;runtime.owner.store.save(value)
    entry=service.make_case(key)
    assert entry['source'] is None and entry['hold_reason']
    with pytest.raises(StateError,match='display_only_hold'):p.snapshot_from_row(p.make_row(entry),entry)


@pytest.mark.parametrize('change',['native','version','sensitive'])
def test_native_version_or_sensitive_kind_cannot_be_silently_rebound(monkeypatch,change):
    runtime,_,_,_,_,_,_,service,entry,key=rig(monkeypatch)
    if change=='native':
        value=deepcopy(runtime.owner.store.value);value['confirmation_items'][key]['reason']='changed';runtime.owner.store.save(value)
    elif change=='version':service.service.verify_source=lambda *_:dict(version='999')
    else:
        value=deepcopy(runtime.owner.store.value);value['confirmation_items'][key]['gate']['classification']='medical';runtime.owner.store.save(value)
        entry=service.make_case(key)
    row=p.make_row(entry);row[8]='register:'+entry['request_id'];row[p.COLUMNS['action']]='種類を確認';row[p.COLUMNS['kind']]='一般（非医療）'
    with pytest.raises((StateError,ValueError)):service.validate(p.snapshot_from_row(row,entry),entry)


def test_existing_hold_is_not_reinterpreted_as_kind_only():
    assert intake_answer(['']*7+[' 医療 '])=='医療'
    assert intake_answer(['']*5+['保留','','医療'])==''
    assert intake_answer(['']*7+['free text'])==''
