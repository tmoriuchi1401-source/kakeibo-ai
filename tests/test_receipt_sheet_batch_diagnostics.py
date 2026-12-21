"""Reproduce a rejected cutover batch without publishing its private response."""
from copy import deepcopy
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.drive_run_state import StateError
from app.receipt_execution_diagnostics import failure,child_failure,remote_sheet_batch,safe
from app.receipt_hosted import ReceiptOwner
from app.receipt_hosted_review import OwnerReviewPort
from app import receipt_review_column_cutover as c
from test_receipt_column_layout import script
from test_receipt_column_cutover import script_fixture
from app import receipt_review_layout as layout


def test_actual_script_rejection_survives_rpc_child_parent_as_bounded_metadata_only():
    private='SYNTHETIC_PRIVATE_CELL_TOKEN_AND_ORIGINAL_URL'
    requests=[dict(updateCells={})]
    reply=script([dict(action='review_batch',requests=requests)],batch_rejection=dict(http=400,body=json.dumps(dict(error=dict(
        status='INVALID_ARGUMENT',message='Invalid requests[0].updateCells: '+private)))))
    marker='review_write_unknown|http=400|request=0|kind=updateCells|status=INVALID_ARGUMENT'
    assert reply['errors']==[marker] and reply['writes']==0 and len(reply['batches'])==1
    assert private not in json.dumps(reply)
    session=Mock()
    session.post.return_value=SimpleNamespace(status_code=200,json=lambda:dict(done=True,error=dict(code=3,details=[
        dict(errorMessage='Error: '+marker,errorType=private,scriptStackTraceElements=[dict(function=private,lineNumber=1)])])))
    port=OwnerReviewPort(session,'synthetic-script-id','synthetic-deployment-id')
    with pytest.raises(StateError,match='receipt_review_rpc_unknown') as caught:
        port.cutover_columns('apply','a'*64,'synthetic-native-file','b'*64)
    diagnostic=failure(caught.value,phase='owner')
    expected=dict(http=400,request=0,kind='updateCells',status='INVALID_ARGUMENT')
    assert diagnostic['rpc_error']=='remote_exception' and diagnostic['sheets_batch']==expected
    assert child_failure(json.dumps(dict(failure=1,receipt_diagnostic=diagnostic)),private,default_phase='context')==diagnostic
    assert private not in json.dumps(diagnostic) and session.post.call_count==1


@pytest.mark.parametrize('body,expected',[
    ('<html>SYNTHETIC_PRIVATE_TOKEN</html>',dict(http=503,request=-1,kind='unknown',status='UNKNOWN')),
    (json.dumps(dict(error=dict(status='SYNTHETIC_PRIVATE',message='Invalid requests[9].updateCells: SYNTHETIC_PRIVATE'))),
        dict(http=503,request=-1,kind='unknown',status='UNKNOWN')),
    (json.dumps(dict(error=dict(status='UNAVAILABLE',message='SYNTHETIC_PRIVATE'))),
        dict(http=503,request=-1,kind='unknown',status='UNAVAILABLE')),
])
def test_malformed_or_unbound_response_never_publishes_arbitrary_text(body,expected):
    reply=script([dict(action='review_batch',requests=[dict(updateCells={})])],batch_rejection=dict(http=503,body=body))
    marker=reply['errors'][0]
    assert 'SYNTHETIC_PRIVATE' not in marker and reply['writes']==0 and len(reply['batches'])==1
    assert remote_sheet_batch([dict(errorMessage='Error: '+marker)])==expected
    assert remote_sheet_batch([dict(errorMessage=marker+' SYNTHETIC_PRIVATE')])=={}
    assert safe(dict(sheets_batch=dict(expected,private='SYNTHETIC_PRIVATE')))=={}
    assert safe(dict(sheets_batch=dict(expected,http=True)))=={}


def test_rejected_first_cutover_batch_keeps_old_ui_archive_and_stop_without_retry(monkeypatch):
    runtime,native,config,original,archive,port,db,parent,ai=script_fixture(monkeypatch)
    before=deepcopy((db.rows,parent.value,native.value['receipt_hosted_v1'],port.state))
    # The Google rejection reason below is synthetic, not a diagnosis of the
    # production incident. Exercise the actual first-batch failure boundary.
    port.flags['batch_rejection']=dict(http=400,body=json.dumps(dict(error=dict(status='INVALID_ARGUMENT',
        message='Invalid requests[0].repeatCell: SYNTHETIC_REJECTION'))))
    with pytest.raises(StateError,match='review_write_unknown'):
        c.cutover(native,config,capture=lambda:deepcopy(original),observe=lambda:'unchanged',guard=runtime.writer.authority.check,
            port=port,verify=lambda *_:pytest.fail('must not verify a rejected batch'),apply=True)
    key=c.digest(config);record=deepcopy(native.value[c.HISTORY][key])
    assert record['phase']=='started' and c.unpack_archive(record['archive_packed'])==archive
    assert port.state['properties']['RECEIPT_REVIEW_STOPPED']=='column_cutover:'+key
    for k,v in before[3].items():
        if k!='properties':assert port.state[k]==v
    assert (db.rows,parent.value,native.value['receipt_hosted_v1'])==before[:3]
    count=len(port.calls)
    with pytest.raises(StateError,match='unknown_no_retry'):ReceiptOwner(native)
    with pytest.raises(StateError):
        c.cutover(native,config,capture=lambda:deepcopy(original),observe=lambda:'unchanged',guard=runtime.writer.authority.check,
            port=port,verify=lambda *_:pytest.fail('no retry'),apply=True)
    assert len(port.calls)==count and native.value[c.HISTORY][key]==record
    assert db.calls==ai.analyze_receipt.call_count==0 and all(x['phase']=='ready' for x in parent.value['sources'].values())


