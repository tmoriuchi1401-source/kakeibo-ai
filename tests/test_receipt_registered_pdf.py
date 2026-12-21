"""Real owner RPC codec -> actual column Script -> native item validator."""
from copy import deepcopy
import json
from types import SimpleNamespace

import pytest

from app.drive_run_state import StateError
from app.page_receipt_model import digest
from app.receipt_hosted_review import OwnerReviewPort
from app.receipt_purpose_owner import make_pdf_case
from app import receipt_review_layout as layout
from test_receipt_pdf_review import setup_pdf,PDF_RAW
from test_receipt_column_layout import ColumnScriptReview
from test_receipt_hosted_connection import hosted


def setup(monkeypatch,count=38,*,require_structure=False,extra_issue=None,edits=None,capacity=layout.MAX_ITEMS):
    runtime,transport,ai,old,accounting,args,parent,service,_,db,meta=setup_pdf(monkeypatch,'pdf_accounting',item_count=count)
    # The old in-memory fixture predates owner-bound manifests. Retain its
    # actual store validator/digest instead of mocking that production check.
    from app.receipt_reimport_production import digest as manifest_digest
    value=deepcopy(runtime.owner.store.value)
    value['manifest']['owner_email']='synthetic-owner@example.invalid'
    runtime.owner.store.expected_digest=manifest_digest(value['manifest'])
    runtime.owner.store.save(value)
    owner=runtime.owner.store.value['manifest']['owner_email']
    meta['owners']=[dict(emailAddress=owner)];service.config['owner_digest']=digest(owner)
    service.read_categories=db.categories
    if require_structure:
        from app.receipt_item_review import prepare,card
        from app.receipt_item_confirmation import annotated
        from app.models import ReceiptResult
        value=service.store.load();page=next(r for r in value['pages'].values() if r['units']);unit=next(iter(page['units'].values()))
        legacy=deepcopy(unit['candidate']['record']['legacy']);legacy['hard_issues'].append('reread_item_structure_changed')
        if extra_issue:legacy['hard_issues'].append(extra_issue)
        legacy.pop('candidate_digest');legacy['candidate_digest']=digest(legacy)
        reading=ReceiptResult.model_validate(legacy['parsed'])
        record=annotated(prepare(legacy,db.categories()),[reading,reading.model_copy(deep=True)],db.categories())
        unit['candidate'].update(record=record,view=card(record,categories=db.categories()))
        value['generation']+=1;service.store.save(value)
    bridge=ColumnScriptReview(capacity);bridge.state['config']=dict(old.state['config'],owner_email=owner)
    config=json.loads(bridge.state['properties']['RECEIPT_REVIEW_CONFIG_JSON']);config.update(bridge.state['config'])
    bridge.state['properties']['RECEIPT_REVIEW_CONFIG_JSON']=json.dumps(config)
    monkeypatch.setattr('test_receipt_column_layout.RAW',PDF_RAW)
    runtime.review=bridge
    uid=next(uid for r in service.store.load()['pages'].values() for uid in r['units'])
    entry=make_pdf_case(service,'pdf_accounting',uid);runtime.stage_native(entry)
    values,items=edits(entry) if edits else ({},{})
    bridge.register_case(entry,dict(action='原本と全商品を確認',**values),items)
    class Session:
        def post(self,url,**kwargs):
            assert kwargs['allow_redirects'] is False and kwargs['json']['function']=='receiptHostedBackend'
            answer=bridge.call(hosted(**kwargs['json']['parameters'][0]))
            return SimpleNamespace(status_code=200,json=lambda:dict(done=True,response={
                '@type':'type.googleapis.com/google.apps.script.v1.ExecutionResponse','result':answer}))
    status=bridge.status();binding=status['binding']
    port=OwnerReviewPort(Session(),binding['script_id'],'synthetic-deployment-id')
    port.binding=dict(binding,deployment_id=port.deployment_id)
    runtime.review=port
    return runtime,bridge,entry,service,db,accounting,ai,parent


