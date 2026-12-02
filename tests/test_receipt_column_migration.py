"""Restore original cells/notes/validation/dimensions/protection without repost."""
from copy import deepcopy
import pytest

from app import receipt_review_layout as l
from app import receipt_review_column_migration as migration
from app import receipt_review_cases as general
from test_receipt_column_layout import ordinary


def fixture():
    entry=ordinary(8);row=general.make_row(entry)
    row[8]='register:'+entry['request_id'];row[7]='Unsent owner memo'
    row+=['ACCOUNTING_POST']+['']*13
    header=[dict(userEnteredValue=dict(stringValue='Old field '+str(n))) for n in range(112)]
    cells=[dict(userEnteredValue=migration.literal(v),effectiveValue=migration.literal(v)) for v in row]
    cells[9].update(note='Retained item note',userEnteredFormat=dict(textFormat=dict(bold=True)),
                    dataValidation=dict(condition=dict(type='TEXT_CONTAINS',values=[dict(userEnteredValue='Synthetic')])) )
    cells[2]['chipRuns']=[dict(startIndex=0,chip=dict(richLinkProperties=dict(uri=row[2])))]
    cells[6]['userEnteredValue']=dict(formulaValue='=old_bound_result_formula')
    guards=[dict(protectedRangeId=7,range=dict(sheetId=4,startRowIndex=0,endRowIndex=1),editors=dict(users=['owner@synthetic.invalid'])),
            dict(protectedRangeId=8,range=dict(sheetId=4,startColumnIndex=81,endColumnIndex=96),warningOnly=True)]
    props=dict(sheetId=4,title='確認',gridProperties=dict(rowCount=500,columnCount=112,frozenRowCount=1,frozenColumnCount=1))
    chunk=dict(spreadsheetId='synthetic-book',sheets=[dict(properties=props,protectedRanges=guards,data=[dict(
        rowData=[dict(values=header),dict(values=cells)],rowMetadata=[dict(pixelSize=21)]*500,
        columnMetadata=[dict(pixelSize=160,hiddenByUser=i in range(81,96)) for i in range(112)])])])
    before=migration.normalize([chunk]);entries=[entry];catalog=[['immutable catalog']];requests=[['immutable request/result history']]
    return before,entries,catalog,requests


def apply_cells(cells,requests):
    """Independent masked Sheets cell semantics for the restoration invariant."""
    for request in requests:
        if 'repeatCell' in request:
            u=request['repeatCell'];r=u['range']
            for row in cells[r.get('startRowIndex',0):r.get('endRowIndex',len(cells))]:
                for cell in row[r.get('startColumnIndex',0):r.get('endColumnIndex',len(row))]:
                    for key in u['fields'].split(','):
                        if key in u['cell']:cell[key]=deepcopy(u['cell'][key])
                        else:cell.pop(key,None)
        elif 'updateCells' in request:
            u=request['updateCells'];r=u['range']
            for i,row in enumerate(u['rows']):
                for j,value in enumerate(row['values']):
                    cell=cells[r['startRowIndex']+i][r['startColumnIndex']+j]
                    for key in u['fields'].split(','):
                        if key in value:cell[key]=deepcopy(value[key])
                        else:cell.pop(key,None)


def current_structure(plan):
    metadata=[]
    for request in migration.write_requests(plan):
        if 'createDeveloperMetadata' in request:
            metadata.append(dict(metadataId=1000+len(metadata),**request['createDeveloperMetadata']['developerMetadata']))
    groups=[]
    for start in range(8,40,8):
        end=min(start+8,40)
        a=next(i for i,(_,key) in enumerate(l.fields()) if key=='heading:'+str(start))
        b=next(i for i,(_,key) in enumerate(l.fields()) if key==(l.item_offset(0)+8 if end==40 else 'heading:'+str(end)))
        groups.append(dict(range=dict(sheetId=4,dimension='ROWS',startIndex=a,endIndex=b),depth=1,collapsed=True))
    return dict(current_metadata=metadata,current_groups=groups)


