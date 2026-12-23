"""Real ScriptLock, same-column writes, CAS Root and independent fake REST."""
from copy import deepcopy
from types import SimpleNamespace
import json
from app import receipt_pdf_draft_refresh as p,receipt_pdf_draft_refresh_operator as operator
from app import receipt_pdf_draft_refresh_readback as readback,receipt_review_capacity_cutover as capacity
from app.receipt_review_capacity_restore import current,source_digest
from app.receipt_purpose_owner import make_pdf_case,SCHEMA
from app.receipt_review_purposes import make_row
from test_receipt_capacity_script_cutover import setup as capacity_setup
from test_receipt_pdf_draft_refresh import rig as pdf_rig
from test_receipt_pdf_review import PDF_RAW


def setup(monkeypatch,*,unsigned_prepared=False,provider_presentation=False):
    native,config,old_args,_,port,observer,_,main_db,parent,ai=capacity_setup(monkeypatch)
    capacity.cutover(native,config,**old_args);port.capacity=100
    if unsigned_prepared:
        from test_receipt_pdf_prepared_refresh import rig as prepared_rig
        service,_,_,edits,pdf_db=prepared_rig(monkeypatch)
    else:service,_,_,_,pdf_db=pdf_rig(monkeypatch)
    state=service.store.load();uid=next(uid for r in state['pages'].values()for uid in r['units'])
    source=next(r['page']['source']for r in state['pages'].values()if uid in r['units'])
    receiver=json.loads(port.state['properties']['RECEIPT_REVIEW_CONFIG_JSON'])
    metadata=service.read_metadata(source['source_file_id']);metadata['owners']=[dict(emailAddress=receiver['owner_email'])]
    metadata['parents']=[receiver['folder_id']]
    service.config.update(inbox_id=receiver['folder_id'],owner_digest=p.digest(receiver['owner_email']))
    service.read_metadata=lambda _:deepcopy(metadata)
    service.item_capacity=40
    if unsigned_prepared:service.read_categories=None
    entry=make_pdf_case(service,'pdf_accounting',uid);service.item_capacity=100;service.read_categories=pdf_db.categories
    request=dict(schema=SCHEMA,state='draft',phase='intake',kind=entry['kind'],purpose=entry['purpose'],case_id=entry['case_id'],
        native_ref=deepcopy(entry['native_ref']),entry_digest=p.digest(entry),snapshot_digest=entry['baseline_digest'])
    whole=deepcopy(native.value);whole['receipt_hosted_v1']['requests'][entry['request_id']]=request;native.save(whole)
    if provider_presentation:port.flags['model_dropdown_presentation']=True
    port.intake(entry,make_row(entry))
    if provider_presentation:
        col=port.state['column_grid'][0].index(entry['case_id'])
        target=next(i for i,(_,key)in enumerate(p.layout.fields())if key==15)
        port.state['column_cells'].setdefault(f'{target+1}:{col+1}',{})['dataValidation']=dict(
            condition=dict(type='ONE_OF_LIST',values=[dict(userEnteredValue=v)for v in ['指定なし',*[f'商品{i}'for i in range(1,41)]]]),
            strict=True,showCustomUi=True,customUiMode='ARROW',inputMessage='Owner retained guidance')
        product=next(i for i,(_,key)in enumerate(p.layout.fields())if key==9)
        grey=dict(red=.9372549,green=.9490196,blue=.95686275)
        port.state['column_cells'].setdefault(f'{product+1}:{col+1}',{}).setdefault('userEnteredFormat',{}).update(
            backgroundColor=grey,backgroundColorStyle=dict(rgbColor=deepcopy(grey)))
    if unsigned_prepared:
        col=port.state['column_grid'][0].index(entry['case_id'])
        for key in (7,99):
            at=next(i for i,(_,logical)in enumerate(p.layout.fields())if logical==key or key==99 and logical=='date')
            value=edits['row'][key];port.state['column_grid'][at][col]=value
            port.state['column_cells'].setdefault(f'{at+1}:{col+1}',{})['userEnteredValue']={'stringValue':value}
        port.state['column_cells'][f'{next(i for i,(_,k)in enumerate(p.layout.fields())if k==7)+1}:{col+1}']['note']='Owner cell annotation'
    observation=port.call(dict(action='pdf_draft_refresh_observe',entry=entry))
    plan=p.prepare(service,entry,request,observation,capacity=100)
    port.flags.setdefault('drive_metadata_by_id',{})[source['source_file_id']]=metadata
    port.flags['drive_metadata_by_id'][plan['registry_file_id']]=dict(id=plan['registry_file_id'],mimeType='application/json')
    port.flags.setdefault('drive_bytes_by_id',{}).update({source['source_file_id']:list(PDF_RAW),plan['registry_file_id']:list(service.store.payload)})
    before,catalog,history=current(observer,after=True)
    assert p.observation(before,entry)==observation
    selected=dict(record_digest=p.digest(config),approval_reference='synthetic actual same-tab refresh',owner_quiescence_confirmed=True,receiver_lifecycle='pause_and_resume')
    batch=p.bundle([plan],config,selected,catalog_rows=catalog,request_rows=history,source_digest=source_digest(capacity.source_guard(before)))
    calls=[]
    def rpc(action,key,file_id,payload):
        calls.append(action)
        result=port.call(dict(action='column_cutover',command=dict(action=action,record_digest=key,file_id=file_id,payload_sha256=payload)))
        return result
    port.cutover_columns=rpc
    def status(on,stopped):
        observed=observer.registration_status(entry['request_id'])
        return observed['registration_enabled']is on and observed['backend_enabled']is on and observed['stopped']is stopped
    callbacks=dict(capture=lambda:source_digest(capacity.source_guard(current(observer,after=True)[0])),
        observe=lambda:dict(main=deepcopy(main_db.rows),pdf=deepcopy(pdf_db.data),parent=deepcopy(parent.value),originals=deepcopy(port.flags['drive_bytes_by_id'])),
        guard=old_args['guard'],port=port,verify=lambda batch,on,stop:readback.independent(observer,batch,before,catalog,history,on,stop),status=status,apply=True)
    return native,batch,callbacks,calls,port,observer,plan,service,pdf_db,ai