def test_registered_quantity_and_explicit_external_tax_use_existing_validator_without_writes(monkeypatch):
    def edits(entry):
        cells=json.loads(entry['native_snapshot_json'])['items_view']['cells'][:9]
        cells[1]=2
        return dict(amount=4104,memo='原本の外税：税抜3800円／税率8%／税額304円／税込4104円'),{0:cells}
    runtime,bridge,entry,service,db,accounting,ai,parent=setup(monkeypatch,38,require_structure=True,edits=edits)
    before=deepcopy((service.store.load(),db.data,parent.value));frozen=runtime.review.read(entry['request_id'])['row'][:7]
    assert service.validate(json.loads(frozen[5]),entry)['state']=='保留'
    result=runtime.register(entry['request_id'])
    assert result['state']=='検証済み・未記帳' and result['issues']==[] and result['financial_write_count']==0
    from app.receipt_registered_pdf import validate
    row=runtime.review.read(entry['request_id'])['row'];proposal=validate(runtime,entry['request_id'],entry,row)['native_proposal']
    assert len(proposal['snapshot']['items'])==38
    assert proposal['snapshot']['items'][0]['quantity']==2
    assert proposal['validation']['item_sum']==4104
    assert len(proposal['validation']['parsed']['items'])==39
    assert proposal['validation']['parsed']['items'][-1]['amount']==304
    assert proposal['unit_binding']['item_identities']==json.loads(entry['native_snapshot_json'])['items_view']['item_ids']
    from app.receipt_item_confirmation import ConfirmedItems
    from app.receipt_pdf_items import to_native_snapshot
    proof=ConfirmedItems(**proposal['registration_evidence']['confirmation'])
    unit=next(u for page in service.store.load()['pages'].values() for u in page['units'].values())
    view=json.loads(entry['native_snapshot_json'])['items_view']
    inputs=deepcopy(json.loads(frozen[5])['inputs'])
    for field in ('quantity','memo'):
        changed=deepcopy(inputs)
        if field=='quantity':changed['items'][1]=3
        else:changed['note']+='。変更後のメモ'
        with pytest.raises(StateError,match='registered_confirmation_changed'):
            to_native_snapshot(view['unit_id'],unit,view['digest'],changed,db.categories(),confirmation=proof)
    assert runtime.review.read(entry['request_id'])['row'][:7]==frozen
    assert (service.store.load(),db.data,parent.value)==before
    assert not db.writes and accounting.calls==ai.analyze_receipt.call_count==0
    assert bridge.calls.count('claim')==bridge.calls.count('finish')==1
    with pytest.raises(StateError,match='registration_binding'):runtime.register(entry['request_id'])


@pytest.mark.parametrize('count',[1,8,9,38,40])
@pytest.mark.parametrize('capacity',[layout.PRIOR_ITEMS,layout.MAX_ITEMS])
def test_one_real_registration_uses_native_ids_and_preserves_all_business_state(monkeypatch,count,capacity):
    runtime,bridge,entry,service,db,accounting,ai,parent=setup(monkeypatch,count,capacity=capacity)
    before=deepcopy((service.store.load(),db.data,parent.value));frozen=deepcopy(runtime.review.read(entry['request_id'])['row'][:7])
    result=runtime.register(entry['request_id'])
    assert result['state']=='検証済み・未記帳' and result['financial_write_count']==0 and result['posting_authority'] is False
    assert runtime.review.read(entry['request_id'])['row'][:7]==frozen
    assert bridge.calls.count('claim')==bridge.calls.count('finish')==1
    assert len(json.loads(frozen[5])['inputs']['items'])==capacity*layout.ITEM_WIDTH
    assert (service.store.load(),db.data,parent.value)==before
    assert accounting.calls==ai.analyze_receipt.call_count==len(db.writes)==0
    with pytest.raises(StateError,match='registration_binding'):runtime.register(entry['request_id'])
    assert bridge.calls.count('claim')==1


