"""Normal-scope maintenance never resurrects the retired legacy plan."""
from copy import deepcopy
from hashlib import sha256
import json
import pytest
from app import production_flow as flow,receipt_review_capacity_cutover as capacity
from app.drive_run_state import StateError
from app.receipt_hosted_writer import ReviewOnlyReceiptAuthority
from test_receipt_capacity_cutover import rig


def setup(monkeypatch,mode='preview'):
    native,config,args,_,_,_,db,parent,ai,plan,archive=rig(monkeypatch)
    env=dict(args['guard'].__self__.env)
    owner=env['GITHUB_REPOSITORY'].split('/')[0]
    env.update(GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(dict(review_column_cutover=config)),
        GITHUB_EVENT_NAME='workflow_dispatch',GITHUB_RUN_ATTEMPT='1',GITHUB_ACTOR=owner,GITHUB_TRIGGERING_ACTOR=owner,
        MANUAL_SCOPE='drive_receipts',MANUAL_MODE=mode,RECEIPT_HOSTED_REVIEW_BINDING='synthetic-receiver-binding',
        RECEIPT_CONFIRMATION_BINDING='synthetic-native-binding',RECEIPT_REVIEW_ONLY_PARENT_SHA256=sha256(parent.payload).hexdigest())
    whole=deepcopy(native.value);whole['receipt_hosted_v1'].pop('review_only_plan',None);native.save(whole)
    return native,config,env,db,parent,ai,plan,archive


def test_only_explicit_typed_capacity_maintenance_gets_existing_read_only_authority(monkeypatch):
    native,_,env,db,parent,ai,_,_=setup(monkeypatch)
    before=deepcopy((native.value,db.rows,parent.value))
    authority=ReviewOnlyReceiptAuthority(env,parent);authority.check()
    from app.receipt_hosted_writer import NativeReceiptWriter
    writer=NativeReceiptWriter(db,authority,clock=lambda:'Synthetic maintenance never posts')
    with pytest.raises(StateError,match='financial_write_forbidden'):
        writer.apply({},verify_intent=lambda _:pytest.fail('financial intent reached'))
    assert 'review_only_plan'not in native.value['receipt_hosted_v1']
    assert (native.value,db.rows,parent.value)==before and db.calls==ai.analyze_receipt.call_count==0


def test_normal_root_financial_on_is_still_denied_before_capacity_intent(monkeypatch):
    native,config,env,db,parent,ai,_,_=setup(monkeypatch)
    whole=deepcopy(native.value);whole['receipt_hosted_v1']['financial_write_enabled']=True;native.save(whole)
    before=deepcopy((native.value,db.rows,parent.value))
    ReviewOnlyReceiptAuthority(env,parent).check()
    with pytest.raises(StateError):capacity.preflight(native,config)
    assert (native.value,db.rows,parent.value)==before and db.calls==ai.analyze_receipt.call_count==0


@pytest.mark.parametrize('mode',['preview','apply'])
def test_capacity_child_factory_accepts_current_root_without_reinstalling_legacy_plan(monkeypatch,mode):
    from types import SimpleNamespace
    from app import receipt_hosted as hosted,receipt_confirmation_production as context,receipt_hosted_review as review
    from app import receipt_review_column_cutover as operator,google_clients as clients,receipt_parent_recovery as recovery
    native,config,env,db,parent,ai,plan,archive=setup(monkeypatch,mode)
    whole=deepcopy(native.value);whole['manifest']['sa_email']=config['backup']['sa_email']
    native.expected_digest=capacity.digest(whole['manifest']);native.save(whole)
    env['KAKEIBO_STATE_FOLDER_ID']=config['backup']['folder_id']
    env['GOOGLE_RECEIPT_OWNER_TOKEN_JSON']=json.dumps(dict(review_column_cutover=config))
    settings=SimpleNamespace(spreadsheet_id=native.spreadsheet_id,receipt_drive_folder_id='synthetic-current-inbox')
    catalog=dict(valueRanges=[dict(values=plan['catalog_rows']),dict(values=plan['request_rows'])])
    observer=SimpleNamespace(catalog=lambda:deepcopy(catalog),book_metadata=lambda:dict(spreadsheetId=config['spreadsheet_id'],sheets=[dict(properties=dict(title='確認'))]),
        registration_status=lambda _:dict(registration_enabled=True,backend_enabled=True,stopped=False))
    source=plan['cases'][0]['entry']['source'];reads=[]
    def original(url,**kwargs):
        assert url.endswith('/'+source['source_id']);reads.append(source['source_id'])
        return SimpleNamespace(status_code=200,json=lambda:dict(id=source['source_id'],trashed=False,sha256Checksum=source['sha256'],
            mimeType=source['mime_type'],version=source['version'],parents=[settings.receipt_drive_folder_id],owners=[dict(emailAddress=native.value['manifest']['owner_email'])]))
    port=SimpleNamespace(session=SimpleNamespace(get=original))
    monkeypatch.setattr(context,'open_context',lambda *_:(settings,native,db,lambda *_:pytest.fail('original download')))
    monkeypatch.setattr(hosted,'production_authority',lambda _,current:ReviewOnlyReceiptAuthority(current,parent))
    monkeypatch.setattr(review,'open_registration_observer',lambda *_:observer)
    monkeypatch.setattr(review,'_open_port',lambda *_:(port,dict(spreadsheet_id=config['spreadsheet_id'])))
    monkeypatch.setattr(clients,'read_only_sheets_service',lambda:object())
    monkeypatch.setattr(recovery,'financial_observation',lambda *_:dict(financial_sha256=capacity.digest(db.rows),financial_metadata_sha256='f'*64))
    def backup(ref,**kwargs):
        assert kwargs==dict(owner=native.value['manifest']['owner_email'],account=native.value['manifest']['sa_email'],folder=ref['folder_id'])
        return deepcopy(archive)
    monkeypatch.setattr(capacity.backup,'load',backup)
    monkeypatch.setattr(capacity,'capture',lambda current:plan if current is observer else pytest.fail('other observer'))
    seen=[]
    def cutover(current,selected,**callbacks):
        assert current is native and selected==config and callbacks['apply']==(mode=='apply')and callbacks['port']is port
        assert callbacks['load_backup'](config['backup'])==archive and callbacks['capture']()==plan
        callbacks['guard']();assert callbacks['status'](True,False)
        observation=callbacks['observe']();assert observation['sources'][source['source_id']]['sha256Checksum']==source['sha256']
        seen.append(mode);return dict(found=1,written=0,needs_review=1,unchanged=0,failure=0)
    monkeypatch.setattr(capacity,'cutover',cutover)
    before=deepcopy((native.value,db.rows,parent.value))
    assert operator.run_from_environment(settings,env,apply=mode=='apply')['written']==0
    assert seen==[mode]and reads==[source['source_id']]and 'review_only_plan'not in native.value['receipt_hosted_v1']
    assert (native.value,db.rows,parent.value)==before and db.calls==ai.analyze_receipt.call_count==0


