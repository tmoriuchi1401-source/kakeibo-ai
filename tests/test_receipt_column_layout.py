"""Column presentation -> actual Script/HTTP ports -> existing native backend."""
from copy import deepcopy
import json
from pathlib import Path

import pytest

from app import receipt_review_layout as layout
from app import receipt_review_cases as general
from app import receipt_review_purposes as purpose
from app.drive_run_state import StateError
from app.models import ReceiptResult, ReceiptItem
from app.receipt_review_snapshot import candidate_rows
from app.utils import canonical_hash
from test_receipt_review_migration import fixture
from test_receipt_hosted_connection import ScriptReview, script as receiver_script, RAW
from test_receipt_purpose_owner import manual_rig
from test_receipt_hosted import restored


def script(commands,**kwargs):
    # Pure adapter tests explicitly exercise V2; an unbound real receiver keeps
    # its historical V1 maintenance default until a verified cutover.
    if 'properties' not in kwargs:
        m=layout.manifest()
        kwargs['properties']={'RECEIPT_REVIEW_LAYOUT_JSON':json.dumps(dict(schema=m['schema'],digest=m['digest']))}
    return receiver_script(commands,**kwargs)


def ordinary(count,*,source_id=None):
    value=fixture();source=next(iter(value['current_sources'].values()))
    if source_id:source=deepcopy(source);source['source_id']=source_id
    parsed=ReceiptResult(date='2026-01-02',merchant='Synthetic shop',total=max(1,count*100),payment_method='現金',
        items=[ReceiptItem(name='Synthetic product '+str(i+1),quantity=1,amount=100,major_category='食費',minor_category='食品') for i in range(count)])
    row=deepcopy(value['import_rows'][0]);row[0]='receipt:'+source['source_id'];row[3]=source['source_id']
    row[6]=parsed.total;row[10]=canonical_hash(parsed.model_dump());row[11]=''
    return general.make_case(source,row,candidate_rows(row[0],row[10],parsed),value['categories'])


class ColumnScriptReview(ScriptReview):
    def __init__(self,capacity=layout.MAX_ITEMS):
        super().__init__(http_ports=True)
        self.capacity=capacity;m=layout.manifest(capacity)
        self.state=dict(ui_width=64,column_grid=[[label] for label,_ in layout.fields(capacity)],properties={
            'RECEIPT_REVIEW_LAYOUT_JSON':json.dumps(dict(schema=m['schema'],digest=m['digest'])),
            'RECEIPT_REVIEW_REGISTER_ENABLED':'true',
            'RECEIPT_REVIEW_CONFIG_JSON':json.dumps(dict(enabled=True,folder_id='synthetic-folder-b',owner_email='owner@synthetic.invalid',
                repository='tmoriuchi1401-source/kakeibo-ai',script_id='synthetic-script-b',spreadsheet_id='synthetic-sheet-b'))})
        self.state['column_grid_properties']=dict(frozenRowCount=m['frozen_rows'],frozenColumnCount=m['frozen_columns'])
        self.state['column_row_groups']=[]
        for a,b in layout.foldable_ranges(capacity):
            self.state['column_row_groups'].append(dict(range=dict(sheetId=1,dimension='ROWS',startIndex=a,endIndex=b),depth=1,collapsed=True))
        self.lost_after_write=False
        self.flags={}

    def call(self,command):
        action=command['command']['action'] if command['action']=='hosted' else command['action']
        self.calls.append(action)
        extra={}
        if hasattr(self,'bootstrap_transport'):
            extra=dict(bootstrap_file_id=self.bootstrap_transport.binding.file_id,bootstrap_state_text=self.bootstrap_transport.read().decode())
        reply=script([command],**self.state,**extra,**self.flags,properties_full_snapshot=True,drive_bytes=list(RAW),http_ports=True,
                     grid_rows=max(1000,len(layout.fields(self.capacity))),
                     fault='after' if self.lost_after_write else None)
        self.last_reply=reply
        config={k:self.state[k] for k in ('config',) if k in self.state}
        self.state={**config,**{k:reply[k] for k in ('cases','requests','ui','ui_width','column_grid','column_cells','column_metadata','properties',
            'column_row_metadata','column_column_metadata','column_grid_properties','column_row_groups','protections','policy','tax') if k in reply}}
        for k in ('policy','tax'):
            if not reply[k+'_exists']:self.state.pop(k,None)
        assert reply['gateGets']==0
        if reply['errors']:raise StateError(reply['errors'][0])
        return reply['outputs'][0]

    def register_case(self,entry,values=None,items=None):
        col=self.state['column_grid'][0].index(entry['case_id'])
        column=[r[col] if len(r)>col else '' for r in self.state['column_grid']]
        row=layout.from_column(column,entry)
        for key,value in (values or {}).items():row[7 if key=='memo' else purpose.COLUMNS[key]]=value
        for i,value in (items or {}).items():
            at=layout.item_offset(i);row[at:at+9]=value
        row[8]='register:'+entry['request_id']
        total=sum(row[layout.item_offset(i)+2] for i in range(self.capacity)
                  if row[layout.item_offset(i)] and row[layout.item_offset(i)+7]=='採用')
        if entry['schema']==general.SCHEMA or entry['kind']=='legacy_manual':
            row[4]=total;row[5]=(row[3] if entry['schema']==general.SCHEMA else row[101])-total
        column=layout.to_column(row,entry,capacity=self.capacity)
        for r,value in zip(self.state['column_grid'],column):
            while len(r)<=col:r.append('')
            r[col]=value
        return self.call(dict(action='register',request_id=entry['request_id'],case_column=col+1))


