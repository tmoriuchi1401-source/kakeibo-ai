"""A restriction on the existing intake; never source or money authority."""
from copy import deepcopy
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.drive_receipts import receipt_intake_exclusions, receipt_batch


def scope():
    return dict(schema='receipt-intake-suppression-v1',excluded=['synthetic-closed-source'],
        only=[dict(id='synthetic-fixed-source',version='9',sha256Checksum='a'*64,size='123',mimeType='image/png')])


def test_newly_arriving_source_is_suppressed_without_becoming_authority():
    selected=scope();target=selected['only'][0]
    files=[dict(id='synthetic-arrived-before-target',mimeType='image/png'),deepcopy(target),
           dict(id='synthetic-arrived-after-target',mimeType='application/pdf')]
    suppressed=receipt_intake_exclusions(json.dumps(selected),files=files)
    assert receipt_batch(files,'3',excluded=suppressed)==[target]
    assert receipt_intake_exclusions('["synthetic-closed-source"]',files=files)=={'synthetic-closed-source'}


@pytest.mark.parametrize('field,value',[('version','10'),('sha256Checksum','b'*64),('size','124'),('mimeType','application/pdf')])
def test_changed_target_is_not_read_or_substituted(field,value):
    selected=scope();target=deepcopy(selected['only'][0]);target[field]=value
    with pytest.raises(ValueError,match='^receipt_intake_scope_changed$'):
        receipt_intake_exclusions(json.dumps(selected),files=[target])


@pytest.mark.parametrize('files',[[],[scope()['only'][0],scope()['only'][0]]])
def test_missing_or_duplicate_target_stops(files):
    with pytest.raises(ValueError,match='^receipt_intake_scope_changed$'):
        receipt_intake_exclusions(json.dumps(scope()),files=files)


@pytest.mark.parametrize('fault',['schema','empty','extra','duplicate','excluded','version','size','checksum'])
def test_invalid_restriction_is_rejected_before_intake(fault):
    value=scope()
    if fault=='schema':value['schema']='unknown'
    elif fault=='empty':value['only']=[]
    elif fault=='extra':value['only'][0]['authority']=True
    elif fault=='duplicate':value['only']*=2
    elif fault=='excluded':value['excluded'].append(value['only'][0]['id'])
    elif fault=='version':value['only'][0]['version']='0'
    elif fault=='size':value['only'][0]['size']=123
    elif fault=='checksum':value['only'][0]['sha256Checksum']='invalid'
    with pytest.raises(ValueError,match='^receipt_intake_exclusions_invalid$'):
        receipt_intake_exclusions(json.dumps(value))


