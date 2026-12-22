"""Whole writable-tab evidence survives bounded, incomplete GET responses."""
from copy import deepcopy
import pytest
from test_receipt_hosted_connection import script


def fixture(rows=1000,columns=18):
    grid=[['']*columns for _ in range(rows)]
    cells={}
    for row,col,value in ((0,0,'identity'),(443,2,0),(700,columns-1,False),(rows-1,columns-1,'last owner note')):
        grid[row][col]=value
        cells[f'{row+1}:{col+1}']=dict(userEnteredValue=dict(
            boolValue=value)if type(value)is bool else dict(numberValue=value)if type(value)is int else dict(stringValue=value),
            note='Preserved annotation',userEnteredFormat=dict(wrapStrategy='WRAP'))
    return dict(column_grid=grid,column_cells=cells,ui_width=columns,
        column_grid_properties=dict(rowCount=rows,columnCount=columns,frozenRowCount=4,frozenColumnCount=1))


def run(value,**fault):
    return script([dict(action='capacity_grid_backup')],**value,**fault)


@pytest.mark.parametrize('fault',[
    dict(grid_malformed_over_cells=4000),dict(grid_oversized_over_cells=4000)])
def test_successful_but_incomplete_or_large_reads_subdivide_without_losing_owner_cells_or_metadata(fault):
    value=fixture();unchanged=deepcopy(value)
    baseline=run(value);reply=run(value,**fault)
    assert baseline['errors']==reply['errors']==[]
    assert reply['outputs']==baseline['outputs'] and value==unchanged
    assert reply['writes']==baseline['writes']==0 and reply['properties']==baseline['properties']
    assert len(reply['gridReads'])>len(baseline['gridReads'])
    assert all(v['compact']and v['cells']<=16000 for v in reply['gridReads'])
    assert 0<len(reply['sleeps'])and all(0<v<=1200 for v in reply['sleeps'])


def test_hundred_slot_height_and_wide_tab_are_fully_collected_including_last_cell():
    value=fixture(rows=1600,columns=161);reply=run(value)
    assert reply['errors']==[]and reply['writes']==0
    source=reply['outputs'][0]['source']
    assert source['properties']['gridProperties']['rowCount']==1600
    assert reply['outputs'][0]['values'][-1][-1]=='last owner note'
    assert source['column_metadata']==[{}for _ in range(161)]
    assert source['row_metadata']==[{}for _ in range(1600)]
    assert all(v['compact']and v['cells']<=16000 for v in reply['gridReads'])


def test_single_row_malformed_body_stops_without_writes_or_setting_changes():
    reply=run(fixture(),grid_malformed_over_cells=1,grid_malformed_single_row=True)
    assert reply['errors']==['column_cutover_read_unknown']and reply['outputs']==[None]
    assert reply['writes']==0 and len(reply['gridReads'])<96


def test_changed_sheet_metadata_between_subranges_still_stops():
    reply=run(fixture(),grid_metadata_drift_after=2)
    assert reply['errors']==['column_cutover_concurrent_edit']and reply['writes']==0


def test_http_rejection_is_never_subdivided_or_resent():
    reply=run(fixture(),read_http_fault=429)
    assert reply['errors']==['column_cutover_read_unknown']and reply['writes']==0
    assert reply['restGets']==1


def test_excessive_read_subdivision_fails_with_finite_request_budget():
    reply=run(fixture(),grid_malformed_over_cells=1)
    assert reply['errors']==['column_cutover_read_budget']and reply['writes']==0
    assert reply['restGets']==96