def warning_rule():
    return dict(protectedRangeId=71,description='KakeiboAI 確認: 固定項目・原本・計算結果の誤編集警告',
                range=dict(sheetId=1),warningOnly=True,unprotectedRanges=[])


def warning_cells(rule):
    return {(r,c) for x in rule.get('unprotectedRanges',[]) for r in range(x['startRowIndex'],x['endRowIndex'])
            for c in range(x['startColumnIndex'],x['endColumnIndex'])}


def warning_entry(count=1):
    from hashlib import sha256
    entry=ordinary(count);entry['source']['sha256']=sha256(RAW).hexdigest()
    entry['baseline_digest']=general.digest({k:v for k,v in entry.items() if k not in {'request_id','baseline_digest'}})
    return entry


def test_existing_warning_tracks_new_case_and_registration_without_touching_inputs_or_other_rules():
    port=ColumnScriptReview();old=ordinary(1,source_id='synthetic-old-source');entry=warning_entry(38)
    unrelated=dict(protectedRangeId=72,description='Owner rule',range=dict(sheetId=1,startColumnIndex=0,endColumnIndex=1),warningOnly=True)
    port.state['protections']=[warning_rule(),unrelated]
    port.intake(old,general.make_row(old));before=deepcopy(port.state)
    port.intake(entry,general.make_row(entry))
    cells=warning_cells(port.state['protections'][0]);fields=[k for _,k in layout.fields()]
    assert cells and any(c==2 for _,c in cells)
    assert (fields.index(layout.item_offset(37)),2) in cells
    assert not any(c==0 or r in (0,4,8) for r,c in cells)
    assert port.state['protections'][1]==unrelated
    for a,b in zip(before['column_grid'],port.state['column_grid']):assert a[:2]==b[:2]
    catalog=deepcopy(port.state['cases']);port.register_case(entry)
    assert port.state['cases']==catalog and len(port.state['requests'])==2
    assert warning_cells(port.state['protections'][0])=={(r,c) for r,c in cells if c!=2}
    assert port.state['protections'][0]['warningOnly'] is True and port.state['protections'][1]==unrelated
    updates=[r['updateProtectedRange'] for b in port.last_reply['batches'] for r in b['requests'] if 'updateProtectedRange' in r]
    assert len(updates)==1 and updates[0]['fields']=='unprotectedRanges'
    assert set(updates[0]['protectedRange'])=={'protectedRangeId','unprotectedRanges'}
    assert 'RECEIPT_REVIEW_STOPPED' not in port.state['properties']


@pytest.mark.parametrize('fault',['reject','lost','move'])
def test_warning_failure_does_not_undo_durable_registration_set_stop_or_retry(fault):
    port=ColumnScriptReview();entry=warning_entry()
    port.state['protections']=[warning_rule()];port.intake(entry,general.make_row(entry))
    before=deepcopy(port.state['cases']);port.flags['warning_fault']=fault
    assert port.register_case(entry)==dict(request_id=entry['request_id'],state='受付済み')
    assert len(port.state['requests'])==2 and port.state['cases']==before
    assert 'RECEIPT_REVIEW_STOPPED' not in port.state['properties']
    assert port.last_reply['diagnostics']==[dict(event='review_input_warning_unconfirmed')]
    assert sum('updateProtectedRange' in r for b in port.last_reply['batches'] for r in b['requests'])==1
    with pytest.raises(StateError,match='replay_or_duplicate'):port.register_case(entry)
    assert len(port.state['requests'])==2


def test_last_registration_clears_warning_exceptions_with_google_empty_field_omission():
    port=ColumnScriptReview();entry=warning_entry()
    port.state['protections']=[warning_rule()];port.intake(entry,general.make_row(entry))
    assert warning_cells(port.state['protections'][0])
    port.register_case(entry)
    assert 'unprotectedRanges' not in port.state['protections'][0]
    assert port.last_reply['diagnostics']==[]
    before=deepcopy(port.state);assert port.call(dict(action='column_warning'))=='verified'
    assert port.last_reply['batches']==[] and port.state==before