@pytest.mark.parametrize('changed',[False,True])
@pytest.mark.parametrize('classification',['normal','medical','sensitive_unknown'])
def test_existing_preflight_then_normal_link_writer_and_readback(monkeypatch,tmp_path,changed,classification):
    from test_receipt_purchase_link import ready
    from app import receipt_confirmation_production as preparation,drive_receipts as drive
    runtime,ai,port,db,source,raw,expense,payment=ready(monkeypatch)
    settings=SimpleNamespace(spreadsheet_id=runtime.owner.store.spreadsheet_id,
        receipt_drive_folder_id=port.state['config']['folder_id'],processed_drive_folder_id='synthetic-processed-folder')
    observed=dict(id=source['source_id'],name='Synthetic fixed receipt',mimeType=source['mime_type'],version=source['version'],
        sha256Checksum=source['sha256'],size=str(len(raw)),parents=[settings.receipt_drive_folder_id],trashed=False)
    expected={k:observed[k] for k in ('id','version','sha256Checksum','size','mimeType')}
    expected['expected_purchase']=dict(expense_id=expense[0],amount=expense[4])
    files=[dict(id='synthetic-new-unapproved-source',mimeType='image/png'),deepcopy(observed)]
    if changed:files[1]['version']='2'
    reader=Mock();reader.files().list().execute.return_value=dict(files=files)
    reader.files().get().execute.side_effect=lambda **kw:deepcopy(port.flags['drive_metadata_by_id'][source['source_id']])
    download=Mock(side_effect=lambda sid,*_:raw if sid==source['source_id'] else pytest.fail('Unexpected source read'))
    monkeypatch.setattr('app.google_clients.read_only_drive_service',lambda:reader)
    monkeypatch.setattr('app.google_clients.download_drive_file',download)
    monkeypatch.setattr(preparation,'open_context',lambda *_,**_kw:(settings,runtime.owner.store,db,lambda *_:deepcopy(observed)))
    monkeypatch.setattr(preparation,'evaluate_receipt_privacy',lambda *_:SimpleNamespace(classification=classification,gemini_allowed=classification=='normal'))
    monkeypatch.setattr('app.receipt_hosted.production_authority',lambda *_:runtime.writer.authority)
    path=tmp_path/'scan.json'
    env=dict(RECEIPT_SCAN_PLAN=str(path),RECEIPT_HOSTED_REVIEW_BINDING='synthetic-existing-binding',
        RECEIPT_PARENT_ATTEMPT=runtime.writer.authority.attempt,
        RECEIPT_INTAKE_EXCLUDED_SOURCE_IDS=json.dumps(dict(schema='receipt-intake-suppression-v1',excluded=[],only=[expected])))
    before=runtime.owner.store.transport.read();ledger=deepcopy(db.rows)
    if changed:
        with pytest.raises(ValueError,match='^receipt_intake_scope_changed$'):preparation.execute(env,True)
        assert not path.exists() and not download.called and db.calls==ai.analyze_receipt.call_count==0
        assert runtime.owner.store.transport.read()==before and db.rows==ledger
        return
    result=preparation.execute(env,True);assert result['written']==0 and db.calls==0
    download.assert_called_once()
    if classification!='normal':
        assert json.loads(path.read_text())['sources']==[] and ai.analyze_receipt.call_count==0
        assert db.rows==ledger
        reader.files().update.assert_not_called()
        return
    scan=json.loads(path.read_text());assert [s['source_id'] for s in scan['sources']]==[source['source_id']]
    from app.receipt_hosted import open_pipeline
    runtime=open_pipeline(settings,runtime.pipeline,[source],dict(RUNNER_ENVIRONMENT='github-hosted',RUNNER_OS='Linux',
        RECEIPT_INTAKE_EXCLUDED_SOURCE_IDS=env['RECEIPT_INTAKE_EXCLUDED_SOURCE_IDS']),native_apply=True)
    runtime.writer.readers=db
    monkeypatch.setattr(drive,'drive_service',lambda:reader)
    _,answer=drive.process_inbox(settings.receipt_drive_folder_id,runtime,settings.processed_drive_folder_id,approved_sources=scan['sources'])[0]
    assert answer['status']=='imported' and answer['exact_readback'] and answer['linked_expense_id']==expense[0]
    assert answer['spending_delta']==answer['additional_expense_rows']==0 and db.calls==2
    assert db.rows['支出明細']==ledger['支出明細']
    reader.files().update.assert_not_called()
    before=deepcopy(db.rows);calls=ai.analyze_receipt.call_count
    assert runtime.process_bytes(raw,source['mime_type'],source['source_id'])['reason']=='durable_receipt_exists'
    assert db.rows==before and db.calls==2 and ai.analyze_receipt.call_count==calls


def restricted(monkeypatch):
    from test_receipt_purchase_link import ready
    runtime,ai,port,db,source,raw,expense,_=ready(monkeypatch)
    selected=scope();selected['only']=[dict(id=source['source_id'],version=source['version'],
        sha256Checksum=source['sha256'],size=str(len(raw)),mimeType=source['mime_type'],
        expected_purchase=dict(expense_id=expense[0],amount=expense[4]))]
    runtime.intake_restriction=json.dumps(selected);runtime.restricted_intake=True
    return runtime,ai,port,db,source,raw,selected


@pytest.mark.parametrize('fault',['purchase','amount','new_expense'])
def test_unexpected_effect_uses_existing_review_without_money(monkeypatch,fault):
    runtime,ai,port,db,source,raw,selected=restricted(monkeypatch)
    if fault=='purchase':selected['only'][0]['expected_purchase']['expense_id']='synthetic-other-purchase'
    elif fault=='amount':selected['only'][0]['expected_purchase']['amount']+=1
    else:db.rows['取込データ'].pop();db.rows['支出明細'].pop()
    runtime.intake_restriction=json.dumps(selected);before=deepcopy(db.rows)
    assert runtime.process_bytes(raw,source['mime_type'],source['source_id'])['status']=='needs_review'
    assert db.calls==0 and db.rows==before and ai.analyze_receipt.call_count==1
    assert port.lookup_source(source['source_id'],source['sha256'])['source']['source_id']==source['source_id']


