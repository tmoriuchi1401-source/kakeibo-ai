from copy import deepcopy
import json
import pytest
from app import receipt_review_layout as layout
from test_receipt_capacity_migration import fixture
from test_receipt_hosted_connection import script


def active():return {'RECEIPT_REVIEW_LAYOUT_JSON':json.dumps({k:layout.manifest()[k]for k in ('schema','digest')})}


def cell_request(row,col,cell,fields='userEnteredFormat.backgroundColor,dataValidation'):
    return dict(updateCells=dict(range=dict(sheetId=1,startRowIndex=row,endRowIndex=row+1,startColumnIndex=col,endColumnIndex=col+1),
        rows=[dict(values=[deepcopy(cell)])],fields=fields))


def expanded(requests):
    result={}
    for request in requests:
        body=request.get('repeatCell',request.get('updateCells'));region=body['range']
        cell=body.get('cell',body.get('rows',[dict(values=[None])])[0]['values'][0])
        for row in range(region['startRowIndex'],region['endRowIndex']):
            for col in range(region['startColumnIndex'],region['endColumnIndex']):
                key=(row,col,body['fields']);assert key not in result;result[key]=cell
    return result


def test_generated_background_and_validation_compaction_is_exact_and_never_contains_owner_values():
    requests=[]
    for row in range(389,399):
        for col in range(1,7):
            cell=dict(userEnteredFormat=dict(backgroundColor=dict(red=.9,green=.95,blue=.8 if col<4 else .7)))
            if row>=395:cell['dataValidation']=dict(condition=dict(type='ONE_OF_LIST',values=[dict(userEnteredValue='Generated choice')]),strict=True)
            requests.append(cell_request(row,col,cell))
    before=deepcopy(requests);reply=script([dict(action='capacity_decoration_requests',requests=requests)])
    assert reply['errors']==[] and reply['writes']==0 and requests==before
    assert len(reply['outputs'][0])==4 and expanded(reply['outputs'][0])==expanded(requests)


@pytest.mark.parametrize('fault',['value','note','old_input','foreign_mask','wrong_shape'])
def test_compaction_rejects_owner_values_notes_old_input_regions_or_broader_masks(fault):
    request=cell_request(389,1,dict(userEnteredFormat=dict(backgroundColor=dict(red=.9))))
    body=request['updateCells']
    if fault=='value':body['rows'][0]['values'][0]['userEnteredValue']=dict(stringValue='Owner input')
    elif fault=='note':body['rows'][0]['values'][0]['note']='Owner unsent note'
    elif fault=='old_input':body['range'].update(startRowIndex=9,endRowIndex=10)
    elif fault=='foreign_mask':body['fields']='userEnteredFormat,dataValidation'
    else:body['range']['endColumnIndex']=3
    reply=script([dict(action='capacity_decoration_requests',requests=[request])])
    assert reply['errors']and reply['writes']==0


def test_new_styles_do_not_reset_old_row_or_column_typography_or_hidden_state():
    reply=script([dict(action='capacity_styles',columns=281)])
    assert reply['errors']==[] and reply['writes']==0
    for request in reply['outputs'][0]:
        body=next(iter(request.values()));region=body['range']
        assert region.get('dimension','ROWS')=='ROWS'
        start=region.get('startIndex',region.get('startRowIndex'));end=region.get('endIndex',region.get('endRowIndex'))
        assert 388<=start<end<=928 or 968<=start<end<=1028


def test_actual_decorator_batches_new_slots_and_preserves_custom_old_controls_and_all_inputs():
    before,entries,_,_=fixture(42)
    # A generated forty-product target list may expand. An owner's customized
    # neighboring validation must survive untouched.
    target=next(i for i,(_,key)in enumerate(layout.fields(40))if key==15)
    before['cells'][target][1]['dataValidation']=dict(condition=dict(type='ONE_OF_LIST',values=[dict(userEnteredValue=v)
        for v in ['指定なし',*[f'商品{n}'for n in range(1,41)]]]),strict=True,showCustomUi=True)
    second=next(i for i,(_,key)in enumerate(layout.fields(40))if key==24)
    before['cells'][second][1]['dataValidation']=dict(condition=dict(type='ONE_OF_LIST',values=[dict(userEnteredValue='Owner custom target')]),strict=True)
    old=deepcopy(before)
    reply=script([dict(action='capacity_decoration_plan',before=before,entries=entries)],properties=active())
    assert reply['errors']==[] and reply['writes']==0 and before==old
    planned=reply['outputs'][0];cells=expanded(planned['requests'])
    changed_old={(r,c,mask):v for(r,c,mask),v in cells.items()if r<388}
    assert len(cells[(target,1,'userEnteredFormat.backgroundColor,dataValidation')]['dataValidation']['condition']['values'])==101
    assert cells[(second,1,'userEnteredFormat.backgroundColor,dataValidation')]['dataValidation']==before['cells'][second][1]['dataValidation']
    assert cells[(9,1,'userEnteredFormat.backgroundColor,dataValidation')]['userEnteredFormat']['backgroundColor']==dict(red=1,green=.97,blue=.83)
    assert all('note'not in cell and 'userEnteredValue'not in cell for cell in cells.values())
    assert len(planned['formulaData'])==1
    assert sum(v[0]is not None for v in planned['formulaData'][0]['values'])==4


@pytest.mark.parametrize('kind',['requests','formulas'])
def test_bulk_generated_work_is_split_by_actual_utf8_payload_size_without_dropping_or_reordering(kind):
    # Unicode counts in bytes, not code points. This is planning only; lost
    # delivery is still never resent by the maintenance caller.
    items=[dict(generated='あ'*100000,index=i)for i in range(15)]
    reply=script([dict(action='capacity_batches',items=items,kind=kind)])
    assert reply['errors']==[]and reply['writes']==0
    batches=reply['outputs'][0]
    assert len(batches)==3 and [v for batch in batches for v in batch]==items
    for batch in batches:
        payload=dict(requests=batch)if kind=='requests'else dict(valueInputOption='USER_ENTERED',data=batch)
        assert len(json.dumps(payload,ensure_ascii=False,separators=(',',':')).encode())<=2000000
    rejected=script([dict(action='capacity_batches',items=[dict(generated='あ'*700000)],kind=kind)])
    assert rejected['errors']and rejected['writes']==0
