from copy import deepcopy
from types import SimpleNamespace
import pytest
from app.sheets import SheetsDB,HEADERS
from app.pdf_intake_runner import ledger_snapshot,exact_readback,ScopedWriter
from app.drive_run_state import StateError
from app.page_receipt_model import digest
from test_pdf_intake_runner import rig

def transport():
    calls=[];data={t:[deepcopy(HEADERS[t])]for t in ('レシート','支出明細','取込データ')}
    formula=deepcopy(data)
    def batch(**kwargs):
        calls.append(deepcopy(kwargs));source=data if kwargs['valueRenderOption']=='UNFORMATTED_VALUE'else formula
        result=dict(valueRanges=[dict(values=deepcopy(source[r.split("'")[1]]))for r in kwargs['ranges']])
        return SimpleNamespace(execute=lambda:result)
    api=SimpleNamespace(batchGet=batch,get=lambda **_:pytest.fail('individual GET must not be used'))
    db=object.__new__(SheetsDB);db.sid='synthetic-ledger';db.svc=SimpleNamespace(spreadsheets=lambda:SimpleNamespace(values=lambda:api))
    db._execute_sheet_read=lambda request:request().execute()
    return db,data,formula,calls

def test_real_sheets_transport_reads_identical_three_tables_with_two_fresh_requests():
    db,data,formula,calls=transport();first=ledger_snapshot(db)
    assert first==[data,formula] and len(calls)==2
    assert [c['valueRenderOption']for c in calls]==['UNFORMATTED_VALUE','FORMULA']
    assert all(c['dateTimeRenderOption']=='SERIAL_NUMBER'for c in calls)
    assert calls[0]['ranges']==calls[1]['ranges']==["'レシート'!A1:I10000","'支出明細'!A1:M10000","'取込データ'!A1:L10000"]
    data['レシート'].append(['changed']);formula['レシート'].append(['=changed'])
    second=ledger_snapshot(db)
    assert second!=first and len(calls)==4 and first[0]['レシート']==[HEADERS['レシート']]

@pytest.mark.parametrize('change',['literal_header','formula_header','extent','range_count','failure'])
def test_batch_errors_never_fall_back_or_weaken_existing_schema_and_extent_limits(change):
    db,data,formula,calls=transport()
    if change=='literal_header':data['レシート'][0]=['changed']
    elif change=='formula_header':formula['支出明細'][0]=['changed']
    elif change=='extent':data['取込データ']+=[[]for _ in range(9999)]
    elif change=='range_count':db.get_formula_ranges=lambda _:[]
    else:db.get_raw_ranges=lambda _:(_ for _ in ()).throw(TimeoutError())
    with pytest.raises((StateError,TimeoutError)):ledger_snapshot(db)
    assert len(calls)<=2

def test_exact_prefix_readback_observes_unrelated_formula_change_without_caching():
    runner,key,uid,db=rig();planned=runner.post_normal(key,uid)['plan'];batch_calls=[]
    formula_override={}
    def read(ranges,render):
        batch_calls.append(render)
        rows=[db.get_raw(region)for region in ranges]
        if render=='formula':
            for region,value in zip(ranges,rows):
                if region in formula_override:value.extend(deepcopy(formula_override[region]))
        return rows
    db.get_raw_ranges=lambda ranges:read(ranges,'literal');db.get_formula_ranges=lambda ranges:read(ranges,'formula')
    before=digest(ledger_snapshot(db));writer=ScopedWriter(db,db.categories(),planned,before)
    first=planned['operations'][0];writer.append(first['table'],first['rows'])
    assert exact_readback(db,dict(operations=planned['operations'][:1]),before)=='complete'
    formula_override["'取込データ'!A1:L10000"]=[['=new unrelated formula']]
    assert exact_readback(db,dict(operations=planned['operations'][:1]),before)=='partial_or_unknown'
    second=planned['operations'][1]
    with pytest.raises(StateError,match='prefix_readback'):writer.append(second['table'],second['rows'])
    assert len(db.writes)==1 and batch_calls==['literal','formula']*(len(batch_calls)//2)
