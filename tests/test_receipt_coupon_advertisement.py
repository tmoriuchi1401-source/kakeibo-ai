"""Advertisement correction uses the existing registered item proof only."""
from copy import deepcopy
from dataclasses import replace,asdict
import json
import pytest
from app.receipt_settlement import voucher_kind,COUPON_ADVERTISEMENT_NOTE as NOTE
from app import receipt_item_review as review
from app.receipt_item_confirmation import ConfirmedItems
from app.page_receipt_model import digest
from test_receipt_registered_pdf import setup


@pytest.mark.parametrize('text,expected',[
    ('検索してクーポンをGETしよう!!','none'),
    ('クーポンをGETしよう','none'),
    ('検索してクーポンをGETしよう!!\nクーポン利用 -44','unresolved'),
    ('獲得ポイント15\n商品券500','unresolved'),
    ('累計ポイント15','none'),
    ('クーポンをGETしよう 500','unresolved'),
    ('クーポン利用500','unresolved')])
def test_only_complete_advertisement_line_is_ignored(text,expected):
    assert voucher_kind(text)==expected


@pytest.mark.parametrize('proof_change',['missing','untyped','input','identity','candidate','matching'])
def test_memo_alone_or_changed_proof_never_clears_gate(monkeypatch,proof_change):
    runtime,bridge,entry,service,db,_,_,_=setup(monkeypatch,1,require_structure=True,
        extra_issue='settlement_classification_required',edits=lambda e:(dict(memo=NOTE),{}))
    unit=next(u for p in service.store.load()['pages'].values()for u in p['units'].values())
    record=unit['candidate']['record'];current=review.fields(record)
    current.update(memo=NOTE,action='記帳する',structure_confirmation='確認済み')
    for i in current['items']:i['category']='食費｜食料品'
    proof=ConfirmedItems(entry['request_id'],record['digest'],'synthetic-snapshot',digest(current),
        digest(record['legacy']['identity']),'synthetic-owner',1,'synthetic-authority')
    if proof_change=='missing':proof=None
    elif proof_change=='untyped':proof=asdict(proof)
    elif proof_change!='matching':proof=replace(proof,**{proof_change+'_digest':'0'*64})
    before=deepcopy(record);result=review.evaluate(record,current,db.categories(),confirmation=proof)
    assert ('settlement_classification_required'in result['issues'])==(proof_change!='matching')
    assert record==before and not db.writes


def test_real_owner_rpc_freeze_revalidates_without_rewriting_old_candidate(monkeypatch):
    runtime,bridge,entry,service,db,accounting,ai,parent=setup(monkeypatch,1,require_structure=True,
        extra_issue='settlement_classification_required',edits=lambda e:(dict(memo=NOTE),{}))
    before=deepcopy(service.store.load());frozen=runtime.review.read(entry['request_id'])['row'][:7]
    assert service.validate(json.loads(frozen[5]),entry)['state']=='保留'
    result=runtime.register(entry['request_id'])
    assert result['state']=='検証済み・未記帳' and result['issues']==[]
    assert result['financial_write_count']==0 and service.store.load()==before
    assert runtime.review.read(entry['request_id'])['row'][:7]==frozen
    assert bridge.calls.count('claim')==bridge.calls.count('finish')==1
    assert not db.writes and accounting.calls==ai.analyze_receipt.call_count==0


@pytest.mark.parametrize('change',['amount','name','negative','voucher_payment','voucher_item','memo','duplicate_note','conflicting_note','wrong_action'])
def test_unchanged_balanced_positive_original_is_required(monkeypatch,change):
    runtime,_,_,service,db,_,_,_=setup(monkeypatch,1,require_structure=True,
        extra_issue='settlement_classification_required')
    record=deepcopy(next(u for p in service.store.load()['pages'].values()for u in p['units'].values())['candidate']['record'])
    current=review.fields(record);current.update(memo=NOTE,action='記帳する',structure_confirmation='確認済み')
    for i in current['items']:i['category']='食費｜食料品'
    if change=='amount':current['items'][0]['amount']+=1;current['amount']+=1
    elif change=='name':current['items'][0]['name']='Changed product'
    elif change=='memo':current['memo']='広告なので確認不要'
    elif change=='duplicate_note':current['memo']=NOTE+'\n'+NOTE
    elif change=='conflicting_note':current['memo']=NOTE+'\nギフト券213円を利用'
    elif change=='wrong_action':current['action']='保留する'
    else:
        legacy=record['legacy']
        if change=='negative':
            record['items'][0].update(amount=-100,kind='discount')
            legacy['parsed']['items'][0]['amount']=-100
            current['items'][0].update(amount=-100,kind='discount')
        elif change=='voucher_payment':legacy['parsed']['payment_method']='ギフト券'
        else:legacy['parsed']['items'][0]['name']='ポイントお買物券'
        legacy.pop('candidate_digest');legacy['candidate_digest']=digest(legacy)
        record.pop('digest');record['digest']=digest(record)
    proof=ConfirmedItems('synthetic',record['digest'],'synthetic',digest(current),digest(record['legacy']['identity']),'synthetic',1,'synthetic')
    # The predicate is subordinate to the regular validator; this directly
    # covers even malformed original negatives without weakening that validator.
    from app.receipt_settlement import confirmed_advertisement
    assert not confirmed_advertisement(record,current,confirmed=True)


