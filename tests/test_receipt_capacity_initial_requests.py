"""Literal initial writes compact without changing a cell, mask or geometry."""
from copy import deepcopy
import json
import pytest
from test_receipt_hosted_connection import script


def column(col,start=388,end=928):
    values=[{},dict(userEnteredValue=dict(stringValue='')),dict(userEnteredValue=dict(numberValue=0)),
        dict(userEnteredValue=dict(boolValue=False)),dict(userEnteredValue=dict(stringValue='001')),
        dict(userEnteredValue=dict(stringValue='=SUM(A1:A2)')),dict(userEnteredValue=dict(stringValue='未送信の入力'))]
    return dict(updateCells=dict(range=dict(sheetId=1,startRowIndex=start,endRowIndex=end,startColumnIndex=col,endColumnIndex=col+1),
        rows=[dict(values=[deepcopy(values[(r+col)%len(values)])])for r in range(start,end)],fields='userEnteredValue'))


def expanded(requests):
    cells={}
    for request in requests:
        if 'updateCells'not in request:continue
        u=request['updateCells'];r=u['range'];assert u['fields']=='userEnteredValue'
        for row in range(r['startRowIndex'],r['endRowIndex']):
            values=u['rows'][row-r['startRowIndex']].get('values',[])if row-r['startRowIndex']<len(u['rows'])else[]
            for col in range(r['startColumnIndex'],r['endColumnIndex']):
                key=(r['sheetId'],row,col);assert key not in cells
                cells[key]=values[col-r['startColumnIndex']]if col-r['startColumnIndex']<len(values)else{}
    return cells


@pytest.mark.parametrize('columns',[2,40,174])
def test_dense_literal_vectors_become_one_exact_rectangle_and_preserve_types(columns):
    requests=[column(c)for c in range(columns)];before=deepcopy(requests)
    result=script([dict(action='capacity_initial_requests',requests=requests)])
    assert result['errors']==[]and result['writes']==0 and result['batches']==[]and requests==before
    compact=result['outputs'][0]
    assert len(compact)==1 and expanded(compact)==expanded(requests)
    assert len(json.dumps(compact,ensure_ascii=False).encode())<len(json.dumps(requests,ensure_ascii=False).encode())


def test_holes_different_extents_and_nonvalue_barriers_are_never_filled_or_crossed():
    insert=dict(insertDimension=dict(range=dict(sheetId=1,dimension='ROWS',startIndex=388,endIndex=928),inheritFromBefore=True))
    style=dict(repeatCell=dict(range=dict(sheetId=1,startRowIndex=388,endRowIndex=928,startColumnIndex=0,endColumnIndex=10),
        cell=dict(userEnteredFormat=dict(backgroundColor=dict(red=.9))),fields='userEnteredFormat.backgroundColor'))
    requests=[insert,column(0),column(2),column(3),column(5,400,500),style,column(1)]
    result=script([dict(action='capacity_initial_requests',requests=requests)])
    assert result['errors']==[]and result['writes']==0
    compact=result['outputs'][0];assert expanded(compact)==expanded(requests)
    assert [r for r in compact if 'updateCells'not in r]==[insert,style]
    assert compact[-2]==style and compact[-1]['updateCells']['range']['startColumnIndex']==1


def test_sparse_omitted_cells_still_clear_exactly_the_original_field_mask():
    request=column(1,10,15);request['updateCells']['rows']=[{},dict(values=[]),dict(values=[{}])]
    result=script([dict(action='capacity_initial_requests',requests=[request])])
    assert result['errors']==[]and result['writes']==0
    assert expanded(result['outputs'][0])==expanded([request])


def test_fragmentation_or_sparse_padding_never_increases_request_count_or_size():
    requests=[column(0,0,10),column(1,3,7)]
    result=script([dict(action='capacity_initial_requests',requests=requests)])
    assert result['errors']==[]and result['outputs']==[requests]and result['writes']==0
    request=column(0,0,100);request['updateCells']['rows']=[]
    result=script([dict(action='capacity_initial_requests',requests=[request])])
    assert result['errors']==[]and result['outputs']==[[request]]and result['writes']==0


@pytest.mark.parametrize('fault',['overlap','different_sheet','wide_source','formula','note','mask','out_of_bounds','null_row','null_value','extra_field'])
def test_invalid_or_ambiguous_literal_updates_fail_before_any_mutation(fault):
    requests=[column(1,10,15)];u=requests[0]['updateCells']
    if fault=='overlap':requests.append(deepcopy(requests[0]))
    elif fault=='different_sheet':
        other=column(2,10,15);other['updateCells']['range']['sheetId']=2;requests.append(other)
    elif fault=='wide_source':u['range']['endColumnIndex']=3
    elif fault=='formula':u['rows'][0]=dict(values=[dict(userEnteredValue=dict(formulaValue='=1'))])
    elif fault=='note':u['rows'][0]['values'][0]['note']='Must preserve owner note'
    elif fault=='mask':u['fields']='userEnteredValue,note'
    elif fault=='out_of_bounds':u['range']['endRowIndex']=2001
    elif fault=='null_row':u['rows'][0]=None
    elif fault=='null_value':u['rows'][0]=dict(values=[dict(userEnteredValue=None)])
    else:u['unexpected']='No broad schema'
    before=deepcopy(requests);result=script([dict(action='capacity_initial_requests',requests=requests)])
    assert result['errors']and result['writes']==0 and result['batches']==[]and requests==before


def test_total_cell_bound_applies_across_nonvalue_barriers():
    # Omitted rows express an exact clear, without a giant fixture. The two
    # separate blocks must still share one finite planning-work bound.
    requests=[]
    for group in range(2):
        for col in range(200):
            request=column(col,0,1);request['updateCells']['range']['endRowIndex']=2000;request['updateCells']['rows']=[]
            requests.append(request)
        requests.append(dict(updateSheetProperties=dict(properties=dict(sheetId=1,title='Unchanged synthetic'),fields='title')))
    result=script([dict(action='capacity_initial_requests',requests=requests)])
    assert result['errors']and result['writes']==0 and result['batches']==[]
