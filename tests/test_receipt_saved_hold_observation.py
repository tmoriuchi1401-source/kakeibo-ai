"""An unchanged validation hold defers financial work; it grants no effect."""
from copy import deepcopy
from unittest.mock import Mock
import pytest

from app import pdf_intake_production as production
from app.page_receipt_model import digest
from app.receipt_item_review import prepare,card
from test_receipt_all_pdf_work import many


def held(monkeypatch,*,current_policy=True):
    context,runtime,runner,db,plans,units,projection=many(monkeypatch,first_kind='normal')
    key,uid=units[0];state=context.store.load()
    original=deepcopy(state['pages'][key]['units'][uid])
    legacy=deepcopy(original['candidate']['record']['legacy'])
    legacy['hard_issues'].append('reread_item_structure_changed')
    legacy.pop('candidate_digest');legacy['candidate_digest']=digest(legacy)
    record=prepare(legacy,db.categories())
    unit=state['pages'][key]['units'][uid]
    unit['candidate'].update(record=record,view=card(record,categories=db.categories()))
    if current_policy:
        from app.pdf_saved_analysis_revision import INITIAL_POLICY
        state['pages'][key]['analysis']['parser_policy']=INITIAL_POLICY
    unit['status']='needs_review';state['generation']+=1;context.store.save(state)
    return context,runtime,runner,db,plans,units,projection,original


def test_unchanged_structure_hold_skips_financial_preparation_while_two_other_originals_post(monkeypatch):
    context,runtime,runner,db,plans,units,projection,_=held(monkeypatch)
    key,uid=units[0];before=deepcopy(context.store.load()['pages'][key])
    post=runner.post_normal
    def normal(k,u,**kwargs):
        assert u!=uid,'Known incomplete candidate must not begin financial preparation'
        return post(k,u,**kwargs)
    runner.post_normal=normal
    def link(_runtime,_runner,k,u,_original):
        assert u!=uid,'The same validator also rejects existing-purchase linking'
        return None
    monkeypatch.setattr('app.receipt_normal_pdf_posting.link_existing_unit',link)
    result=production.process(context,None,plans,apply=True,financial_write=True,unified_runtime=runtime)
    assert result['written']==2 and len(db.writes)==6
    assert context.store.load()['pages'][key]==before
    assert all(context.store.load()['pages'][k]['units'][u]['readback']for k,u in units[1:])
    projection.unit.assert_any_call(key,uid);runner.analyze.assert_not_called()
    snapshot=deepcopy(db.data)
    assert production.process(context,None,plans,apply=True,financial_write=True,unified_runtime=runtime)['written']==0
    assert db.data==snapshot and len(db.writes)==6


def test_legacy_policy_hold_uses_analysis_admission_without_financial_shortcut_or_auto_approval(monkeypatch):
    context,runtime,runner,db,plans,units,projection,_=held(monkeypatch,current_policy=False)
    key,uid=units[0];before=deepcopy(context.store.load()['pages'][key])
    runner.analyze.side_effect=None;runner.analyze.return_value=dict(status='units_observed',units=1)
    result=production.process(context,None,plans,apply=True,financial_write=True,unified_runtime=runtime)
    runner.analyze.assert_called_once();assert runner.analyze.call_args.args==(key,)
    assert result['written']==2 and len(db.writes)==6 and context.store.load()['pages'][key]==before
    projection.unit.assert_any_call(key,uid)


def test_saved_hold_is_read_only_and_rechecks_the_exact_current_unit(monkeypatch):
    context,runtime,runner,db,_,units,_,_=held(monkeypatch)
    key,uid=units[0];before=deepcopy(context.store.load());unit=before['pages'][key]['units'][uid]
    reads=Mock(wraps=context.store.io.read_versioned);context.store.io.read_versioned=reads
    assert production._unchanged_saved_hold(context,runner,key,uid,unit)==dict(status='needs_review',write=0)
    assert reads.call_count==1
    assert context.store.load()==before and not db.writes
    runtime.writer.authority.check.assert_not_called();runner.analyze.assert_not_called()


def test_new_real_unknown_intent_cannot_be_hidden_by_an_older_hold_observation(monkeypatch):
    context,runtime,runner,db,_,units,_,original=held(monkeypatch)
    key,uid=units[0];old=deepcopy(context.store.load()['pages'][key]['units'][uid])
    state=context.store.load();state['pages'][key]['units'][uid]=original
    state['generation']+=1;context.store.save(state)
    db.fail_after=1
    assert runner.post_normal(key,uid,apply=True)['retry_allowed']is False
    current=deepcopy(context.store.load());financial=deepcopy(db.data)
    assert current['pages'][key]['units'][uid]['intent']['status']!='complete'
    assert production._unchanged_saved_hold(context,runner,key,uid,old)is None
    assert context.store.load()==current and db.data==financial and len(db.writes)==1


@pytest.mark.parametrize('field',['posting','confirmation_journal','ui_projected','posting_authority','intent','readback'])
def test_retained_posting_or_review_ownership_does_not_enter_the_shortcut(monkeypatch,field):
    context,_,runner,db,_,units,_,_=held(monkeypatch)
    key,uid=units[0];unit=deepcopy(context.store.load()['pages'][key]['units'][uid])
    if field in {'intent','posting_authority','readback'}:unit[field]={'retained':'synthetic'}
    else:unit['candidate'][field]=True
    assert production._unchanged_saved_hold(context,runner,key,uid,unit)is None
    assert not db.writes


def test_ready_candidates_still_use_the_full_existing_financial_path(monkeypatch):
    context,runtime,runner,db,plans,units,_=many(monkeypatch,first_kind='normal')
    guarded=runner.post_normal;calls=[]
    def normal(key,uid,**kwargs):
        assert kwargs['execution_guard']is not None
        calls.append(uid);return guarded(key,uid,**kwargs)
    runner.post_normal=normal
    result=production.process(context,None,plans,apply=True,financial_write=True,unified_runtime=runtime)
    assert result['written']==3 and len(db.writes)==9 and set(calls)=={u for _,u in units}
    assert all(context.store.load()['pages'][k]['units'][u]['readback']for k,u in units)