def test_actual_same_uuid_refresh_exposes_all_42_items_and_preserves_all_other_data(monkeypatch):
    native,batch,args,calls,port,observer,plan,service,db,ai=setup(monkeypatch)
    registry=deepcopy(service.store.load());before=deepcopy((native.value,port.state,db.data));root=deepcopy(native.value)
    preview=operator.run(native,batch,**dict(args,apply=False))
    assert preview['review_rows']==preview['written']==0 and not calls and (native.value,port.state,db.data)==before
    from app import receipt_purpose_owner as purpose,receipt_pdf_draft_refresh_hosted as hosted
    monkeypatch.setattr(purpose,'open_services',lambda *_:purpose.NativePurposeServices(pdf=service))
    def hosted_run():
        return hosted.run(object(),{},native,batch['config'],batch['selection'],authority=SimpleNamespace(check=args['guard']),
            observer=observer,port=port,observe=args['observe'],verify_source=lambda *_:None,apply=True)
    result=hosted_run()
    assert result['review_rows']==1 and result['written']==0
    assert native.value[capacity.HISTORY][batch['digest']]['phase']=='complete'
    assert operator.unrelated(native.value,batch['digest'],[plan])==operator.unrelated(root,batch['digest'],[plan])
    assert service.store.load()==registry and not db.writes and ai.analyze_receipt.call_count==0
    assert len(json.loads(plan['entry']['native_snapshot_json'])['items_view']['item_ids'])==42
    assert port.lookup_case(plan['entry']['case_id'],plan['entry']['request_id'])==plan['entry']
    assert calls==['capacity_refresh_pause','capacity_refresh_apply','capacity_refresh_finish','capacity_refresh_resume']
    before=deepcopy((native.value,port.state,db.data));delivered=list(calls)
    assert hosted_run()['review_rows']==0
    assert calls==delivered and (native.value,port.state,db.data)==before


def test_actual_script_unsigned_preparation_refresh_preserves_edits_and_never_registers(monkeypatch):
    native,batch,args,calls,port,observer,plan,service,db,ai=setup(monkeypatch,unsigned_prepared=True)
    registry=deepcopy(service.store.load());history=deepcopy(port.state['requests'])
    assert plan['schema']==p.PREPARED_SCHEMA
    result=operator.run(native,batch,**args)
    assert result['review_rows']==1 and result['written']==0
    assert port.lookup_case(plan['entry']['case_id'],plan['entry']['request_id'])==plan['entry']
    col=port.state['column_grid'][0].index(plan['entry']['case_id'])
    row=p.layout.from_column([values[col]for values in port.state['column_grid'][:len(p.layout.fields())]],plan['entry'])
    assert row[7]=='Unsent owner progress'and row[99]=='2026-10-09'
    assert row[9:12]==['Corrected original product',2,150]
    assert port.state['requests']==history and service.store.load()==registry
    assert not db.writes and ai.analyze_receipt.call_count==0
    assert calls==['capacity_refresh_pause','capacity_refresh_apply','capacity_refresh_finish','capacity_refresh_resume']


def test_actual_refresh_roundtrips_provider_presentation_and_quantized_generated_fill(monkeypatch):
    native,batch,args,calls,port,observer,plan,service,db,ai=setup(monkeypatch,provider_presentation=True)
    registry=deepcopy(service.store.load());history=deepcopy(port.state['requests']);financial=deepcopy(db.data)
    result=operator.run(native,batch,**args)
    assert result['review_rows']==1 and result['written']==0
    col=port.state['column_grid'][0].index(plan['entry']['case_id'])
    target=next(i for i,(_,key)in enumerate(p.layout.fields())if key==15)
    rule=port.state['column_cells'][f'{target+1}:{col+1}']['dataValidation']
    assert len(rule['condition']['values'])==101 and rule['customUiMode']=='ARROW'
    assert rule['inputMessage']=='Owner retained guidance'and rule['strict']is True
    product=next(i for i,(_,key)in enumerate(p.layout.fields())if key==9)
    fill=port.state['column_cells'][f'{product+1}:{col+1}']['userEnteredFormat']
    assert fill['backgroundColor']==fill['backgroundColorStyle']['rgbColor']==dict(red=1,green=.97,blue=.83)
    assert port.state['requests']==history and service.store.load()==registry and db.data==financial
    assert native.value['receipt_hosted_v1']['financial_write_enabled']is False
    assert not db.writes and ai.analyze_receipt.call_count==0
