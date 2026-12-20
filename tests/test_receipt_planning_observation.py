"""One planning observation is not authority; effect boundaries stay fresh."""
from copy import deepcopy
from unittest.mock import Mock
import pytest

from app import pdf_intake_production as production
from app.pdf_intake_runner import PageIntake
from test_receipt_all_pdf_work import many
from test_pdf_intake_authority import RAW


def test_one_planning_read_precedes_first_source_and_posting_still_reads_fresh(monkeypatch):
    context,runtime,runner,db,plans,units,_=many(monkeypatch)
    reads=Mock(wraps=context.store.io.read_versioned)
    context.store.io.read_versioned=reads
    admission=[]
    def source(_):
        admission.append(reads.call_count)
        return RAW
    context.source=source
    result=production.process(context,None,plans,apply=True,financial_write=True,unified_runtime=runtime)
    assert admission[0]==1
    assert reads.call_count>len(admission) and result['written']==2 and len(db.writes)==6
    assert all(context.store.load()['pages'][key]['units'][uid]['readback']for key,uid in units[1:])
    runner.analyze.assert_not_called()
    before=deepcopy(db.data)
    assert production.process(context,None,plans,apply=True,financial_write=True,unified_runtime=runtime)['written']==0
    assert db.data==before and len(db.writes)==6


def test_unknown_added_after_selection_blocks_ai_and_preserves_other_originals(monkeypatch):
    context,runtime,runner,db,plans,units,_=many(monkeypatch,first_kind='normal')
    key,uid=units[0];sid=plans[0]['source_id']
    state=context.store.load()
    state['pages'][key].update(status='observed',analysis={},units={})
    other=next(k for k,p in state['pages'].items()if p['page']['source']['source_file_id']==sid and k!=key)
    state['pages'][other].update(status='observed',analysis={},units={})
    state['generation']+=1;context.store.save(state)
    injected=[]
    def source(_):
        if not injected:
            latest=context.store.load()
            latest['pages'][other]['status']='analysis_started'
            protected=deepcopy(latest['pages'][other])
            latest['generation']+=1;context.store.save(latest)
            injected.append(protected)
        return RAW
    context.source=source
    runner.analyze=PageIntake.analyze.__get__(runner)
    runner.analyzer_factory=Mock(side_effect=AssertionError('New UNKNOWN must block before AI'))
    result=production.process(context,None,plans,apply=True,financial_write=True,unified_runtime=runtime)
    assert result['written']==2 and len(db.writes)==6
    assert context.store.load()['pages'][other]==injected[0]
    assert context.store.load()['pages'][key]['analysis']=={}
    runner.analyzer_factory.assert_not_called()


@pytest.mark.parametrize('elapsed',[100,241])
def test_retry_becoming_due_after_planning_cannot_use_write_reserve_or_unselected_slot(monkeypatch,elapsed):
    from app import pdf_analysis_outcomes as outcomes
    from app.receipt_work_window import WorkWindow
    context,runtime,runner,db,plans,units,_=many(monkeypatch,first_kind='normal')
    key,_=units[0]
    state=context.store.load();state['pages'][key].update(status='observed',analysis={},units={})
    state['generation']+=1;context.store.save(state)
    now=[0];due=[False]
    context.work_window=WorkWindow({'RECEIPT_WORK_WINDOW_START':'0'},clock=lambda:now[0])
    monkeypatch.setattr(production,'monotonic',lambda:now[0])
    monkeypatch.setattr(outcomes,'due',lambda *_:due[0])
    fair=production._fair_work
    def selection(*args,**kwargs):
        # Due/cooldown changes between the pending list and the fair selector.
        due[0]=True;now[0]=elapsed
        return fair(*args,**kwargs)
    monkeypatch.setattr(production,'_fair_work',selection)
    result=production.process(context,None,plans,apply=True,financial_write=True,unified_runtime=runtime)
    assert result['written']==2 and len(db.writes)==6
    assert context.store.load()['pages'][key]['analysis']=={}
    runner.analyze.assert_not_called()


def test_expired_ai_admission_defers_before_original_or_repeated_registry_reads(monkeypatch):
    from app.receipt_work_window import WorkWindow
    context,runtime,runner,db,plans,units,_=many(monkeypatch,first_kind='normal')
    key,_=units[0];state=context.store.load()
    state['pages'][key].update(status='observed',analysis={},units={})
    state['generation']+=1;context.store.save(state)
    before=deepcopy(context.store.load())
    reads=Mock(wraps=context.store.io.read_versioned);context.store.io.read_versioned=reads
    context.source=Mock(side_effect=AssertionError('No IO for time-deferred fresh work'))
    context.work_window=WorkWindow({'RECEIPT_WORK_WINDOW_START':'0'},clock=lambda:241)
    monkeypatch.setattr(production,'monotonic',lambda:241)
    result=production.process(context,None,plans[:1],apply=True,financial_write=True,unified_runtime=runtime)
    assert result['deferred']==result['pdf_budget_deferred']==1
    assert reads.call_count==1
    context.source.assert_not_called();runner.analyze.assert_not_called()
    assert context.store.load()==before and not db.writes
