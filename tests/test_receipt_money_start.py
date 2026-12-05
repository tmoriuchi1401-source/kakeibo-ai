"""Native monetary previews -> existing column intake/registration, no apply."""
from copy import deepcopy
import json

import pytest

from app.amazon_money import MoneyError
from app.amazon_money_review import MoneyReviews
from app.drive_run_state import StateError
from app.receipt_hosted import KEY
from test_receipt_existing_review import rig


def before(service):
    return deepcopy((service.store.data,service.writer.ledger.rows,service.writer.ledger.calls,getattr(service.store,'writes',None)))


def legacy_row():return ['legacy','2026-08-01','Amazon','Synthetic product',1000,'その他','未分類','old','Amazon','','old','','active']


@pytest.mark.parametrize('action',['保留','別の確定取引として計上','自分用残高のチャージ','既存支出へ対応付け'])
def test_existing_native_choices_reach_one_registration_without_native_or_financial_write(monkeypatch,action):
    runtime,transport,ai,port,accounting,_,parent,service,_=rig(monkeypatch,'money')
    key=next(iter(service.writer._book()['records']))
    args={}
    if action=='既存支出へ対応付け':
        service.writer.ledger.rows['支出明細']['legacy']=legacy_row();args['expense_ids']=['legacy']
    original=before(service);native=transport.read();parent_before=deepcopy(parent.value)
    selected=runtime.money_target(key,**args)
    assert before(service)==original and transport.read()==native and not port.calls
    assert action in selected['choices']
    runtime.start_money(selected);entry=json.loads(port.state['cases'][1][4]);catalog=deepcopy(port.state['cases'])
    assert entry['native_ref']==selected['native_ref'] and entry['kind']=='money'
    port.register_case(entry,dict(action=action));result=runtime.register(entry['request_id'])
    assert result['state']=='検証済み・未記帳' and result['issues']==[] and result['financial_write_count']==0
    assert json.loads(port.read(entry['request_id'])['row'][8])==result
    saved=transport.read();grid=deepcopy(port.state['column_grid'])
    assert runtime.start_money(selected)==dict(case_id=entry['case_id'],status='already_staged',financial_write_count=0)
    assert transport.read()==saved and port.state['cases']==catalog and port.state['column_grid']==grid
    assert before(service)==original and parent.value==parent_before and accounting.calls==ai.analyze_receipt.call_count==0
    assert port.calls.count('intake')==port.calls.count('claim')==1


@pytest.mark.parametrize('kind',['notice','failed_request','refund'])
def test_notice_failure_ack_and_refund_use_existing_native_rules_without_adopting_old_intents(monkeypatch,kind):
    runtime,_,ai,port,accounting,_,_,_,_=rig(monkeypatch,'money');args={}
    if kind=='notice':
        from test_amazon_money import setup
        from test_amazon_money_notices import value
        from app.amazon_money_notices import save_notices
        store,_,writer=setup();item=value();save_notices(store,[item],dry_run=False)
        service=MoneyReviews(writer);key=item['notice_id'];action='通知を確認済みにする（記帳なし）'
    elif kind=='failed_request':
        from test_daily_request_review import configured
        _,_,service,key=configured();action='失敗を確認済みにする（再実行なし）'
    else:
        from test_amazon_money import setup,record
        _,_,writer=setup();purchase=record();writer.apply([purchase],limit=1)
        refund=record(source_id='synthetic-refund',reference='transaction:refund',kind='refund',amount=-300,day='2026-10-01')
        writer.apply([refund],limit=1);service=MoneyReviews(writer);key=refund.money_id
        action='返金元を指定';args=dict(related_id=purchase.money_id)
    runtime.purpose_services.money=service;original=before(service)
    selected=runtime.money_target(key,**args)
    if kind in {'notice','failed_request'}:
        assert not {'別の確定取引として計上','既存支出へ対応付け','返金元を指定','自分用残高のチャージ'}&set(selected['choices'])
    runtime.start_money(selected);entry=json.loads(port.state['cases'][1][4]);port.register_case(entry,dict(action=action))
    result=runtime.register(entry['request_id'])
    assert result['state']=='検証済み・未記帳' and result['financial_write_count']==0 and result['issues']==[]
    assert before(service)==original and accounting.calls==ai.analyze_receipt.call_count==0


