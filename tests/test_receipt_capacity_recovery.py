"""No-effect continuation never turns a failure label into retry authority."""
from copy import deepcopy
from hashlib import sha256
import json
import pytest
from app import receipt_review_capacity_recovery as r,receipt_review_capacity_cutover as c
from app import receipt_financial_setting as setting
from app.receipt_hosted import ReceiptOwner
from app.drive_run_state import StateError
from test_receipt_capacity_financial_pause import rig

def started(monkeypatch):
    native,paused,args,flags,db,parent,ai=rig(monkeypatch)
    setting.operate(native,paused,**args)
    config=paused['capacity_configuration'];key=c.digest(config);before=deepcopy(native.value)
    operation=dict(schema=c.SCHEMA,phase='started',config=deepcopy(config),native_before_sha256=sha256(native.payload).hexdigest(),
        unrelated_before_sha256=c.digest(dict(financial_sha256='a'*64)),cases=1)
    whole=deepcopy(before);whole.setdefault(c.HISTORY,{})[key]=deepcopy(operation);c.save(native,whole)
    approval=dict(schema=r.SCHEMA,record_digest=key,operation_digest=c.digest(operation),
        before_native_sha256=sha256(native.payload).hexdigest(),before_root_digest=c.digest(native.value),
        failed_run_id='123456789',approval_reference='Synthetic explicit no-effect continuation',
        registry_sha256=paused['observations']['registry_sha256'],peer_sha256=paused['observations']['peer_sha256'],
        unrelated_sha256=operation['unrelated_before_sha256'])
    return native,config,approval,operation,db,parent,ai

def test_requires_explicit_selection_and_recovers_exact_pre_pause_root_without_mutating_it(monkeypatch):
    native,config,approval,operation,db,parent,ai=started(monkeypatch)
    before=deepcopy((native.value,native.payload,db.rows,parent.payload))
    with pytest.raises(StateError):ReceiptOwner(native).read()
    with pytest.raises(StateError):c.preflight(native,config)
    assert r.selection({},config)is None
    assert r.selection(dict(GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps({r.KEY:approval})),config)==approval
    assert r.original(native,config,approval)==operation
    c.preflight(native,config,recovery=approval)
    assert (native.value,native.payload,db.rows,parent.payload)==before
    assert db.calls==ai.analyze_receipt.call_count==0

@pytest.mark.parametrize('field',['record_digest','operation_digest','before_native_sha256','before_root_digest','registry_sha256','peer_sha256','unrelated_sha256','failed_run_id'])
def test_wrong_binding_or_failure_record_is_rejected_before_effects(monkeypatch,field):
    native,config,approval,*_=started(monkeypatch);before=deepcopy((native.value,native.payload))
    approval[field]='0'*64
    with pytest.raises(StateError):r.original(native,config,approval)
    assert (native.value,native.payload)==before

@pytest.mark.parametrize('fault',['old_fence','old_request','extra_root','already_recovering','wrong_phase','wrong_config','financial_on'])
def test_caller_updated_hashes_cannot_hide_old_root_drift_or_an_uncertain_continuation(monkeypatch,fault):
    native,config,approval,*_=started(monkeypatch);whole=deepcopy(native.value);key=c.digest(config)
    if fault=='old_fence':whole['receipt_hosted_v1']['stopped']=True
    elif fault=='old_request':next(iter(whole['receipt_hosted_v1']['requests'].values()))['state']='started'
    elif fault=='extra_root':whole['unexpected_unrelated_change']='retained'
    elif fault=='already_recovering':whole[c.HISTORY][key]['recovery']=dict(phase='started')
    elif fault=='wrong_phase':whole[c.HISTORY][key]['phase']='verified'
    elif fault=='wrong_config':whole[c.HISTORY][key]['config']['approval_reference']='Other operation'
    else:whole['receipt_hosted_v1']['financial_write_enabled']=True
    c.save(native,whole);approval.update(before_native_sha256=sha256(native.payload).hexdigest(),
        before_root_digest=c.digest(native.value),operation_digest=c.digest(whole[c.HISTORY][key]))
    before=deepcopy((native.value,native.payload))
    with pytest.raises(StateError):r.original(native,config,approval)
    assert (native.value,native.payload)==before

def test_full_unrelated_and_registry_observations_remain_required(monkeypatch):
    _,_,approval,*_=started(monkeypatch)
    observation=dict(financial_sha256='a'*64,registry_sha256=approval['registry_sha256'])
    r.observe(observation,approval)
    for key in ('financial_sha256','registry_sha256'):
        changed=dict(observation);changed[key]='9'*64
        with pytest.raises(StateError):r.observe(changed,approval)

def test_recovery_cannot_coexist_with_other_active_maintenance(monkeypatch):
    _,config,approval,*_=started(monkeypatch)
    for key in ('review_column_restore','review_column_refresh','review_pdf_draft_refresh','review_column_no_effect','review_normal_financial_setting','review_only_plan'):
        with pytest.raises(StateError):r.selection(dict(GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps({r.KEY:approval,key:{}})),config)


@pytest.mark.parametrize('mode',['preview','apply'])
def test_actual_scan_entry_accepts_only_bound_recovery_without_ai_or_native_mutation(monkeypatch,tmp_path,mode):
    from app import receipt_review_column_cutover as operator,receipt_confirmation_production as context
    native,config,approval,*_=started(monkeypatch)
    target=tmp_path/'scan.json'
    env=dict(GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(dict(review_column_cutover=config,**{r.KEY:approval})),
        GITHUB_EVENT_NAME='workflow_dispatch',GITHUB_RUN_ATTEMPT='1',GITHUB_REPOSITORY='owner/repo',
        GITHUB_ACTOR='owner',GITHUB_TRIGGERING_ACTOR='owner',MANUAL_SCOPE='drive_receipts',MANUAL_MODE=mode,
        RECEIPT_HOSTED_REVIEW_BINDING='synthetic-existing-binding',RECEIPT_REVIEW_ONLY_PARENT_SHA256='a'*64,
        RECEIPT_SCAN_PLAN=str(target))
    monkeypatch.setattr(context,'open_context',lambda current,apply:(None,native,None,None)
        if current is env and apply is False else pytest.fail('unexpected native writer'))
    before=deepcopy((native.value,native.payload))
    assert operator.prepare_scan(env)['written']==0
    assert json.loads(target.read_text())==dict(sources=[],multipage_sources=[],hosted_receipts=True,review_only=True)
    assert (native.value,native.payload)==before
