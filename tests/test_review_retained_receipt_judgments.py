"""A completed itemized receipt is never a new legacy aggregate request."""
import json
from types import SimpleNamespace
from copy import deepcopy

import pytest

from app import production_flow as flow
from app.production_run import execute_serial
from app.drive_run_state import StateError
from app.review_pipeline import ReviewApprovalPipeline
from test_review_pipeline import FakeDB


@pytest.mark.parametrize('status',['解析済','confirmed','manual_duplicate_excluded','manual_expense','matched_receipt','要確認'])
@pytest.mark.parametrize('source,iid',[('receipt','legacy-without-prefix'),('PayPay','receipt:synthetic')])
def test_retained_receipt_judgment_never_posts_or_becomes_execution_error(status,source,iid):
    db=FakeDB(source=source,status=status,import_id=iid)
    original=deepcopy(db.get('要確認!A2:V')[0])
    outcome=ReviewApprovalPipeline(db).apply()
    assert outcome['requested']==outcome['held']==1
    assert outcome['errors']==outcome['applied']==outcome['expenses_created']==outcome['expenses_excluded']==0
    assert not db.appended and not db.updated.get('取込データ') and not db.updated.get('支出明細')
    current=db.updated['要確認'][0][1]
    assert current[:16]==original[:16] and current[17:]==(['']*5)


def test_actual_parent_child_result_boundary_does_not_leave_pending_for_retained_receipt(monkeypatch):
    from app.production_ledger import ProductionLedger,initial_ledger
    from app.drive_run_state import StateBinding
    binding=StateBinding('production_run','synthetic-sheet','synthetic-folder','synthetic-parent')
    class Memory:
        raw=initial_ledger(binding)
        def read(self):return self.raw
        def write(self,value):self.raw=value
    parent=ProductionLedger(Memory(),binding)
    db=FakeDB(source='receipt',status='解析済',import_id='receipt:completed-itemized')
    def child(args,**kwargs):
        assert args==flow.command('review_apply',apply=True)
        assert kwargs['capture_output'] and 'GOOGLE_RECEIPT_OWNER_TOKEN_JSON' not in kwargs['env']
        return SimpleNamespace(returncode=0,stdout=repr(ReviewApprovalPipeline(db).apply()),stderr='')
    monkeypatch.setattr(flow.subprocess,'run',child)
    def run():
        parent.begin('review_apply','a'*32)
        try:
            result=flow.invoke('review_apply',apply=True,env={})
            parent.complete('review_apply',result,0)
            return result
        except Exception:
            parent.fail('review_apply');raise
    report=execute_serial({'review_apply':run},history=parent.value['sources'],selected_sources=frozenset({'review_apply'}),require_omitted_ready=True)
    assert report['success'] and parent.value['sources']['review_apply']['phase']=='ready'
    assert not parent.value['sources']['review_apply']['attempt'] and not db.appended


def test_unrelated_invalid_input_still_fails_existing_guard(monkeypatch):
    db=FakeDB(source='PayPay',status='manual_expense',import_id='paypay:already-posted')
    result=ReviewApprovalPipeline(db).apply()
    assert result['errors']==1 and not db.appended
    monkeypatch.setattr(flow.subprocess,'run',lambda *a,**kw:SimpleNamespace(returncode=0,stdout=json.dumps(result),stderr=''))
    with pytest.raises(StateError,match='source_reported_failure'):flow.invoke('review_apply',apply=True,env={})