@pytest.mark.parametrize('change',['no_config','wrong_schema','not_owner','rerun','schedule','other_scope','no_quiescence','pending_parent'])
def test_missing_or_unbound_capacity_never_extends_metadata_or_financial_authority(monkeypatch,change):
    native,config,env,db,parent,ai,_,_=setup(monkeypatch)
    if change=='no_config':env['GOOGLE_RECEIPT_OWNER_TOKEN_JSON']='{}'
    elif change=='wrong_schema':
        config['schema']='unapproved-maintenance';env['GOOGLE_RECEIPT_OWNER_TOKEN_JSON']=json.dumps(dict(review_column_cutover=config))
    elif change=='not_owner':env['GITHUB_TRIGGERING_ACTOR']='someone-else'
    elif change=='rerun':env['GITHUB_RUN_ATTEMPT']='2'
    elif change=='schedule':env.update(GITHUB_EVENT_NAME='schedule',MANUAL_SCOPE='core')
    elif change=='other_scope':env['MANUAL_SCOPE']='core'
    elif change=='no_quiescence':
        config['owner_quiescence_confirmed']=False;env['GOOGLE_RECEIPT_OWNER_TOKEN_JSON']=json.dumps(dict(review_column_cutover=config))
    else:parent.begin('receipts','e'*32)
    before=deepcopy((native.value,db.rows,parent.value))
    with pytest.raises(StateError):ReviewOnlyReceiptAuthority(env,parent).check()
    assert (native.value,db.rows,parent.value)==before and db.calls==ai.analyze_receipt.call_count==0


@pytest.mark.parametrize('mode',['preview','apply'])
def test_hosted_parent_selects_ui_only_capacity_without_claiming_financial_attempt(monkeypatch,tmp_path,mode):
    native,_,env,db,parent,ai,_,_=setup(monkeypatch,mode)
    env.pop('RECEIPT_REVIEW_ONLY_PARENT_SHA256')
    env.update(GEMINI_API_KEY='SYNTHETIC_NEVER_AI',GOOGLE_GMAIL_TOKEN_JSON='SYNTHETIC_NEVER_MAIL',BANK_AUDIT_KEY_JSON='SYNTHETIC_NEVER_BANK')
    before=deepcopy((native.value,db.rows,parent.value));payload=parent.payload;seen=[]
    def child(source,*,apply,env):
        assert source=='receipts'and apply==(mode=='apply')
        assert env['RECEIPT_REVIEW_ONLY_PARENT_SHA256']==sha256(payload).hexdigest()
        assert not set(env)&{'GEMINI_API_KEY','GOOGLE_GMAIL_TOKEN_JSON','BANK_AUDIT_KEY_JSON','RECEIPT_PARENT_ATTEMPT'}
        ReviewOnlyReceiptAuthority(env,parent).check();seen.append(source)
        return dict(found=1,written=0,needs_review=1,failure=0)
    monkeypatch.setattr(flow,'invoke',child)
    result=flow.assemble(env,tmp_path,apply=mode=='apply',bank_apply=False,ledger=parent)['receipts']()
    assert result['written']==0 and seen==['receipts']and parent.payload==payload
    assert (native.value,db.rows,parent.value)==before and db.calls==ai.analyze_receipt.call_count==0