@pytest.mark.parametrize('change',['snapshot','choice','candidate','ledger','native','old_request','parent','financial','legacy','service'])
def test_stale_or_untrusted_monetary_selection_cannot_create_or_replace_a_case(monkeypatch,change):
    runtime,transport,ai,port,accounting,_,_,service,_=rig(monkeypatch,'money');key=next(iter(service.writer._book()['records']))
    service.writer.ledger.rows['支出明細']['legacy']=legacy_row()
    selected=runtime.money_target(key,expense_ids=['legacy'])
    if change=='snapshot':selected['native_ref']['snapshot_digest']='0'*64
    if change=='choice':selected['choices']['既存支出へ対応付け']['expense_ids']=['foreign-expense']
    if change=='candidate':selected['candidate_targets']['expense_ids']=['foreign-expense']
    if change=='ledger':service.writer.ledger.rows['支出明細']['legacy'][2]='Concurrent synthetic merchant'
    if change=='native':service.store.data['money']['records'][key]['state']='pending'
    if change=='old_request':service.prepare('REQ-'+'a'*32,key,'hold')
    if change=='parent':runtime.writer.authority.env['RECEIPT_PARENT_ATTEMPT']='revoked'
    if change=='financial':runtime.owner.store.value[KEY]['financial_write_enabled']=True
    if change=='legacy':runtime.legacy_migration=True
    if change=='service':runtime.purpose_services.money=None
    original=before(service);stored=deepcopy(runtime.owner.store.value);writes=transport.writes
    with pytest.raises((StateError,MoneyError)):runtime.start_money(selected)
    assert before(service)==original and runtime.owner.store.value==stored and transport.writes==writes and not port.calls
    assert accounting.calls==ai.analyze_receipt.call_count==0


def test_unknown_intake_delivery_keeps_started_fence_and_does_not_resend(monkeypatch):
    runtime,transport,_,port,_,_,_,service,_=rig(monkeypatch,'money');key=next(iter(service.writer._book()['records']))
    selected=runtime.money_target(key);port.lost_after_write=True
    with pytest.raises(StateError):runtime.start_money(selected)
    saved=transport.read();catalog=deepcopy(port.state['cases'])
    with pytest.raises(StateError,match='unknown_no_retry'):runtime.start_money(selected)
    assert transport.read()==saved and port.state['cases']==catalog and port.calls.count('intake')==1


def test_unconfirmed_native_record_does_not_gain_an_expense_option(monkeypatch):
    from test_amazon_money_review import exception
    runtime,transport,_,port,_,_,_,_,_=rig(monkeypatch,'money')
    _,_,_,record,service=exception(confirmed=False);runtime.purpose_services.money=service
    original=before(service);payload=transport.read()
    target=runtime.money_target(record.money_id)
    assert {v['action'] for v in target['choices'].values()}=={'hold'}
    assert before(service)==original and transport.read()==payload and not port.calls


def test_insufficient_link_capacity_is_rejected_without_falling_back_to_another_action(monkeypatch):
    runtime,transport,_,port,_,_,_,service,_=rig(monkeypatch,'money');key=next(iter(service.writer._book()['records']))
    row=legacy_row();row[4]=900;service.writer.ledger.rows['支出明細']['legacy']=row
    original=before(service);writes=transport.writes
    with pytest.raises(StateError):runtime.money_target(key,expense_ids=['legacy'])
    assert before(service)==original and transport.writes==writes and not port.calls


def test_unclassified_native_error_is_not_hidden_by_a_hold_option(monkeypatch):
    runtime,transport,_,port,_,_,_,service,_=rig(monkeypatch,'money');key=next(iter(service.writer._book()['records']))
    original=before(service);writes=transport.writes
    def unknown(*a,**kw):raise MoneyError('synthetic_unclassified_native_error')
    monkeypatch.setattr(service,'prepare',unknown)
    with pytest.raises(MoneyError,match='synthetic_unclassified'):runtime.money_target(key)
    assert before(service)==original and transport.writes==writes and not port.calls


def test_changed_link_after_reservation_keeps_started_fence_without_old_ui_or_retry(monkeypatch):
    runtime,transport,_,port,_,_,_,service,_=rig(monkeypatch,'money');key=next(iter(service.writer._book()['records']))
    service.writer.ledger.rows['支出明細']['legacy']=legacy_row()
    target=runtime.money_target(key,expense_ids=['legacy']);status=port.status
    def race():
        result=status();service.writer.ledger.rows['支出明細']['legacy'][2]='Concurrent synthetic merchant';return result
    monkeypatch.setattr(port,'status',race)
    with pytest.raises(StateError,match='native_snapshot_changed'):runtime.start_money(target)
    saved=transport.read();request=next(iter(runtime.owner.store.value[KEY]['requests'].values()))
    assert request['state']=='started' and 'intake' not in port.calls
    with pytest.raises(StateError,match='unknown_no_retry'):runtime.start_money(target)
    assert transport.read()==saved and 'intake' not in port.calls
