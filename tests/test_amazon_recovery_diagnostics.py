"""Observe why a guard denied, never reinterpret comparison failures as success."""
from copy import deepcopy
import json
import pytest
from app import amazon_recovery_diagnostics as diag
from app import amazon_pending_recovery as base
from app.aupay_card_window_preview import ReadOnlyState,Stop
from app.drive_run_state import StateBinding,StateError
from test_amazon_pending_recovery import case

@pytest.mark.parametrize('code',list(diag.CHILD_CODES))
def test_nested_fixed_codes_are_distinct_without_exception_text(code):
    error=Stop(code)
    with pytest.raises(Stop) as caught:
        diag.checked('financial',lambda:(_ for _ in ()).throw(error))
    safe=diag.failure_summary(caught.value)
    assert safe['guard_code']==diag.CHILD_CODES[code] and safe['guard_context']=='financial'

@pytest.mark.parametrize('code',list(diag.LEDGER_CODES))
def test_existing_parent_reconciliation_api_guards_have_fixed_codes(code):
    safe=diag.failure_summary(StateError(code))
    assert safe['guard_code']==diag.LEDGER_CODES[code] and safe['exception_class']=='state_error'

@pytest.mark.parametrize('error',[Stop('private@example.invalid TOKEN HTTP BODY'),StateError('private@example.invalid TOKEN HTTP BODY'),ValueError('private@example.invalid TOKEN HTTP BODY')])
def test_external_text_and_injected_attributes_are_never_diagnostic_values(error):
    error.recovery_guard_code='TOKEN';error.recovery_context='private@example.invalid';error.metadata_fields=('id','TOKEN','private@example.invalid')
    text=json.dumps(diag.failure_summary(error))
    assert 'TOKEN' not in text and 'private@' not in text and 'HTTP BODY' not in text
    assert diag.failure_summary(error)['guard_code']=='AR_EXTERNAL_FAILURE'

def test_unknown_require_code_is_redacted():
    with pytest.raises(StateError) as caught:diag.require(False,code='SECRET')
    assert diag.failure_summary(caught.value)['guard_code']=='AR_UNSPECIFIED'

@pytest.mark.parametrize('value',[['SECRET'],{'private@example.invalid':'TOKEN'}])
def test_malformed_external_diagnostic_attributes_cannot_break_safe_error_output(value):
    error=ValueError('HTTP BODY SECRET');error.recovery_guard_code=value;error.recovery_context=value
    safe=diag.failure_summary(error)
    assert safe['guard_code']=='AR_EXTERNAL_FAILURE' and 'guard_context' not in safe
    assert 'SECRET' not in json.dumps(safe) and 'private@' not in json.dumps(safe)

def test_acl_permission_order_is_still_a_rejection_not_canonicalized():
    a={'permissions':[{'id':'synthetic-a'},{'id':'synthetic-b'}]};b={'permissions':list(reversed(a['permissions']))}
    actual={k:base.digest(k) for k in base.PROTECTION};expected=deepcopy(actual)
    actual['acl']=base.digest(a);expected['acl']=base.digest(b)
    with pytest.raises(StateError) as caught:diag.protection_match(actual,expected,'AR_RECHECK')
    assert diag.failure_summary(caught.value)['guard_code']=='AR_RECHECK_PROTECTION_ACL'

@pytest.mark.parametrize('changed',['version','modifiedTime','size','md5Checksum'])
def test_real_readonly_observer_retains_metadata_race_guard_and_safe_field_names(changed):
    binding=StateBinding('amazon_gmail','synthetic-sheet','synthetic-folder','synthetic-file')
    metadata=dict(id=binding.file_id,parents=[binding.folder_id],trashed=False,mimeType='application/json',version='1',modifiedTime='synthetic',size='2',md5Checksum='synthetic')
    calls=[]
    class Request:
        def __init__(self,value):self.value=value
        def execute(self,**kwargs):return self.value
    class Drive:
        def files(self):return self
        def get(self,**kwargs):
            calls.append(1);value=deepcopy(metadata)
            if len(calls)==2:value[changed]='changed'
            return Request(value)
        def get_media(self,**kwargs):return Request(b'{}')
    with pytest.raises(Stop) as caught:
        diag.checked('observe_initial_amazon_gmail',ReadOnlyState(Drive(),binding).observe)
    safe=diag.failure_summary(caught.value)
    assert safe['guard_code']=='AR_STATE_METADATA_CHANGED_DURING_READ' and safe['metadata_mismatch_fields']==[changed]

def test_metadata_race_reproduces_partial_failure_shape_without_claiming_historical_cause(case):
    original=case[3]
    def observe():
        snap=original()
        if case[6]['observations']==5:
            error=Stop('state_changed_during_read');error.metadata_fields=('version',)
            return diag.checked('observe_repeat_amazon_gmail',lambda:(_ for _ in ()).throw(error))
        return snap
    report={}
    with pytest.raises(Stop) as caught:
        base.recover(case[0],case[1],case[2],observe,lambda:None,mode='release',writer_factory=case[4],report=report)
    assert report['stage']=='amazon_gmail_independent_readback' and report['amazon_gmail']=='attempted_unknown'
    assert report['production_run']=='not_attempted' and case[2]['amazon_gmail'].writes==1 and case[2]['production_run'].writes==0
    assert diag.failure_summary(caught.value)['guard_code']=='AR_STATE_METADATA_CHANGED_DURING_READ'

def test_existing_main_reports_fixed_error_and_context_without_body(monkeypatch,capsys):
    def fail(*args):
        return diag.checked('financial',lambda:(_ for _ in ()).throw(Stop('financial_collection_incomplete')))
    monkeypatch.setattr(base,'run',fail)
    with pytest.raises(SystemExit):base.main()
    report=json.loads(capsys.readouterr().out)
    assert report['guard_code']=='AR_FINANCIAL_COLLECTION_INCOMPLETE' and report['guard_context']=='financial'
    assert report['http_status'] is None and not report['partial_or_unknown']
