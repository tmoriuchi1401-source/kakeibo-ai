"""Same-tab insertion planning preserves old inputs; no live services."""
from copy import deepcopy
import json
import pytest
from app import receipt_review_capacity_migration as migration,receipt_review_layout as layout
from app import receipt_review_cases as general
from test_receipt_column_layout import ordinary


def fixture(count=40):
    entry=ordinary(count);row=general.make_row(entry,capacity=40);row[7]='Retained unsent memo'
    values=layout.to_column(row,entry,capacity=40)
    cells=[[dict(userEnteredValue=migration.literal(label)),dict(userEnteredValue=migration.literal(v),note='Retained '+str(i))]
        for i,((label,_),v) in enumerate(zip(layout.fields(40),values))]
    cells+=[[{},{}] for _ in range(1000-len(cells))]
    before=dict(properties=dict(sheetId=1,title='確認',gridProperties=dict(rowCount=1000,columnCount=2)),cells=cells)
    from app.page_receipt_model import digest
    source=entry['source']
    catalog=[['case_id','source_id','source_version','source_sha256','case_json','case_digest','request_id'],
        [entry['case_id'],source['source_id'],source['version'],source['sha256'],json.dumps(entry,ensure_ascii=False),digest(entry),entry['request_id']]]
    requests=[['request_id','receipt_id','source_id','source_version','source_sha256','snapshot_json','snapshot_digest','status','validation_result','updated_at']]
    return before,[entry],catalog,requests


@pytest.mark.parametrize('count',[1,40,42,100])
def test_plan_inserts_rows_without_rewriting_old_inputs_or_reminting_ids(count):
    args=fixture(count);before=deepcopy(args)
    plan=migration.prepare(*args)
    assert args==before and plan['record']['new_uuids']==plan['record']['financial_write_count']==0
    case=plan['cases'][0]
    assert case['expanded'][:6]==case['logical'][:6] and case['expanded'][7:400]==case['logical'][7:]
    assert case['entry']['request_id']==args[1][0]['request_id']
    assert [r['insertDimension']['range']['startIndex'] for r in plan['requests'][:2]]==[388,968]
    old_fields={k:i for i,(_,k) in enumerate(layout.fields(40))}
    new_fields={k:i for i,(_,k) in enumerate(layout.fields(100))}
    assert all(migration.shifted(index)==new_fields[key] for key,index in old_fields.items())
    for request in plan['requests'][2:]:
        region=request['updateCells']['range']
        if region['startColumnIndex']==0:continue
        assert region['startRowIndex'] in (25,26,27,388,968,1043)
    logical={case['entry']['case_id']:deepcopy(case['expanded'])}
    assert migration.check_restore(plan,logical,args[2],args[3])['restorable']


@pytest.mark.parametrize('change',['input','extra_item','uuid','catalog','registered'])
def test_restore_stops_over_every_new_input_or_registration(change):
    args=fixture();plan=migration.prepare(*args);case=plan['cases'][0]
    logical={case['entry']['case_id']:deepcopy(case['expanded'])};catalog=deepcopy(args[2]);requests=deepcopy(args[3])
    row=next(iter(logical.values()))
    if change=='input':row[7]='New unsent note'
    elif change=='extra_item':row[layout.item_offset(40)]='New product'
    elif change=='uuid':row[93]='different-uuid'
    elif change=='catalog':catalog.append(['new case'])
    else:requests.append(['new registration'])
    with pytest.raises(ValueError,match='preimage_changed'):migration.check_restore(plan,logical,catalog,requests)


@pytest.mark.parametrize('change',['unknown_case','tail_note','tail_formula','label','missing_case'])
def test_unknown_content_is_not_silently_dropped(change):
    args=list(fixture());before,entries,_,_=args
    if change=='unknown_case':before['cells'][0][1]['userEnteredValue']=migration.literal('unbound')
    elif change=='tail_note':before['cells'][500][1]['note']='Unsent note'
    elif change=='tail_formula':before['cells'][500][1]['userEnteredValue']=dict(formulaValue='=""')
    elif change=='label':before['cells'][1][0]['userEnteredValue']=migration.literal('changed label')
    else:entries.clear()
    with pytest.raises(ValueError):migration.prepare(*args)

