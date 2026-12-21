"""Same-tab insertion planning preserves old inputs; no live services."""
from copy import deepcopy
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
    return before,[entry],[['catalog'],['same immutable evidence']],[['requests']]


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
        assert region['startRowIndex'] in (26,388,968,1043)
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