def test_other_pending_request_and_history_staging_cannot_escape_restriction(monkeypatch):
    from app.drive_run_state import StateError
    runtime,ai,port,db,source,raw,_=restricted(monkeypatch)
    old=next(iter(runtime.owner.read()['requests']))
    port.pending=lambda:[old]
    runtime.history_selection=object()
    runtime.stage_history_correction=lambda *_:pytest.fail('History staging must stay separate')
    before=runtime.owner.store.transport.read()
    with pytest.raises(StateError,match='^receipt_intake_scope_pending$'):runtime.process_pending()
    assert runtime.owner.store.transport.read()==before and db.calls==ai.analyze_receipt.call_count==0


def test_same_source_does_not_admit_a_different_native_purpose(monkeypatch):
    from app.drive_run_state import StateError
    runtime,ai,port,db,source,raw,_=restricted(monkeypatch)
    port.pending=lambda:['synthetic-pending']
    port.read=lambda _:dict(entry=dict(schema='receipt-native-review-v1',source=source))
    with pytest.raises(StateError,match='^receipt_intake_scope_pending$'):runtime.process_pending()
    assert db.calls==ai.analyze_receipt.call_count==0


def test_restricted_whole_receipt_cannot_take_the_multipage_writer(monkeypatch):
    from app.drive_run_state import StateError
    runtime,ai,port,db,source,raw,_=restricted(monkeypatch)
    with pytest.raises(StateError,match='^receipt_intake_scope_multipage$'):runtime.process_multipage(None,[source],{})
    assert db.calls==ai.analyze_receipt.call_count==0


@pytest.mark.parametrize('fault',[None,'metadata','bytes'])
def test_normal_read_only_preview_reads_only_the_exact_selected_original(monkeypatch,fault):
    from app import production_source as source
    from hashlib import sha256
    raw=b'synthetic general pixels'
    selected=scope();selected['only'][0].update(sha256Checksum=sha256(raw).hexdigest(),size=str(len(raw)))
    target=deepcopy(selected['only'][0])
    files=[dict(id='synthetic-other-private-source',mimeType='image/png'),target]
    if fault=='metadata':target['version']='10'
    reader=Mock();reader.files().list().execute.return_value=dict(files=files)
    monkeypatch.setattr(source,'read_only_drive_service',lambda:reader)
    monkeypatch.setattr(source,'read_only_sheets_service',lambda:object())
    monkeypatch.setattr(source,'SheetsDB',lambda *_a,**_kw:SimpleNamespace(import_ids=lambda:set()))
    download=Mock(side_effect=lambda sid,**_:(raw if fault!='bytes' else b'synthetic changed pixels') if sid==selected['only'][0]['id'] else pytest.fail('Other private original'))
    monkeypatch.setattr(source,'download_drive_file',download)
    privacy=Mock(return_value=SimpleNamespace(classification='normal',gemini_allowed=True))
    monkeypatch.setattr(source,'evaluate_receipt_privacy',privacy)
    monkeypatch.setenv('RECEIPT_INTAKE_EXCLUDED_SOURCE_IDS',json.dumps(selected))
    for key in ('GOOGLE_RECEIPT_OWNER_TOKEN_JSON','RECEIPT_SCAN_PLAN'):
        monkeypatch.delenv(key,raising=False)
    settings=SimpleNamespace(validate=lambda **_:None,spreadsheet_id='synthetic-book',receipt_drive_folder_id='synthetic-inbox-folder')
    if fault:
        with pytest.raises(ValueError,match='^receipt_intake_scope_changed$'):source.receipts(settings,apply=False)
        privacy.assert_not_called()
        if fault=='metadata':download.assert_not_called()
        else:download.assert_called_once()
    else:
        result=source.receipts(settings,apply=False)
        assert result['found']==result['new_eligible']==1 and result['written']==0
        download.assert_called_once()