def test_warning_failure_keeps_native_intake_complete_and_financial_off(monkeypatch):
    runtime,_,ai,_,db,_,_,entry,_,_=manual_rig(monkeypatch)
    port=ColumnScriptReview();port.state['protections']=[warning_rule()];port.flags['warning_fault']='reject';runtime.review=port
    assert runtime.stage_native(entry)['status']=='needs_review'
    assert runtime.owner.read()['requests'][entry['request_id']]['state']=='draft'
    assert not runtime.owner.read()['financial_write_enabled']
    assert 'RECEIPT_REVIEW_STOPPED' not in port.state['properties']
    assert port.last_reply['diagnostics']==[dict(event='review_input_warning_unconfirmed')]
    assert db.calls==ai.analyze_receipt.call_count==0 and len(port.state['requests'])==1


def test_over_capacity_case_does_not_receive_warning_exceptions():
    port=ColumnScriptReview();port.state['protections']=[warning_rule()];entry=ordinary(layout.MAX_ITEMS+1)
    port.intake(entry,general.make_row(entry))
    assert warning_cells(port.state['protections'][0])==set()
    assert port.last_reply['diagnostics']==[] and 'RECEIPT_REVIEW_STOPPED' not in port.state['properties']


@pytest.mark.parametrize('mode',['absent','duplicate','blocking','partial'])
def test_unmanaged_or_ambiguous_warning_is_never_created_or_changed(mode):
    port=ColumnScriptReview();entry=ordinary(1);port.intake(entry,general.make_row(entry))
    rules=[] if mode=='absent' else [warning_rule()]
    if mode=='duplicate':rules.append(warning_rule())
    if mode=='blocking':rules[0]['warningOnly']=False
    if mode=='partial':rules[0]['range']['startColumnIndex']=1
    port.state['protections']=deepcopy(rules)
    result=port.call(dict(action='column_warning'))
    assert result==('absent' if mode=='absent' else 'unconfirmed')
    assert port.state['protections']==rules and port.last_reply['batches']==[]


@pytest.mark.parametrize('count',[0,1,8,9,38,40,41,42,100])
def test_new_case_gets_confirmed_presentation_without_touching_old_case_and_expands_used_groups(count,monkeypatch):
    port=ColumnScriptReview();old=ordinary(1,source_id='synthetic-old-source')
    port.intake(old,general.make_row(old));before=deepcopy(port.state)
    if count==0:
        *_,entry,_service,_before=manual_rig(monkeypatch)
        row=purpose.make_row(entry)
    else:
        entry=ordinary(count,source_id='synthetic-next-source');entry['source']['sha256']='e'*64
        entry['baseline_digest']=general.digest({k:v for k,v in entry.items() if k not in {'request_id','baseline_digest'}})
        row=general.make_row(entry)
    port.intake(entry,row)
    state=port.state
    assert state['column_column_metadata'][2]['pixelSize']==layout.manifest()['case_width']
    fields=[key for _,key in layout.fields()];name=fields.index(layout.item_offset(0))+1;heading=fields.index('heading:0')+1
    fmt=state['column_cells'][str(name)+':3']['userEnteredFormat']
    assert fmt['textFormat']['fontSize']==11 and fmt['wrapStrategy']=='WRAP'
    assert state['column_cells'][str(heading)+':3']['userEnteredFormat']['textFormat']['bold'] is True
    for key,value in before['column_cells'].items():
        if key.endswith(':2'):assert state['column_cells'][key]==value
    assert state['cases'][:len(before['cases'])]==before['cases'] and state['requests']==before['requests']
    groups=state['column_row_groups']
    starts=range(layout.LEGACY_ITEMS,layout.MAX_ITEMS,layout.LEGACY_ITEMS)
    assert len(groups)==len(starts)
    assert [g['collapsed'] for g in groups]==[min(count,layout.MAX_ITEMS)<=start for start in starts]


def test_one_authored_manifest_drives_python_script_and_all_item_limits():
    m=layout.manifest()
    assert script([dict(action='column_manifest')])['outputs'][0]==m
    assert (Path(__file__).resolve().parents[1]/'apps-script/receipt-validation/Columns.gs').read_text(encoding='utf-8')==layout.generated_manifest()
    assert m['max_items']==100 and m['frozen_columns']==1 and m['frozen_rows']==4
    assert m['label_width']+m['case_width']<=320


def test_purpose_is_readable_without_changing_the_backend_code_or_its_formula_guard():
    entry=ordinary(1);row=layout.expand(general.make_row(entry),entry)
    column=layout.to_column(row,entry);index=next(i for i,(_,key) in enumerate(layout.fields()) if key=='purpose')
    assert column[index]=='商品明細の記帳'
    assert layout.from_column(column,entry)==row
    assert script([dict(action='column_to',row=row,entry=entry),dict(action='column_from',column=column,entry=entry)])['outputs']==[column,row]
    column[index]='ACCOUNTING_POST'
    with pytest.raises(ValueError,match='review_layout_binding'):layout.from_column(column,entry)
    assert script([dict(action='column_from',column=column,entry=entry)])['errors']==['review_layout_binding']


