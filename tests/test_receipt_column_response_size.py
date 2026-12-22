"""Routine column reads preserve full controls below a response byte cap."""
from copy import deepcopy
import pytest
from app.receipt_review_cases import make_row
from app.drive_run_state import StateError
from test_receipt_column_layout import ColumnScriptReview,ordinary


@pytest.mark.parametrize('capacity,count',[(40,38),(100,42)])
def test_dense_controls_fit_when_pretty_response_would_be_truncated(capacity,count):
    port=ColumnScriptReview(capacity)
    entry=ordinary(count)
    port.intake(entry,make_row(entry,capacity=capacity))
    port.flags['grid_render_pretty']=True
    port.call(dict(action='column_controls'))
    sizes=port.last_reply['gridResponseSizes']
    limit=max(v['compact_bytes']for v in sizes)+1
    assert any(v['pretty_bytes']>limit for v in sizes)
    before=deepcopy(port.state)
    port.flags['grid_response_byte_limit']=limit
    result=port.call(dict(action='column_controls'))
    assert result[0][0]==entry['case_id']
    assert port.state==before and port.last_reply['writes']==0
    assert all(v['compact']for v in port.last_reply['gridReads'])
    assert all(not v['truncated'] and v['delivered_bytes']<=limit for v in port.last_reply['gridResponseSizes'])
    assert len(port.state['requests'])==1
    assert port.state['column_grid'][0][1]==entry['case_id']


@pytest.mark.parametrize('capacity',[40,100])
def test_truncated_compact_response_still_fails_without_mutation(capacity):
    port=ColumnScriptReview(capacity)
    entry=ordinary(2)
    port.intake(entry,make_row(entry,capacity=capacity))
    before=deepcopy(port.state)
    port.flags.update(grid_render_pretty=True,grid_response_byte_limit=64)
    with pytest.raises(StateError):port.call(dict(action='column_controls'))
    assert port.state==before and port.last_reply['writes']==0
    assert any(v['truncated']for v in port.last_reply['gridResponseSizes'])