@pytest.mark.parametrize('change',['binding','owner','frozen','timestamp','native_source'])
def test_wrong_owner_frozen_or_native_evidence_never_creates_a_native_intent(monkeypatch,change):
    runtime,bridge,entry,service,db,accounting,ai,parent=setup(monkeypatch,1)
    before=deepcopy((service.store.load(),db.data,parent.value))
    if change=='binding':runtime.review.binding['script_id']='other-script-id'
    elif change=='owner':runtime.review.binding['owner_email']='other@synthetic.invalid'
    elif change=='timestamp':bridge.state['requests'][1][9]='not-a-server-timestamp'
    elif change=='native_source':service.read_metadata=lambda _:dict(id='other-source')
    else:
        original=runtime.review.read
        def read(rid):
            value=original(rid)
            if value['row'][7]=='検証中':value['row'][6]='0'*64
            return value
        runtime.review.read=read
    if change=='native_source':
        result=runtime.register(entry['request_id'])
        assert result['state']=='保留' and result['issues']==['native_snapshot_changed'] and result['financial_write_count']==0
    else:
        with pytest.raises(StateError):runtime.register(entry['request_id'])
    assert (service.store.load(),db.data,parent.value)==before
    assert not db.writes and accounting.calls==ai.analyze_receipt.call_count==0


def test_actual_registered_full_structure_reaches_existing_validator_without_pseudo_proof(monkeypatch):
    runtime,bridge,entry,service,db,accounting,ai,parent=setup(monkeypatch,38,require_structure=True)
    frozen=runtime.review.read(entry['request_id']);snapshot=json.loads(frozen['row'][5])
    assert service.validate(snapshot,entry)['state']=='保留'
    before=deepcopy(service.store.load())
    result=runtime.register(entry['request_id'])
    assert result['state']=='検証済み・未記帳' and result['issues']==[] and result['financial_write_count']==0
    assert service.store.load()==before and not db.writes and bridge.calls.count('claim')==1 and bridge.calls.count('rearm')==0


def test_full_structure_registration_cannot_clear_unrelated_native_gate(monkeypatch):
    runtime,bridge,entry,service,db,accounting,ai,parent=setup(monkeypatch,8,require_structure=True,extra_issue='settlement_classification_required')
    before=deepcopy(service.store.load())
    result=runtime.register(entry['request_id'])
    assert result['state']=='保留' and result['issues']==['native_validation_required'] and result['financial_write_count']==0
    assert service.store.load()==before and not db.writes and bridge.calls.count('claim')==1


def test_completed_validation_can_be_observed_without_reclaim_rearm_or_native_mutation(monkeypatch):
    from app.receipt_registered_pdf import validate
    runtime,bridge,entry,service,db,accounting,ai,parent=setup(monkeypatch,38,require_structure=True)
    runtime.register(entry['request_id'])
    row=runtime.review.read(entry['request_id'])['row']
    before=deepcopy((runtime.owner.store.value,runtime.owner.store.payload,service.store.load(),db.data,parent.value))
    result=validate(runtime,entry['request_id'],entry,row)
    proof=result['native_proposal']['registration_evidence']
    assert proof['confirmation']['request_id']==entry['request_id'] and proof['confirmation']['actor_id']==digest(runtime.review.binding['owner_email'])
    assert proof['evidence']['registration_snapshot_digest']==row[6] and len(result['native_proposal']['snapshot']['items'])==38
    assert result['posting_authority'] is proof['financial_authority'] is proof['ai_authority'] is False
    assert (runtime.owner.store.value,runtime.owner.store.payload,service.store.load(),db.data,parent.value)==before
    assert bridge.calls.count('claim')==bridge.calls.count('finish')==1 and bridge.calls.count('rearm')==0 and not db.writes