def test_shared_groups_never_hide_another_cases_ninth_item_or_old_confirmation_values():
    entry=ordinary(8);empty=general.make_row(entry,capacity=layout.MAX_ITEMS)
    used=deepcopy(empty);used[layout.item_offset(8)]='Ninth product draft'
    groups=script([dict(action='column_groups',rows=[empty,used],create=True)])['outputs'][0]
    collapsed=[r['updateDimensionGroup']['dimensionGroup']['collapsed'] for r in groups if 'updateDimensionGroup' in r]
    assert collapsed==[False]+[True]*(len(layout.foldable_ranges())-1)
    later=script([dict(action='column_groups',rows=[empty],create=False)])['outputs'][0]
    assert later==[]  # Never refold over a newly entered draft.


@pytest.mark.parametrize('kind,values',[
    ('medical',dict(date='2026-01-02',merchant='Synthetic clinic',amount=100,category='医療・保険｜病院',payment='現金')),
    ('correction',dict(merchant='Corrected synthetic shop')),('money',dict(action='保留')),
])
def test_native_types_use_same_column_request_without_mutating_native_authority(monkeypatch,kind,values):
    from test_receipt_purpose_owner import rig
    runtime,transport,ai,_,accounting,args,parent,entry,_,before=rig(monkeypatch,kind)
    port=ColumnScriptReview();runtime.review=port;args['review']=port
    initial=before();parent_before=deepcopy(parent.value);runtime.stage_native(entry)
    port.register_case(entry,values);frozen=deepcopy(port.read(entry['request_id'])['row'][:7])
    result=restored(runtime,transport,args).register(entry['request_id'])
    assert result['state']=='検証済み・未記帳' and result['financial_write_count']==0
    assert port.read(entry['request_id'])['row'][:7]==frozen and before()==initial
    assert parent.value==parent_before and accounting.calls==ai.analyze_receipt.call_count==0


@pytest.mark.parametrize('kind,values',[
    ('pdf_metadata',dict(action='種類を確認',kind='医療')),
    ('pdf_structure',dict(partition='[[1,2],[3]]')),
])
def test_pdf_column_fields_are_above_products_and_use_the_native_page_validator(monkeypatch,kind,values):
    from test_receipt_pdf_review import setup_pdf,PDF_RAW
    runtime,transport,ai,old,accounting,args,parent,service,entry,db,_=setup_pdf(monkeypatch,kind)
    port=ColumnScriptReview();port.state['config']=old.state['config'];runtime.review=port;args['review']=port
    receiver=json.loads(port.state['properties']['RECEIPT_REVIEW_CONFIG_JSON']);receiver.update(old.state['config'])
    port.state['properties']['RECEIPT_REVIEW_CONFIG_JSON']=json.dumps(receiver)
    monkeypatch.setattr(__import__(__name__),'RAW',PDF_RAW)
    before=deepcopy((service.store.load(),db.data,parent.value));runtime.stage_native(entry)
    port.register_case(entry,values)
    assert max(next(i for i,(_,key) in enumerate(layout.fields()) if key==purpose.COLUMNS[k]) for k in values)<28
    result=restored(runtime,transport,args).register(entry['request_id'])
    assert result['state']=='検証済み・未記帳' and result['posting_authority'] is False
    assert (service.store.load(),db.data,parent.value)==before and not db.writes
    assert accounting.calls==ai.analyze_receipt.call_count==0


@pytest.mark.parametrize('count',[0,1,8,9,38,40,41,42,100,101])
def test_item_boundaries_use_same_saved_item_ids_and_existing_validator(count):
    if count==0:
        with pytest.raises(ValueError):ordinary(count)
        return  # No invented total item, request, source authority or write.
    entry=ordinary(count);before=deepcopy(entry)
    row=general.make_row(entry,capacity=layout.MAX_ITEMS);row[8]='register:'+entry['request_id']
    column=layout.to_column(row,entry)
    actual=script([dict(action='column_from',column=column,entry=entry)])
    assert actual['errors']==[] and actual['outputs'][0]==layout.from_column(column,entry)==row
    if count>layout.MAX_ITEMS:
        assert '上限'+str(layout.MAX_ITEMS) in row[6]
        assert script([dict(action='snapshot',row=row,entry=entry)])['errors']==['capacity_exceeded']
        with pytest.raises(ValueError,match='capacity_exceeded'):general.snapshot_from_row(row,entry)
    else:
        snapshot=general.snapshot_from_row(row,entry)
        assert script([dict(action='snapshot',row=row,entry=entry)])['outputs']==[snapshot]
        assert general.validate_snapshot(snapshot,entry)['state']=='検証済み・未記帳'
        assert [i['_item_id'] for i in snapshot['inputs']['items']][:count]==[r[0] for r in entry['candidate_rows']]
    assert entry==before