def test_native_adjacent_groups_merge_and_reject_before_any_batch_effect_but_heading_gaps_work():
    fixed=script([dict(action='column_groups',create=True)])['outputs'][0]
    old=deepcopy(fixed)
    for request in old:
        body=next(iter(request.values()));r=body.get('range',body.get('dimensionGroup',{}).get('range'))
        r['startIndex']-=1
    # The historical consecutive groups merge in Google; their following
    # exact-range update must fail atomically even after a prior cell request.
    write=dict(updateCells=dict(range=dict(sheetId=1,startRowIndex=0,endRowIndex=1,startColumnIndex=1,endColumnIndex=2),
        rows=[dict(values=[dict(userEnteredValue=dict(stringValue='Synthetic changed'))])],fields='userEnteredValue'))
    initial=[['Synthetic original']]
    rejected=script([dict(action='review_batch',requests=[write,*old])],column_grid=initial)
    assert rejected['errors']==['missing row group'] and rejected['writes']==0 and rejected['column_grid']==initial
    accepted=script([dict(action='review_batch',requests=fixed)],column_grid=[[] for _ in layout.fields()])
    assert accepted['errors']==[] and len(accepted['column_row_groups'])==len(layout.foldable_ranges())
    spans=[(g['range']['startIndex'],g['range']['endIndex']) for g in accepted['column_row_groups']]
    assert spans==layout.foldable_ranges() and all(a[1]<b[0] for a,b in zip(spans,spans[1:]))
    for a,_ in spans:
        assert str(layout.fields()[a-1][1]).startswith('heading:')
        assert accepted['column_row_metadata'][a-1].get('hiddenByUser') is not True


def test_actual_style_batch_preserves_source_hyperlink_and_number_format():
    styles=script([dict(action='column_styles',columns=2)])['outputs'][0]
    link=dict(uri='https://example.invalid/synthetic-original')
    cell=dict(userEnteredValue=dict(stringValue='Synthetic original link'),userEnteredFormat=dict(
        textFormat=dict(link=link,underline=True),numberFormat=dict(type='TEXT')))
    result=script([dict(action='review_batch',requests=styles)],column_grid=[[] for _ in layout.fields()],column_cells={'5:2':cell})
    assert result['errors']==[]
    actual=result['column_cells']['5:2']
    assert actual['userEnteredFormat']['textFormat']['link']==link
    assert actual['userEnteredFormat']['numberFormat']==cell['userEnteredFormat']['numberFormat']


def test_native_value_run_write_needs_archived_link_reapplied_last_in_same_batch():
    target=[[{},{}] for _ in range(5)]
    link=dict(uri='https://example.invalid/synthetic-retained-link')
    target[4][1]=dict(userEnteredValue=dict(stringValue='Synthetic original'),userEnteredFormat=dict(textFormat=dict(link=link)))
    restore=script([dict(action='column_links',target=target)])['outputs'][0]
    write=dict(updateCells=dict(range=dict(sheetId=1,startRowIndex=0,endRowIndex=5,startColumnIndex=0,endColumnIndex=2),
        rows=[dict(values=r) for r in target],fields='userEnteredValue,userEnteredFormat,textFormatRuns,chipRuns'))
    result=script([dict(action='review_batch',requests=[write,*restore])],column_grid=[[] for _ in layout.fields()])
    assert result['errors']==[] and result['column_cells']['5:2']['userEnteredFormat']['textFormat']['link']==link
    assert len(result['batches'])==1
    target[4][1]['textFormatRuns']=[dict(startIndex=0,format=dict(bold=True))]
    assert script([dict(action='column_links',target=target)])['errors']==['column_cutover_mixed_link_mapping']


def test_column_binding_reads_native_dimension_metadata_and_rejects_sheet_level_substitute():
    from test_receipt_column_layout import ColumnScriptReview,ordinary
    from app import receipt_review_cases as general
    entry=ordinary(1);port=ColumnScriptReview();port.intake(entry,general.make_row(entry))
    assert port.state['column_cells']['5:2']['userEnteredFormat']['textFormat']['link']['uri']==general.make_row(entry)[2]
    port.call(dict(action='column_controls'))  # Real reader and native checkbox rule.
    port.flags['column_tags_at_sheet']=True
    with pytest.raises(StateError,match='review_layout_metadata_binding'):port.call(dict(action='column_controls'))
