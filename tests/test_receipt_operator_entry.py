"""Actual parent invoke/sanitization + real store/Script, synthetic and offline."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from app import production_flow as flow,receipt_validation_reconciliation as d
from app.drive_run_state import StateError
from app.receipt_hosted import KEY
from test_receipt_validation_reconciliation import rig


def factory(monkeypatch,native,record,args,db,parent):
    from app import receipt_hosted as h,receipt_confirmation_production as context,receipt_hosted_review as review
    from app import google_clients as clients,receipt_parent_recovery as recovery,receipt_purpose_owner as purposes
    from app.receipt_hosted_writer import ReviewOnlyReceiptAuthority
    env=dict(GITHUB_ACTIONS='true',GITHUB_REF='refs/heads/main',GITHUB_REPOSITORY='tmoriuchi1401-source/kakeibo-ai',
        KAKEIBO_PRODUCTION_ENABLED='true',KAKEIBO_VALIDATED_MAIN_SHA='b'*40,GITHUB_SHA='b'*40,
        RUNNER_ENVIRONMENT='github-hosted',RUNNER_OS='Linux',KAKEIBO_LEGACY_DISABLED='true',
        WORKFLOW_REF='tmoriuchi1401-source/kakeibo-ai/.github/workflows/kakeibo-production.yml@refs/heads/main',
        WORKFLOW_SHA='b'*40,GITHUB_EVENT_NAME='workflow_dispatch',GITHUB_RUN_ATTEMPT='1',
        GITHUB_ACTOR='tmoriuchi1401-source',GITHUB_TRIGGERING_ACTOR='tmoriuchi1401-source',
        RECEIPT_CONFIRMATION_BINDING='synthetic-native-binding',RECEIPT_HOSTED_REVIEW_BINDING='synthetic-owner-binding',
        RECEIPT_REVIEW_ONLY_PARENT_SHA256=sha256(parent.payload).hexdigest(),
        GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(dict(refresh_token='PRIVATE_REFRESH',
            review_only_plan=native.value[KEY]['review_only_plan'],review_validation_reconciliation=record)))
    settings=SimpleNamespace(spreadsheet_id=native.spreadsheet_id,receipt_drive_folder_id='ordinary-inbox')
    opened=[]
    def verify(source,folder):
        assert folder==native.value['manifest']['folder_id'] and folder!='ordinary-inbox'
        return dict(version=source['version'])
    def open_context(current,apply):
        opened.append(apply);return settings,native,db,verify
    monkeypatch.setattr(context,'open_context',open_context)
    monkeypatch.setattr(h,'production_authority',lambda _,current:ReviewOnlyReceiptAuthority(current,parent))
    monkeypatch.setattr(review,'open_registration_observer',lambda *a:a[-1])
    monkeypatch.setattr(review,'_open_port',lambda *_:(args['port'],{}))
    service=purposes.NativePurposeServices(legacy=dict(db=db,readers=db,owner_check=lambda _:True,
        verify=lambda source:verify(source,purposes.review_source_folder(settings,native,env,source))))
    monkeypatch.setattr(purposes,'open_services',lambda *_:service)
    monkeypatch.setattr(h,'pdf_source_unowned',lambda *_:True)
    monkeypatch.setattr(clients,'read_only_drive_service',lambda:object())
    monkeypatch.setattr(clients,'read_only_sheets_service',lambda:object())
    monkeypatch.setattr(recovery,'observation',lambda *_,expected_stop=False:args['observe'](expected_stop))
    return env,settings,opened


def test_real_parent_scan_and_receipt_child_finish_claim_without_credential_relay(monkeypatch,tmp_path):
    native,record,args,port,db,parent,ai,calls,_=rig(monkeypatch)
    env,settings,opened=factory(monkeypatch,native,record,args,db,parent)
    unrelated=('GEMINI_API_KEY','GOOGLE_GMAIL_TOKEN_JSON','BANK_PDF_RECURRING_AUTHORITY_JSON',
        'AUPAY_CARD_RECURRING_AUTHORITY_JSON','BANK_AUDIT_KEY_JSON','AUPAY_CARD_AUDIT_KEY_JSON')
    env.update({k:'PRIVATE_OTHER' for k in unrelated});env['GITHUB_STEP_SUMMARY']='PRIVATE_SUMMARY'
    seen=[];before=deepcopy(db.rows);raw=parent.payload;ui=deepcopy(port.state['ui']);node_run=flow.subprocess.run
    def child(command,**kwargs):
        if command[0]=='node':return node_run(command,**kwargs)
        seen.append(command);current=kwargs['env']
        assert command[2:]==['app.production_source','receipts','apply']
        assert all(k not in current for k in unrelated) and 'GITHUB_STEP_SUMMARY' not in current
        assert json.loads(current['GOOGLE_RECEIPT_OWNER_TOKEN_JSON'])['refresh_token']=='PRIVATE_REFRESH'
        assert json.loads(Path(current['RECEIPT_SCAN_PLAN']).read_bytes())==dict(sources=[],multipage_sources=[],hosted_receipts=True,review_only=True)
        result=d.run_from_environment(settings,current)
        return SimpleNamespace(returncode=0,stdout=json.dumps(result),stderr='')
    monkeypatch.setattr(flow.subprocess,'run',child)
    result=flow.assemble(env,tmp_path,apply=True,bank_apply=False,ledger=parent)['receipts']()
    assert len(seen)==1 and opened==[False,True] and calls==['apply','finish'] and result['written']==0
    assert db.rows==before and db.calls==ai.analyze_receipt.call_count==0 and parent.transport.read()==raw and port.state['ui']==ui
    assert native.value[KEY]['requests'][record['entry']['request_id']]['state']=='complete'


def test_actual_sanitized_confirmation_child_cannot_consume_private_operator_record(monkeypatch):
    from app import receipt_confirmation_production as context
    native,record,args,port,db,parent,ai,calls,_=rig(monkeypatch)
    env,settings,opened=factory(monkeypatch,native,record,args,db,parent)
    before=deepcopy((native.value,port.state,db.rows,parent.payload));seen=[]
    def child(command,**kwargs):
        current=kwargs['env'];seen.append(command)
        assert 'GOOGLE_RECEIPT_OWNER_TOKEN_JSON' not in current and d.configuration(current) is None
        with pytest.raises(StateError,match='unknown_no_retry'):context.execute(current,True)
        return SimpleNamespace(returncode=1,stdout='{}',stderr='')
    monkeypatch.setattr(flow.subprocess,'run',child)
    with pytest.raises(StateError):flow.invoke('receipt_confirmation',apply=True,env=env)
    assert len(seen)==1 and opened==[True] and calls==[]
    assert (native.value,port.state,db.rows,parent.payload)==before


@pytest.mark.parametrize('fault',['native','file','parent','financial','other_started','missing_binding','missing_parent'])
def test_parent_operator_preflight_denies_before_any_subprocess_or_state_effect(monkeypatch,fault):
    native,record,args,port,db,parent,ai,calls,_=rig(monkeypatch)
    env,settings,opened=factory(monkeypatch,native,record,args,db,parent)
    if fault=='native':record['native_sha256']='f'*64
    elif fault=='file':record['native_file_id']='wrong-native-state'
    elif fault=='parent':env['RECEIPT_REVIEW_ONLY_PARENT_SHA256']='f'*64
    elif fault=='financial':native.value[KEY]['financial_write_enabled']=True
    elif fault=='other_started':native.value[KEY]['requests']['other']=deepcopy(record['before_request'])
    elif fault=='missing_binding':env.pop('RECEIPT_HOSTED_REVIEW_BINDING')
    else:env.pop('RECEIPT_REVIEW_ONLY_PARENT_SHA256')
    token=json.loads(env['GOOGLE_RECEIPT_OWNER_TOKEN_JSON']);token['review_validation_reconciliation']=record;env['GOOGLE_RECEIPT_OWNER_TOKEN_JSON']=json.dumps(token)
    before=deepcopy((native.value,port.state,db.rows,parent.payload));processes=[]
    monkeypatch.setattr(flow.subprocess,'run',lambda *a,**kw:processes.append(a))
    with pytest.raises(StateError):flow.invoke('receipts',apply=True,env=env)
    assert processes==calls==[] and (native.value,port.state,db.rows,parent.payload)==before


@pytest.mark.parametrize('other',['review_draft_reconciliation','receipt_parent_reconciliation','ordinary'])
def test_other_operator_and_ordinary_paths_do_not_select_validation_scan(monkeypatch,other):
    env=dict(GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps({other:dict(synthetic=True)}))
    assert d.prepare_scan(env) is None


@pytest.mark.parametrize('source',['receipt_confirmation','receipt_reimport'])
@pytest.mark.parametrize('apply',[True,False])
def test_confirmation_and_reimport_still_receive_no_owner_ai_or_financial_credentials(monkeypatch,source,apply):
    seen=[]
    def child(command,**kwargs):seen.append(kwargs['env']);return SimpleNamespace(returncode=0,stdout='{"written":0}',stderr='')
    monkeypatch.setattr(flow.subprocess,'run',child)
    keys=('GOOGLE_RECEIPT_OWNER_TOKEN_JSON','GOOGLE_GMAIL_TOKEN_JSON','BANK_PDF_RECURRING_AUTHORITY_JSON',
        'AUPAY_CARD_RECURRING_AUTHORITY_JSON','BANK_AUDIT_KEY_JSON','AUPAY_CARD_AUDIT_KEY_JSON')
    env={k:'PRIVATE' for k in keys};env['GEMINI_API_KEY']='PRIVATE_AI'
    env['GOOGLE_RECEIPT_OWNER_TOKEN_JSON']=json.dumps(dict(refresh_token='PRIVATE'))
    flow.invoke(source,apply=apply,env=env)
    assert all(k not in seen[0] for k in keys)
    assert ('GEMINI_API_KEY' in seen[0])==(source=='receipt_reimport' and apply)