def test_old_frozen_eight_item_snapshot_is_identical_after_ui_round_trip():
    entry=ordinary(8);row=general.make_row(entry);row[8]='register:'+entry['request_id']
    frozen=general.snapshot_from_row(row,entry);saved=json.dumps(frozen,sort_keys=True)
    column=layout.to_column(row,entry)
    restored_row=layout.from_column(column,entry)
    assert restored_row[:98]==row and entry['request_id']==row[93]
    assert general.validate_snapshot(frozen,entry)['state']=='検証済み・未記帳'
    assert json.dumps(frozen,sort_keys=True)==saved


def test_prior_forty_manifest_is_exactly_the_deployed_binding():
    m=layout.manifest(layout.PRIOR_ITEMS)
    assert m['schema']=='receipt-review-columns-v1'
    assert m['digest']=='238084ad77dc105fba514018513f424bbfa777eede49b62a602699b76d0e7279'
    assert m['max_items']==40 and len(layout.fields(40))==444
    port=ColumnScriptReview(40)
    assert layout.status_capacity(port.status())==40


def test_prior_forty_snapshot_and_uuid_survive_new_presentation_verbatim():
    entry=ordinary(40);row=general.make_row(entry,capacity=40)
    row[8]='register:'+entry['request_id'];row[7]='Retained owner note'
    frozen=general.snapshot_from_row(row,entry)
    saved=json.dumps(frozen,sort_keys=True,separators=(',',':'))
    before=deepcopy(entry)
    old_column=layout.to_column(row,entry,capacity=40)
    assert layout.from_column(old_column,entry)==row
    new_column=layout.to_column(row,entry,capacity=100)
    expanded=layout.from_column(new_column,entry)
    assert expanded[:len(row)]==row
    for i in range(40,100):
        assert expanded[layout.item_offset(i):layout.item_offset(i)+9]==['','','','','','商品','指定なし','採用',False]
    assert general.validate_snapshot(frozen,entry)['state']=='検証済み・未記帳'
    assert len(frozen['inputs']['items'])==40
    assert json.dumps(frozen,sort_keys=True,separators=(',',':'))==saved
    assert entry==before


@pytest.mark.parametrize('capacity',[40,100])
def test_bound_layout_registers_all_slots_without_changing_the_case(capacity):
    entry=warning_entry(capacity);before=deepcopy(entry)
    port=ColumnScriptReview(capacity)
    port.intake(entry,general.make_row(entry,capacity=capacity))
    port.register_case(entry)
    request=port.read(entry['request_id'])['row']
    snapshot=json.loads(request[5])
    assert len(snapshot['inputs']['items'])==capacity
    assert [i['_item_id'] for i in snapshot['inputs']['items']]==[r[0] for r in entry['candidate_rows']]
    assert general.validate_snapshot(snapshot,entry)['state']=='検証済み・未記帳'
    assert entry==before and request[0]==entry['request_id']


def test_actual_column_http_intake_registration_claim_native_validation_and_result_do_not_reissue_uuid(monkeypatch):
    runtime,transport,ai,_,db,args,parent,entry,_,_=manual_rig(monkeypatch)
    port=ColumnScriptReview();runtime.review=port;args['review']=port
    native_before=deepcopy(db.rows);parent_before=deepcopy(parent.value)
    runtime.stage_native(entry)
    assert port.status()['ui_width']==layout.WIDTH
    items={i:['Synthetic item '+str(i+1),1,1 if i<37 else 1331,'食費','食品','商品','指定なし','採用',False] for i in range(38)}
    port.register_case(entry,dict(kind='一般（非医療）',date='2026-01-03',merchant='Synthetic shop',amount=1368,payment='現金'),items)
    frozen=deepcopy(port.read(entry['request_id'])['row'])
    assert len(json.loads(frozen[5])['inputs']['items'])==layout.MAX_ITEMS*9
    result=restored(runtime,transport,args).register(entry['request_id'])
    assert result['state']=='検証済み・未記帳' and result['financial_write_count']==0
    assert port.read(entry['request_id'])['row'][:7]==frozen[:7]
    assert db.rows==native_before and parent.value==parent_before and db.calls==ai.analyze_receipt.call_count==0
    assert port.calls.count('claim')==1