def test_registered_advertisement_uses_normal_writer_and_exact_readback(monkeypatch):
    import test_receipt_normal_pdf_posting as normal
    from app.receipt_item_confirmation import annotated
    from app.models import ReceiptResult
    original=normal.shared_rig
    def rig(*args,**kwargs):
        result=original(*args,**kwargs);service,db=result[7],result[9]
        registry=service.store.load();unit=next(u for p in registry['pages'].values()for u in p['units'].values())
        legacy=deepcopy(unit['candidate']['record']['legacy'])
        legacy['hard_issues'].append('settlement_classification_required')
        legacy.pop('candidate_digest');legacy['candidate_digest']=digest(legacy)
        reading=ReceiptResult.model_validate(legacy['parsed'])
        record=annotated(review.prepare(legacy,db.categories()),[reading,reading.model_copy(deep=True)],db.categories())
        unit['candidate'].update(record=record,view=review.card(record,categories=db.categories()))
        registry['generation']+=1;service.store.save(registry)
        # The synthetic setup changes the candidate before staging. Bind that
        # exact synthetic snapshot through the same installed-source contract.
        from app.receipt_purpose_owner import observe_pdf
        from app.receipt_shared_sources import KEY,SharedSourceBindings
        from test_receipt_shared_sources import fixture,ACTOR,SA
        runtime,transport,port=result[0],result[1],result[3]
        key=unit['candidate']['record']['legacy']['identity']['receipt_unit_id']
        observed=observe_pdf(service.store,'pdf_accounting',key)
        ref=dict(namespace='pdf_registry',key=key,snapshot_digest=digest(observed))
        _,plan,_,_,owner_reader,sa_reader,identities=fixture(native_source=observed['page']['source'],native_ref=ref,observed=result[10])
        root=deepcopy(runtime.owner.store.value);root[KEY]=plan;runtime.owner.store.save(root)
        service.shared_sources=SharedSourceBindings(read_installed=lambda:json.loads(transport.read())[KEY],expected_digest=plan['digest'],
            actor_email=ACTOR,service_account_email=SA,read_identities=identities,owner_metadata=owner_reader,sa_metadata=sa_reader,
            native_file_id=transport.binding.file_id)
        port.state['properties']['RECEIPT_REVIEW_SHARED_SOURCES_JSON']=json.dumps(dict(schema=KEY,native_file_id=transport.binding.file_id,digest=plan['digest']))
        return result
    monkeypatch.setattr(normal,'shared_rig',rig)
    runtime,bridge,entry,service,db,accounting,ai,_=normal.setup(monkeypatch,1,inputs=dict(memo=NOTE))
    before=deepcopy(next(u for p in service.store.load()['pages'].values()for u in p['units'].values())['candidate']['record'])
    answer=runtime.register(entry['request_id'])
    assert answer['state']=='記帳済み' and answer['financial_write_count']==3 and answer['exact_readback']
    unit=next(u for p in service.store.load()['pages'].values()for u in p['units'].values())
    assert unit['candidate']['record']==before and unit['status']=='imported'
    assert len(db.data['レシート'])==len(db.data['支出明細'])==len(db.data['取込データ'])==1
    assert bridge.read(entry['request_id'])['row'][7]=='記帳済み'
    calls=len(db.writes)
    with pytest.raises(Exception):runtime.register(entry['request_id'])
    assert len(db.writes)==calls and accounting.calls==ai.analyze_receipt.call_count==0