def test_append_only_catalog_history_keeps_every_revision_and_latest_uuid():
    args=list(fixture());entry=args[1][0]
    args[1].insert(0,deepcopy(entry))
    args[2].append(['historical revision retained'])
    plan=migration.prepare(*args)
    assert len(plan['cases'])==1 and plan['catalog_rows']==args[2]
    assert plan['cases'][0]['entry']['request_id']==entry['request_id']

def test_blank_result_is_allowed_only_for_existing_derived_formula_cells():
    args=list(fixture());before=args[0]
    difference=next(i for i,(_,key)in enumerate(layout.fields(40))if key==5)
    before['cells'][difference][1]['userEnteredValue']=dict(formulaValue='=IF(TRUE,"",1)')
    before['cells'][difference][1].pop('effectiveValue',None)
    plan=migration.prepare(*args)
    assert plan['before']['cells'][difference][1]['userEnteredValue']==dict(formulaValue='=IF(TRUE,"",1)')
    memo=next(i for i,(_,key)in enumerate(layout.fields(40))if key==7)
    before['cells'][memo][1]['userEnteredValue']=dict(formulaValue='=""')
    with pytest.raises(ValueError):migration.prepare(*args)
    before['cells'][memo][1]['effectiveValue']=dict(stringValue='Retained unsent memo')
    with pytest.raises(ValueError):migration.prepare(*args)

def test_normalization_keeps_wide_existing_columns_metadata_and_notes():
    args=list(fixture());before=args[0]
    props=deepcopy(before['properties']);props['gridProperties']['columnCount']=281
    metadata=dict(developerMetadata=[dict(metadataId=1,metadataKey='retained',metadataValue='same')])
    chunk=dict(spreadsheetId='synthetic-book',sheets=[dict(properties=props,**metadata,data=[dict(startRow=0,startColumn=0,
        rowData=[dict(values=row)for row in before['cells']],columnMetadata=[dict(pixelSize=100),dict(pixelSize=220)])])])
    normalized=migration.normalize([chunk]);args[0]=normalized
    assert normalized['sheet_metadata']==metadata and normalized['cells'][0][1]==before['cells'][0][1]
    assert len(normalized['cells'][0])==281 and normalized['column_metadata'][1]==dict(pixelSize=220)
    plan=migration.prepare(*args)
    assert len(plan['cases'])==1 and plan['before']['properties']==props
    damaged=deepcopy(chunk);damaged['sheets'][0]['properties']['title']='different'
    with pytest.raises(ValueError):migration.normalize([chunk,damaged])

def test_planned_insertions_produce_a_valid_hundred_item_same_case_view():
    args=fixture(42);plan=migration.prepare(*args);cells=deepcopy(args[0]['cells'])
    for request in plan['requests']:
        if 'insertDimension'in request:
            region=request['insertDimension']['range'];cells[region['startIndex']:region['startIndex']]=[
                [{}for _ in cells[0]]for _ in range(region['endIndex']-region['startIndex'])]
        else:
            body=request['updateCells'];region=body['range']
            for offset,row in enumerate(body['rows']):
                for j,cell in enumerate(row.get('values',[])):
                    target=cells[region['startRowIndex']+offset][region['startColumnIndex']+j]
                    target['userEnteredValue']=deepcopy(cell['userEnteredValue']);target.pop('effectiveValue',None)
    entry=args[1][0];values=[migration.scalar(row[1])for row in cells[:len(layout.fields(100))]]
    actual=layout.from_column(values,entry);expected=plan['cases'][0]['expanded']
    assert actual[:6]==expected[:6] and actual[7:]==expected[7:]
    assert actual[93]==entry['request_id'] and cells[9][1]['note']==args[0]['cells'][9][1]['note']


