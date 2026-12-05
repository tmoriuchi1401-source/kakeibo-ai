"""The actual empty-formula Google response observed during PR243 readback."""
from copy import deepcopy
import json

import pytest

from app import receipt_source_operation as op,receipt_review_layout as layout,receipt_review_purposes as p
from app.drive_run_state import StateError
from app.page_receipt_model import digest
from app.receipt_purpose_owner import make_pdf_case
from test_receipt_pdf_review import setup_pdf


@pytest.mark.parametrize('fault',[None,'explicit_empty','other_formula','paid_input','error','missing_numeric_sum','missing_result'])
def test_exact_empty_difference_keeps_inputs_and_never_normalizes_other_missing_results(monkeypatch,fault):
    *_,service,_entry,db,_meta=setup_pdf(monkeypatch,'pdf_accounting',item_count=1)
    service.read_categories=db.categories;uid=next(uid for r in service.store.load()['pages'].values() for uid in r['units'])
    entry=make_pdf_case(service,'pdf_accounting',uid)
    entry['draft']['amount']='' # The permitted empty draft, not a zero payment.
    entry['baseline_digest']=digest({k:v for k,v in entry.items() if k not in {'request_id','baseline_digest'}});p.check_case(entry)
    fields=layout.fields();keys=[k for _,k in fields];column=layout.to_column(p.make_row(entry),entry)
    def cell(v):
        value={} if v=='' else {('boolValue' if type(v) is bool else 'numberValue' if type(v) in {int,float} else 'stringValue'):v}
        return dict(userEnteredValue=deepcopy(value),effectiveValue=deepcopy(value))
    rows=[dict(values=[cell(label),cell(value)]) for (label,key),value in zip(fields,column)]
    at=lambda key:rows[keys.index(key)]['values'][1]
    formula='=IF(INDEX($6:$6,1,COLUMN())="","",INDEX($6:$6,1,COLUMN())-INDEX($7:$7,1,COLUMN()))'
    at(5).clear();at(5)['userEnteredValue']=dict(formulaValue=formula)
    at(8)['dataValidation']=dict(strict=True,condition=dict(type='BOOLEAN',values=[dict(userEnteredValue='register:'+entry['request_id']),dict(userEnteredValue='ready:'+entry['request_id'])]))
    props=dict(sheetId=1,title='確認',gridProperties=dict(rowCount=1000,columnCount=64,frozenRowCount=4,frozenColumnCount=1))
    tag=dict(metadataId=7,metadataKey='receipt_review_case_column_v1',metadataValue=entry['case_id'],location=dict(locationType='COLUMN',dimensionRange=dict(sheetId=1,dimension='COLUMNS',startIndex=1,endIndex=2)))
    chunks=[dict(sheets=[dict(properties=props,data=[dict(rowData=rows,columnMetadata=[{},dict(developerMetadata=[tag])])])])]
    catalog=dict(valueRanges=[dict(values=[['header'],['','','','',json.dumps(entry)]]),dict(values=[['header']])])
    record=dict(case_id=entry['case_id'],request_id=entry['request_id'],entry_digest=digest(entry))
    if fault=='explicit_empty':at(5)['effectiveValue']=dict(stringValue='')
    elif fault=='other_formula':at(5)['userEnteredValue']['formulaValue']='=IF(1,"",0)'
    elif fault=='paid_input':at('amount').update(cell(0))
    elif fault=='error':at(5)['effectiveValue']=dict(errorValue=dict(type='ERROR',message='synthetic'))
    elif fault in {'missing_numeric_sum','missing_result'}:
        target=at(4 if fault=='missing_numeric_sum' else 6);target.clear();target['userEnteredValue']=dict(formulaValue='=1')
    before=deepcopy((catalog,chunks))
    if fault in {None,'explicit_empty'}:assert op.verify_intake_view(catalog,(dict(sheets=[dict(properties=props)]),chunks),record)==entry
    else:
        with pytest.raises(StateError):op.verify_intake_view(catalog,(dict(sheets=[dict(properties=props)]),chunks),record)
    assert (catalog,chunks)==before and not db.writes
