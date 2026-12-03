"""Actual post-intake/readback failure; one fixed non-financial reconciliation."""
from copy import deepcopy
from types import SimpleNamespace
import json
import pytest
from app import receipt_source_operation as op,receipt_review_layout as layout,receipt_review_purposes as purposes
from app.drive_run_state import StateError
from app.page_receipt_model import digest
from app.receipt_hosted import ReceiptOwner
from test_receipt_native_migration import rig


def stopped(monkeypatch):
    runtime,transport,ai,port,accounting,_,parent,service,bound=rig(monkeypatch)
    intake=port.intake
    def interrupted(entry,row):
        answer=intake(entry,row)
        if entry['kind']=='intake':raise TimeoutError('synthetic failure after verified Sheet write')
        return answer
    monkeypatch.setattr(port,'intake',interrupted)
    with pytest.raises(TimeoutError):runtime.process_pending()
    root=runtime.owner.store.value;rid=next(k for k,r in root['receipt_hosted_v1']['requests'].items() if r['state']=='started')
    request=root['receipt_hosted_v1']['requests'][rid];entry=port.lookup_case(request['case_id'],rid)
    record=dict(schema=op.INTAKE_SCHEMA,request_id=rid,case_id=request['case_id'],before_request_digest=digest(request),entry_digest=digest(entry),
        source_plan_digest=bound.expected_digest,failed_run_id='1234567',approval_reference='Explicit synthetic operator approval')
    def observe():
        return dict(financial_sha256=digest(service.db.rows),financial_metadata_sha256='a'*64,ui_sha256=digest(port.state),
            other_sheets_sha256='b'*64,originals_sha256=digest(bound._plan()),script_peer_sha256='c'*64)
    return runtime,transport,ai,port,accounting,parent,service,bound,record,entry,observe


def test_readonly_preview_and_single_state_transition_preserve_old_attempt_and_all_other_data(monkeypatch):
    runtime,transport,ai,port,accounting,parent,service,bound,record,entry,observe=stopped(monkeypatch)
    before=deepcopy(runtime.owner.store.value);other=deepcopy((parent.value,service.items,service.db.rows,port.state));calls=port.calls.count('intake')
    kwargs=dict(authority=runtime.writer.authority,services=runtime.purpose_services,bound=bound,port=port,observe=observe,verify=lambda:deepcopy(entry))
    assert op.reconcile_intake(runtime.owner.store,record,**kwargs,apply=False)['written']==0
    assert runtime.owner.store.value==before
    assert op.reconcile_intake(runtime.owner.store,record,**kwargs,apply=True)['written']==0
    after=runtime.owner.store.value;rid=record['request_id'];history=after[op.INTAKE_HISTORY][digest(record)]
    assert history['before_request']==before['receipt_hosted_v1']['requests'][rid] and history['phase']=='complete'
    expected=deepcopy(before);expected['receipt_hosted_v1']['requests'][rid]['state']='draft'
    assert {k:v for k,v in after.items() if k!=op.INTAKE_HISTORY}==expected
    assert ReceiptOwner(runtime.owner.store).read()['requests'][rid]['state']=='draft'
    assert (parent.value,service.items,service.db.rows,port.state)==other
    assert port.calls.count('intake')==calls and port.calls.count('claim')==0 and ai.analyze_receipt.call_count==accounting.calls==0
    with pytest.raises(StateError):op.reconcile_intake(runtime.owner.store,record,**kwargs,apply=True)
    assert runtime.owner.store.value==after