@pytest.mark.parametrize('movement',['insert','move','reload'])
def test_case_column_can_move_or_reload_before_registration_without_moving_its_identity(monkeypatch,movement):
    runtime,transport,_,_,db,args,_,entry,_,_=manual_rig(monkeypatch)
    port=ColumnScriptReview();runtime.review=port;args['review']=port;runtime.stage_native(entry)
    if movement=='insert':
        for row in port.state['column_grid']:row.insert(1,'')
        for d in port.state['column_metadata']:
            d['location']['dimensionRange']['startIndex']+=1;d['location']['dimensionRange']['endIndex']+=1
    if movement=='move':
        for row in port.state['column_grid']:row.extend(['','',row.pop(1)])
        for d in port.state['column_metadata']:
            d['location']['dimensionRange']['startIndex']+=2;d['location']['dimensionRange']['endIndex']+=2
    if movement in {'insert','move'}:
        delta=1 if movement=='insert' else 2
        port.state['column_cells']={r+':'+str(int(c)+delta if int(c)>1 else 1):v
            for key,v in port.state['column_cells'].items() for r,c in [key.split(':')]}
    if movement=='reload':
        replacement=ColumnScriptReview();replacement.state=json.loads(json.dumps(port.state));port=replacement;args['review']=port
    port.register_case(entry,dict(kind='一般（非医療）',date='2026-01-03',merchant='Synthetic shop',amount=1368,payment='現金'),
        {0:['Synthetic product',1,1368,'食費','食品','商品','指定なし','採用',False]})
    assert restored(runtime,transport,args).register(entry['request_id'])['state']=='検証済み・未記帳'
    assert db.calls==0 and len(port.state['requests'])==2


def test_zero_manual_products_are_held_without_inventing_a_total_item(monkeypatch):
    runtime,transport,_,_,db,args,_,entry,_,_=manual_rig(monkeypatch)
    port=ColumnScriptReview();runtime.review=port;args['review']=port;runtime.stage_native(entry)
    port.register_case(entry,dict(kind='一般（非医療）',date='2026-01-03',merchant='Synthetic shop',amount=1368,payment='現金'))
    result=restored(runtime,transport,args).register(entry['request_id'])
    assert result['state']=='保留' and result['financial_write_count']==0 and db.calls==0
    assert len(json.loads(port.read(entry['request_id'])['row'][5])['inputs']['items'])==layout.MAX_ITEMS*9


def test_over_capacity_checkbox_keeps_uuid_opaque_and_cannot_create_a_request():
    entry=ordinary(layout.MAX_ITEMS+1);port=ColumnScriptReview()
    port.intake(entry,general.make_row(entry))
    assert port.state['column_cells']['11:2']['dataValidation']['condition']['type']=='BOOLEAN'
    before=deepcopy(port.state['requests'])
    with pytest.raises(StateError,match='capacity_exceeded'):port.register_case(entry)
    assert port.state['requests']==before and len(json.loads(port.state['cases'][1][4])['candidate_rows'])==layout.MAX_ITEMS+1


def test_lost_claim_response_keeps_native_fence_and_ready_financial_parent_without_resend(monkeypatch):
    from app.receipt_hosted_writer import ReviewOnlyReceiptAuthority
    from app.production_ledger import ProductionLedger,initial_ledger
    from hashlib import sha256
    from test_receipt_reimport_production import MemoryTransport
    from test_receipt_purpose_owner import review_only_plan
    runtime,transport,ai,_,db,args,parent,entry,_,_=manual_rig(monkeypatch)
    plan=review_only_plan(runtime,entry);parent=ProductionLedger(MemoryTransport(initial_ledger(parent.binding)),parent.binding)
    env=dict(runtime.writer.authority.env);env.pop('RECEIPT_PARENT_ATTEMPT')
    env.update(RECEIPT_REVIEW_ONLY_PARENT_SHA256=sha256(parent.payload).hexdigest(),GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(dict(review_only_plan=plan)))
    runtime.writer.authority=ReviewOnlyReceiptAuthority(env,parent)
    port=ColumnScriptReview();runtime.review=port;args['review']=port;runtime.stage_native(entry)
    port.register_case(entry,dict(kind='一般（非医療）'))
    before=parent.payload;port.lost_after_write=True
    with pytest.raises(StateError):runtime.register(entry['request_id'])
    with pytest.raises(StateError,match='unknown_no_retry'):restored(runtime,transport,args)
    assert parent.transport.read()==before and port.calls.count('claim')==1 and db.calls==ai.analyze_receipt.call_count==0
    with pytest.raises(StateError):port.register_case(entry)
    assert port.calls.count('claim')==1