@pytest.mark.parametrize('count',[1,40,42,100])
def test_actual_script_prepares_identical_plan_without_activating_hundred_slot_receiver(count):
    from test_receipt_hosted_connection import script
    args=fixture(count);plan=migration.prepare(*args)
    reply=script([dict(action='capacity_prepare',before=args[0],entries=args[1])],properties={
        'RECEIPT_REVIEW_LAYOUT_JSON':__import__('json').dumps({k:layout.manifest(40)[k]for k in ('schema','digest')})})
    assert reply['errors']==[] and reply['outputs']==[dict(cases=plan['cases'],requests=plan['requests'])]
    assert reply['writes']==0


def test_old_fold_boundary_and_custom_visibility_are_rebuilt_without_expanding_old_forty_item_group():
    from test_receipt_hosted_connection import script
    args=list(fixture(42));before=args[0]
    a,b=layout.foldable_ranges(40)[-1]
    group=dict(range=dict(sheetId=1,dimension='ROWS',startIndex=a,endIndex=b),depth=1,collapsed=True)
    before['sheet_metadata']=dict(rowGroups=[group])
    before['row_metadata']=[dict(pixelSize=34)for _ in before['cells']]
    before['row_metadata'][500]=dict(pixelSize=61,hiddenByUser=True)
    plan=migration.prepare(*args)
    assert plan['requests'][0]==dict(deleteDimensionGroup=dict(range=group['range']))
    restored=next(r['addDimensionGroup']['range']for r in plan['requests']if 'addDimensionGroup'in r)
    assert restored==group['range']and restored['endIndex']==388
    dimensions=[r['updateDimensionProperties']for r in plan['requests']if 'updateDimensionProperties'in r]
    assert any(d['range']['startIndex']==1100 and d['range']['endIndex']==1101 and d['properties']==dict(pixelSize=61,hiddenByUser=True)for d in dimensions)
    assert all(d['range']['endIndex']<=388 or 928<=d['range']['startIndex']<d['range']['endIndex']<=968 or d['range']['startIndex']>=1028 for d in dimensions)
    reply=script([dict(action='capacity_prepare',before=before,entries=args[1])])
    assert reply['errors']==[] and reply['outputs']==[dict(cases=plan['cases'],requests=plan['requests'])]and reply['writes']==0


@pytest.mark.parametrize('fault',['chart','nested_group','duplicate_group','named_protection','row_tag'])
def test_unsupported_metadata_is_stopped_without_silently_discarding_owner_objects(fault):
    from test_receipt_hosted_connection import script
    args=list(fixture());before=args[0];before['sheet_metadata']={}
    if fault=='chart':before['sheet_metadata']['charts']=[dict(chartId=3)]
    elif fault in {'nested_group','duplicate_group'}:
        a,b=layout.foldable_ranges(40)[0];g=dict(range=dict(sheetId=1,dimension='ROWS',startIndex=a,endIndex=b),depth=2 if fault=='nested_group'else 1,collapsed=False)
        before['sheet_metadata']['rowGroups']=[g]if fault=='nested_group'else[g,deepcopy(g)]
    elif fault=='named_protection':before['sheet_metadata']['protectedRanges']=[dict(protectedRangeId=1,namedRangeId='Owner-range')]
    else:before['row_metadata']=[dict(developerMetadata=[dict(metadataId=1)])]+[{}for _ in before['cells'][1:]]
    with pytest.raises(ValueError):migration.prepare(*args)
    reply=script([dict(action='capacity_prepare',before=before,entries=args[1])])
    assert reply['errors']and reply['writes']==0


def test_postimage_cell_budget_is_checked_before_any_geometry_mutation():
    from test_receipt_hosted_connection import script
    args=list(fixture());before=args[0]
    before['properties']['gridProperties']['columnCount']=500
    before['cells']=[row+[{}]*(500-len(row))for row in before['cells']]
    assert len(before['cells'])*500<=migration.MAX_CELLS<(len(before['cells'])+600)*500
    with pytest.raises(ValueError):migration.prepare(*args)
    reply=script([dict(action='capacity_prepare',before=before,entries=args[1])])
    assert reply['errors']==['review_capacity_preimage_changed_bounds']and reply['writes']==0