@pytest.mark.parametrize('fault',['request','other_pending','financial','source','entry','ui','observation'])
def test_changed_evidence_or_any_unrelated_fence_stops_before_native_write(monkeypatch,fault):
    runtime,_,_,port,_,_,_,bound,record,entry,observe=stopped(monkeypatch)
    value=deepcopy(runtime.owner.store.value)
    if fault=='request':value['receipt_hosted_v1']['requests'][record['request_id']]['snapshot_digest']='d'*64
    if fault=='other_pending':next(r for r in value['receipt_hosted_v1']['requests'].values() if r['state']=='draft')['state']='started'
    if fault=='financial':value['receipt_hosted_v1']['financial_write_enabled']=True
    if fault=='source':record['source_plan_digest']='e'*64
    if fault in {'request','other_pending','financial'}:runtime.owner.store.save(value)
    before=deepcopy(runtime.owner.store.value);original=observe;count=0
    def changing():
        nonlocal count
        count+=1;v=original()
        if fault=='observation' and count>1:v['financial_sha256']='f'*64
        return v
    def verify():
        if fault=='ui':raise StateError('synthetic edited input')
        return dict(entry,request_id='00000000-0000-4000-8000-000000000000') if fault=='entry' else deepcopy(entry)
    with pytest.raises(StateError):op.reconcile_intake(runtime.owner.store,record,authority=runtime.writer.authority,services=runtime.purpose_services,
        bound=bound,port=port,observe=changing,verify=verify,apply=True)
    assert runtime.owner.store.value==before


def test_unknown_native_save_is_never_replayed_and_original_attempt_is_archived(monkeypatch):
    runtime,_,_,port,_,_,_,bound,record,entry,observe=stopped(monkeypatch);original=runtime.owner.store.save
    def lost(value):original(value);raise TimeoutError('synthetic native readback lost')
    monkeypatch.setattr(runtime.owner.store,'save',lost)
    args=dict(authority=runtime.writer.authority,services=runtime.purpose_services,bound=bound,port=port,observe=observe,verify=lambda:entry,apply=True)
    with pytest.raises(TimeoutError):op.reconcile_intake(runtime.owner.store,record,**args)
    after=deepcopy(runtime.owner.store.value)
    assert after[op.INTAKE_HISTORY][digest(record)]['before_request']['state']=='started'
    with pytest.raises(StateError):op.reconcile_intake(runtime.owner.store,record,**args)
    assert runtime.owner.store.value==after


def test_recovery_config_is_never_a_schedule_or_combined_financial_permission(monkeypatch):
    *_,bound,record,entry,observe=stopped(monkeypatch)
    info=dict(review_shared_sources=dict(schema='receipt-shared-originals-v1',native_file_id=bound.native_file_id,digest=bound.expected_digest),
        review_shared_source_intake_reconciliation=record)
    from app.receipt_shared_sources import KEY
    info['review_shared_sources']['schema']=KEY
    env=dict(GITHUB_EVENT_NAME='schedule',MANUAL_SCOPE='drive_receipts',MANUAL_MODE='apply',GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(info))
    assert op.selected_configuration(env) is None
    env['GITHUB_EVENT_NAME']='workflow_dispatch';assert op.selected_configuration(env)['mode']=='reconcile_intake'
    for key,value in [('review_shared_source_migration',True),('review_manual_posting',{}),('review_column_cutover',{})]:
        with pytest.raises(StateError):op.configuration(dict(env,GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(dict(info,**{key:value}))))