@pytest.mark.parametrize('tamper',['id','uuid','label','source','deleted','duplicated','item41','metadata','checkbox'])
def test_column_structure_or_identity_tamper_never_registers_another_case(monkeypatch,tamper):
    runtime,_,ai,_,db,args,_,entry,_,_=manual_rig(monkeypatch)
    port=ColumnScriptReview();runtime.review=port;runtime.stage_native(entry)
    grid=port.state['column_grid']
    if tamper=='id':grid[0][1]='another-case'
    if tamper=='uuid':grid[next(i for i,(_,k) in enumerate(layout.fields()) if k==93)][1]='00000000-0000-4000-8000-000000000000'
    if tamper=='label':grid[28][0]='Wrong product row'
    if tamper=='source':grid[4][1]='https://drive.google.com/file/d/another-source/view'
    if tamper=='deleted':
        for row in grid:
            if len(row)>1:row.pop(1)
    if tamper=='duplicated':
        for row in grid:row.append(row[1] if len(row)>1 else '')
    if tamper=='item41':grid.append(['商品41','Must not be silently dropped'])
    if tamper=='metadata':port.state['column_metadata'][0]['metadataValue']='another-case'
    if tamper=='checkbox':
        port.state['column_cells'][str(layout.manifest()['register_row'])+':2']['dataValidation']['condition']['values'][0]['userEnteredValue']='register:00000000-0000-4000-8000-000000000000'
    before=deepcopy(port.state['requests'])
    with pytest.raises((StateError,ValueError)):port.register_case(entry)
    assert port.state['requests']==before and db.calls==ai.analyze_receipt.call_count==0

def test_actual_parent_sanitized_receipt_child_keeps_column_adapter_and_ready_parent(monkeypatch,tmp_path):
    from types import SimpleNamespace
    from hashlib import sha256
    from unittest.mock import Mock
    from app import production_flow as flow,production_source as source,receipt_hosted as hosted
    from app import receipt_confirmation_production as context,google_clients as clients
    from app.receipt_hosted_writer import ReviewOnlyReceiptAuthority
    from app.production_ledger import ProductionLedger,initial_ledger
    from test_receipt_reimport_production import MemoryTransport
    from test_receipt_purpose_owner import review_only_plan
    runtime,transport,ai,_,db,args,old_parent,entry,_,_=manual_rig(monkeypatch)
    plan=review_only_plan(runtime,entry);parent=ProductionLedger(MemoryTransport(initial_ledger(old_parent.binding)),old_parent.binding)
    port=ColumnScriptReview();runtime.review=port;args['review']=port
    runtime.stage_native(entry)
    port.register_case(entry,dict(kind='一般（非医療）',date='2026-01-03',merchant='Synthetic shop',amount=1368,payment='現金'),
        {0:['Synthetic product',1,1368,'食費','食品','商品','指定なし','採用',False]})
    env=dict(runtime.writer.authority.env,GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(dict(review_only_plan=plan)),
        RECEIPT_CONFIRMATION_BINDING='synthetic-native-binding',RECEIPT_HOSTED_REVIEW_BINDING='synthetic-owner-binding',
        GEMINI_API_KEY='SYNTHETIC_NEVER_AI',GOOGLE_GMAIL_TOKEN_JSON='SYNTHETIC_NEVER_MAIL',GITHUB_STEP_SUMMARY='SYNTHETIC_PRIVATE')
    env.pop('RECEIPT_PARENT_ATTEMPT')
    settings=SimpleNamespace(spreadsheet_id='synthetic-sheet',validate=Mock())
    monkeypatch.setattr(context,'open_context',lambda *_:(settings,runtime.owner.store,db,Mock()))
    monkeypatch.setattr(source,'SheetsDB',lambda *_a,**_kw:SimpleNamespace(sid='synthetic-sheet',svc=Mock()))
    monkeypatch.setattr(clients,'read_only_sheets_service',lambda:object())
    monkeypatch.setattr(source,'read_only_sheets_service',lambda:object())
    monkeypatch.setattr(source,'make_receipt_pipeline',lambda *_:pytest.fail('AI factory'))
    monkeypatch.setattr(hosted,'ensure_review_namespace',lambda *_:None)  # Existing, already installed namespace.
    def opened(_settings,pipeline,sources,current):
        assert sources==[] and pipeline.ai is None and pipeline._gemini_factory is None
        with pytest.raises(StateError):pipeline.db.append_raw('支出明細',[['forbidden']])
        runtime.writer.authority=ReviewOnlyReceiptAuthority(current,parent);return runtime
    monkeypatch.setattr(hosted,'open_pipeline',opened)
    node_run=flow.subprocess.run;seen=[];native_parent=parent.payload;finance=deepcopy(db.rows)
    def child(command,**kw):
        if command[0]=='node':return node_run(command,**kw)
        current=kw['env'];seen.append(command)
        if 'GOOGLE_RECEIPT_OWNER_TOKEN_JSON' in current:
            assert command[2:]==['app.production_source','receipts','apply']
            assert not set(current)&{'GEMINI_API_KEY','GOOGLE_GMAIL_TOKEN_JSON','GITHUB_STEP_SUMMARY'}
            assert current['GOOGLE_RECEIPT_OWNER_TOKEN_JSON']==env['GOOGLE_RECEIPT_OWNER_TOKEN_JSON']
            assert current['RECEIPT_REVIEW_ONLY_PARENT_SHA256']==sha256(native_parent).hexdigest()
            fn=lambda:source.receipts(settings,apply=True)
        else:
            assert command[2:]==['app.receipt_confirmation_production','apply']
            fn=lambda:context.execute(current,True)
        with monkeypatch.context() as scope:
            for k in ('GOOGLE_RECEIPT_OWNER_TOKEN_JSON','GEMINI_API_KEY','GOOGLE_GMAIL_TOKEN_JSON','GITHUB_STEP_SUMMARY'):
                scope.delenv(k,raising=False)
            for k,v in current.items():scope.setenv(k,str(v))
            result=fn()
        return SimpleNamespace(returncode=0,stdout=json.dumps(result),stderr='')
    monkeypatch.setattr(flow.subprocess,'run',child)
    result=flow.assemble(env,tmp_path,apply=True,bank_apply=False,ledger=parent)['receipts']()
    assert result['review']==1 and result['written']==0 and len(seen)==2
    assert parent.transport.read()==native_parent and db.rows==finance and db.calls==ai.analyze_receipt.call_count==0
    assert port.calls.count('claim')==1