def test_plan_round_trip_preserves_original_uuid_input_results_notes_chips_and_cell_attributes():
    before,entries,catalog,requests=fixture();original=deepcopy((before,entries,catalog,requests))
    plan=migration.prepare(before,entries,catalog,requests)
    assert plan['record']['new_uuids']==plan['record']['financial_write_count']==0
    assert plan['target'][9][1]['userEnteredValue']==dict(stringValue='Unsent owner memo')
    product_row=next(i for i,(_,key) in enumerate(l.fields()) if key==9)
    assert plan['target'][product_row][1]['note']=='Retained item note'
    assert plan['target'][4][1]['chipRuns']==before['cells'][1][2]['chipRuns']
    wire=l.from_column([r[1]['userEnteredValue'].get('stringValue',r[1]['userEnteredValue'].get('numberValue',r[1]['userEnteredValue'].get('boolValue'))) for r in plan['target']],entries[0])
    assert wire[:112]==plan['cases'][0]['logical'][:112]
    projected=deepcopy(before['cells']);apply_cells(projected,migration.write_requests(plan))
    structure=current_structure(plan)
    restore=migration.restore_requests(plan,[wire],catalog_rows=catalog,request_rows=requests,**structure)
    apply_cells(projected,restore)
    assert [[migration.entered(c) for c in r] for r in projected]==[[migration.entered(c) for c in r] for r in before['cells']]
    assert (before,entries,catalog,requests)==original
    # Existing protection IDs/principals survive migration and restoration.
    guards=migration.protection_requests(plan)
    assert [x['updateProtectedRange']['protectedRange']['protectedRangeId'] for x in guards]==[7,8]
    assert all(x['updateProtectedRange']['fields']=='range,unprotectedRanges' for x in guards)
    assert sum('deleteDeveloperMetadata' in x for x in restore)==1
    assert sum('deleteDimensionGroup' in x for x in restore)==4


@pytest.mark.parametrize('change',['draft','extra_item','uuid','request_history','catalog'])
def test_restore_refuses_new_drafts_registrations_or_unrepresentable_extra_items(change):
    before,entries,catalog,requests=fixture();plan=migration.prepare(before,entries,catalog,requests)
    rows=[deepcopy(plan['cases'][0]['logical'])]
    if change=='draft':rows[0][7]='New unsent input'
    if change=='extra_item':rows[0][l.item_offset(8)]='New ninth item'
    if change=='uuid':rows[0][93]='another UUID'
    if change=='request_history':requests.append(['new immutable registration'])
    if change=='catalog':catalog.append(['new case'])
    with pytest.raises(ValueError,match='column_restore_new_input_or_state'):
        migration.restore_requests(plan,rows,catalog_rows=catalog,request_rows=requests,**current_structure(plan))


@pytest.mark.parametrize('change',['metadata_id','metadata_case','metadata_missing','metadata_dimension','group_extra','group_missing'])
def test_restore_stops_before_deleting_unconfirmed_metadata_or_groups(change):
    before,entries,catalog,requests=fixture();plan=migration.prepare(before,entries,catalog,requests)
    structure=current_structure(plan);metadata=structure['current_metadata'];groups=structure['current_groups']
    if change=='metadata_id':metadata[0]['metadataId']=False
    if change=='metadata_case':metadata[0]['metadataValue']='another case'
    if change=='metadata_missing':metadata.clear()
    if change=='metadata_dimension':metadata[0]['location']['dimensionRange']['dimension']='ROWS'
    if change=='group_extra':groups.append(deepcopy(groups[0]))
    if change=='group_missing':groups.pop()
    with pytest.raises(ValueError,match='column_restore_'):
        migration.restore_requests(plan,[plan['cases'][0]['logical']],catalog_rows=catalog,request_rows=requests,**structure)


@pytest.mark.parametrize('change',['formula','orphan','unsupported_object','missing_case','duplicate_case'])
def test_ambiguous_or_incomplete_old_ui_stops_before_any_plan_can_be_applied(change):
    before,entries,catalog,requests=fixture()
    if change=='formula':before['cells'][1][9]['userEnteredValue']=dict(formulaValue='=unknown_formula()')
    if change=='orphan':before['cells'][20][7]=dict(userEnteredValue=dict(stringValue='orphan draft'))
    if change=='unsupported_object':before['sheet_metadata']['charts']=[dict(chartId=17)]
    if change=='missing_case':before['cells'][1]=[{}]*112
    if change=='duplicate_case':before['cells'][2]=deepcopy(before['cells'][1])
    with pytest.raises(ValueError,match='column_migration_'):migration.prepare(before,entries,catalog,requests)