@pytest.mark.parametrize('fault',[None,'uuid','input','literal_type','metadata','register_rule','registered','duplicate','effective_error'])
def test_independent_google_shapes_preserve_all_inputs_and_reject_cross_case_or_registered_state(monkeypatch,fault):
    *_,record,entry,_observe=stopped(monkeypatch)
    from test_receipt_column_layout import ordinary
    other=ordinary(1);fields=layout.fields();values=layout.to_column(purposes.make_row(entry),entry)
    def cell(value):
        v={} if value=='' else {('boolValue' if type(value) is bool else 'numberValue' if type(value) in {int,float} else 'stringValue'):value}
        return dict(userEnteredValue=deepcopy(v),effectiveValue=deepcopy(v))
    rows=[dict(values=[cell(label),cell(v)]) for (label,key),v in zip(fields,values)]
    at=lambda key:next(i for i,(_,k) in enumerate(fields) if k==key)
    rows[at(8)]['values'][1]['dataValidation']=dict(strict=True,condition=dict(type='BOOLEAN',values=[dict(userEnteredValue='register:'+entry['request_id']),dict(userEnteredValue='ready:'+entry['request_id'])]))
    meta=dict(metadataId=5,metadataKey='receipt_review_case_column_v1',metadataValue=entry['case_id'],location=dict(locationType='COLUMN',dimensionRange=dict(sheetId=1,dimension='COLUMNS',startIndex=1,endIndex=2)))
    data=dict(rowData=rows,columnMetadata=[{},dict(developerMetadata=[meta])]);props=dict(sheetId=1,title='確認',gridProperties=dict(rowCount=1000,columnCount=64,frozenRowCount=4,frozenColumnCount=1))
    book=dict(sheets=[dict(properties=props)]);chunks=[dict(sheets=[dict(properties=props,data=[data])])]
    catalog=dict(valueRanges=[dict(values=[['headers'],['','','','',json.dumps(other)],['','','','',json.dumps(entry)]]),dict(values=[['headers']])])
    if fault=='uuid':rows[at(93)]['values'][1]=cell('00000000-0000-4000-8000-000000000000')
    if fault=='input':rows[at(7)]['values'][1]=cell('new unsent memo')
    if fault=='literal_type':rows[at(layout.item_offset(0)+8)]['values'][1]=cell(0)
    if fault=='metadata':meta['location']['dimensionRange']['startIndex']=2
    if fault=='register_rule':rows[at(8)]['values'][1]['dataValidation']['condition']['values'][0]['userEnteredValue']='register:other'
    if fault=='registered':catalog['valueRanges'][1]['values'].append([entry['request_id']])
    if fault=='duplicate':data['columnMetadata'][1]['developerMetadata'].append(dict(meta,metadataId=6))
    if fault=='effective_error':rows[at('item_count')]['values'][1]['effectiveValue']=dict(errorValue=dict(type='ERROR',message='private'))
    if fault is None:assert op.verify_intake_view(catalog,(book,chunks),record)==entry
    else:
        with pytest.raises((StateError,ValueError)):op.verify_intake_view(catalog,(book,chunks),record)


def test_existing_registration_maintenance_repairs_only_fixed_native_presentation_and_preserves_all_inputs(monkeypatch):
    from test_receipt_column_layout import ColumnScriptReview,ordinary
    from app import receipt_review_cases as general
    runtime,transport,_,old,_,_,_,_,_=rig(monkeypatch)
    port=ColumnScriptReview();config=json.loads(port.state['properties']['RECEIPT_REVIEW_CONFIG_JSON']);config.update(old.state['config'])
    port.state['config']=deepcopy(old.state['config']);port.state['properties']['RECEIPT_REVIEW_CONFIG_JSON']=json.dumps(config)
    port.state['properties']['RECEIPT_REVIEW_SHARED_SOURCES_JSON']=old.state['properties']['RECEIPT_REVIEW_SHARED_SOURCES_JSON']
    port.bootstrap_transport=transport;port.flags=deepcopy(old.bound_source_flags);runtime.review=port
    old_case=ordinary(1,source_id='synthetic-retained-general');port.intake(old_case,general.make_row(old_case))
    assert runtime.process_pending()==0
    # Reproduce the old renderer's default 100px columns and missing typography.
    for index in (2,3):port.state['column_column_metadata'][index]['pixelSize']=100
    for key,cell in port.state['column_cells'].items():
        if int(key.split(':')[1]) in {3,4}:
            color=cell.get('userEnteredFormat',{}).get('backgroundColor');cell['userEnteredFormat']={} if color is None else dict(backgroundColor=color)
    before=deepcopy(port.state);native=transport.read()
    port.call(dict(action='registration_disable'));port.call(dict(action='registration_enable'))
    after=port.state
    assert after['column_grid']==before['column_grid'] and after['cases']==before['cases'] and after['requests']==before['requests']
    for key,cell in before['column_cells'].items():
        if key.endswith(':2'):assert after['column_cells'][key]==cell
        assert {k:v for k,v in after['column_cells'][key].items() if k!='userEnteredFormat'}=={k:v for k,v in cell.items() if k!='userEnteredFormat'}
    assert all(after['column_column_metadata'][i]['pixelSize']==220 for i in (2,3))
    assert after['properties']['RECEIPT_REVIEW_REGISTER_ENABLED']=='true' and 'RECEIPT_REVIEW_STOPPED' not in after['properties']
    assert transport.read()==native