@pytest.mark.parametrize('count',[1,8,9,38,40,42,100])
def test_all_manual_items_reach_existing_writer_without_aggregation_or_partial_posting(monkeypatch,count):
    runtime,_,ai,_,db,_,_,entry,_,_=manual_rig(monkeypatch)
    port=ColumnScriptReview();runtime.review=port;runtime.stage_native(entry)
    items={i:['Synthetic product '+str(i+1),1,1 if i<count-1 else 1368-count+1,'食費','食品','商品','指定なし','採用',False] for i in range(count)}
    port.register_case(entry,dict(kind='一般（非医療）',date='2026-01-03',merchant='Synthetic shop',amount=1368,payment='現金'),items)
    snapshot=json.loads(port.read(entry['request_id'])['row'][5]);before=deepcopy(db.rows)
    plan=runtime.writer.prepare_manual(entry,snapshot)
    expected=[r for title,r in plan['rows'] if title=='支出明細']
    assert len(expected)==count and sum(r[4] for r in expected)==1368
    result=runtime.writer.apply(plan,verify_intent=lambda actual:None if actual==plan else pytest.fail('intent'))
    assert result['exact_readback'] and len(db.rows['支出明細'])-len(before['支出明細'])==count
    assert db.rows['収入明細']==before['収入明細'] and ai.analyze_receipt.call_count==0
    with pytest.raises(StateError):runtime.writer.apply(plan,verify_intent=lambda _:None)


def test_duplicate_column_request_does_not_add_an_expense_or_rearm_uuid(monkeypatch):
    runtime,transport,ai,_,db,args,parent,entry,_,_=manual_rig(monkeypatch)
    port=ColumnScriptReview();runtime.review=port;args['review']=port;runtime.stage_native(entry)
    expense=deepcopy(db.rows['支出明細'][1]);expense[0]='synthetic-paypay-existing'
    expense[1]='2026-01-03';expense[4]=1368;expense[9]='';expense[10]='paypay:synthetic-payment'
    db.rows['支出明細'].append(expense);before=deepcopy((db.rows,parent.value))
    port.register_case(entry,dict(kind='一般（非医療）',date='2026-01-03',merchant='Synthetic shop',amount=1368,payment='現金'),
        {0:['Synthetic product',1,1368,'食費','食品','商品','指定なし','採用',False]})
    result=restored(runtime,transport,args).register(entry['request_id'])
    assert result['issues']==['existing_receipt_duplicate'] and result['financial_write_count']==0
    assert (db.rows,parent.value)==before and port.calls.count('rearm')==0 and db.calls==ai.analyze_receipt.call_count==0


@pytest.mark.parametrize('when',['before_format','before_formula'])
def test_actual_read_write_column_move_race_targets_formulas_by_id_and_fences_misbound_controls(monkeypatch,when):
    runtime,transport,ai,_,db,args,parent,entry,_,_=manual_rig(monkeypatch)
    port=ColumnScriptReview();port.flags['column_move']=when;runtime.review=port;args['review']=port
    before=deepcopy((db.rows,parent.value))
    if when=='before_format':
        with pytest.raises(StateError,match='controls_unconfirmed'):runtime.stage_native(entry)
        assert port.state['properties']['RECEIPT_REVIEW_STOPPED']=='decoration_unconfirmed'
        with pytest.raises(StateError,match='unknown_no_retry'):restored(runtime,transport,args)
    else:assert runtime.stage_native(entry)['status']=='needs_review'
    assert port.state['column_grid'][0][2]==entry['case_id']
    assert port.state['column_cells']['9:3']['userEnteredValue']['formulaValue'].startswith('=')
    assert 'userEnteredValue' not in port.state['column_cells'].get('9:2',{})
    assert len(port.state['requests'])==1 and (db.rows,parent.value)==before and db.calls==ai.analyze_receipt.call_count==0
