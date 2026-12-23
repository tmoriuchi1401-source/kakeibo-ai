from copy import deepcopy
import pytest
from app import receipt_capacity_blank_grid_proof as p
from app.page_receipt_model import digest
from app.receipt_parent_recovery import financial_ranges,TABLES
from app.drive_run_state import StateError


def fixture(before_rows=2,after_rows=3):
    old=dict(spreadsheetId='synthetic',properties=dict(title='synthetic'),sheets=[dict(properties=dict(
        title=t,sheetId=i,gridProperties=dict(rowCount=before_rows,columnCount=2)))for i,t in enumerate(sorted(TABLES))])
    new=deepcopy(old);new['sheets'][0]['properties']['gridProperties']['rowCount']=after_rows
    def values(meta):
        result={}
        for render in ('FORMULA','UNFORMATTED_VALUE'):
            result[render]=[dict(range=r,majorDimension='ROWS',**(dict(values=[['synthetic header'],['same value']])if '!A1:'in r else {}))for r in financial_ranges(meta)]
        return result
    old_values=values(old);new_values=values(new)
    full=dict(metadata=new,values=new_values,financial_sha256=digest(new_values),financial_metadata_sha256=digest(new))
    proof=dict(before_financial_sha256=digest(old_values),after_financial_sha256=digest(new_values),
        before_metadata_sha256=digest(old),after_metadata_sha256=digest(new),growth=[dict(sheet_id=0,before_rows=before_rows,after_rows=after_rows)])
    return full,proof


@pytest.mark.parametrize('before,after',[(2,3),(24500,24501),(24501,24503)])
def test_empty_growth_reconstructs_exact_old_ranges_values_and_metadata(before,after):
    full,proof=fixture(before,after);copy=deepcopy(full)
    assert p.verify(full,proof)['all_new_cells_empty']
    assert full==copy


@pytest.mark.parametrize('render',['FORMULA','UNFORMATTED_VALUE'])
@pytest.mark.parametrize('cell',[0,False,' ', '=SUM(A1:A2)','new value'])
def test_new_cells_must_be_empty_even_when_value_or_sum_is_zero(render,cell):
    full,proof=fixture();full['values'][render][0]['values'].append([cell])
    full['financial_sha256']=proof['after_financial_sha256']=digest(full['values'])
    with pytest.raises(StateError):p.verify(full,proof)


@pytest.mark.parametrize('change',['old_cell','other_sheet','column_count','missing_range','range_order','unapproved_metadata','hash','duplicate_growth'])
def test_any_non_growth_or_unbound_change_is_rejected(change):
    full,proof=fixture()
    if change=='old_cell':full['values']['FORMULA'][0]['values'][0][0]='changed'
    elif change=='other_sheet':full['metadata']['sheets'][1]['properties']['gridProperties']['rowCount']+=1
    elif change=='column_count':full['metadata']['sheets'][0]['properties']['gridProperties']['columnCount']=3
    elif change=='missing_range':full['values']['FORMULA'].pop()
    elif change=='range_order':full['values']['FORMULA'].reverse()
    elif change=='unapproved_metadata':full['metadata']['properties']['title']='changed'
    elif change=='hash':proof['before_financial_sha256']='0'*64
    else:proof['growth'].append(deepcopy(proof['growth'][0]))
    full['financial_sha256']=proof['after_financial_sha256']=digest(full['values'])
    full['financial_metadata_sha256']=proof['after_metadata_sha256']=digest(full['metadata'])
    with pytest.raises(StateError):p.verify(full,proof)
