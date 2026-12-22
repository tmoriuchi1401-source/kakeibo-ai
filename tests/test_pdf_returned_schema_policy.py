"""One current-policy evaluation for a positively returned old rejection."""
from copy import deepcopy
import pytest
from app import pdf_analysis_outcomes as outcomes
from app.pdf_intake_registry import validate
from app.drive_run_state import StateError
from test_pdf_analysis_outcomes import setup,error


def old_rejection(runner,key,now,*,provenance=False):
    current=runner.store.load();reserved=deepcopy(current['pages'][key]);reserved['status']='analysis_started'
    evidence=dict(run_id=123,sha='a'*40,evidence_digest='b'*64)if provenance else None
    record=outcomes.finish_known(reserved,'response_schema',now,calls=None if provenance else 1,
        responses=None if provenance else 1,provenance=evidence)
    current['pages'][key]=record;current['generation']+=1;runner.store.save(current)
    return deepcopy(record)


@pytest.mark.parametrize('provenance',[False,True])
def test_old_returned_rejection_gets_one_new_policy_attempt_and_keeps_old_evidence(monkeypatch,provenance):
    runner,keys,now,calls=setup(monkeypatch,error('schema'))
    old=old_rejection(runner,keys[0],now[0],provenance=provenance)
    assert outcomes.due(old,now[0])
    runner.analyze(keys[0]);current=runner.store.load()['pages'][keys[0]]
    assert current[outcomes.KEY][0]==old[outcomes.KEY][0] and len(current[outcomes.KEY])==2
    assert current[outcomes.KEY][-1]['diagnostics']['response_schema_policy_version']==outcomes.RESPONSE_SCHEMA_POLICY_VERSION
    assert not outcomes.due(current,now[0])
    runner.analyze(keys[0]);assert len(calls)==1 and not runner.db.writes


@pytest.mark.parametrize('fault',['unknown','saved_analysis','owned_units','pending_reading','future_retry','max_attempts',
    'current_policy','future_policy','boolean_policy','no_returned_response','unproven_old_counts'])
def test_policy_upgrade_never_replays_unknown_or_replaces_owned_or_saved_work(monkeypatch,fault):
    runner,keys,now,calls=setup(monkeypatch,error('schema'));old=old_rejection(runner,keys[0],now[0]);record=deepcopy(old)
    if fault=='unknown':record['status']='analysis_started'
    elif fault=='saved_analysis':record['analysis']={'saved':'immutable'}
    elif fault=='owned_units':record['units']={'owned':'immutable'}
    elif fault=='pending_reading':record['analysis_checkpoint']={'pending':{'unanswered':True}}
    elif fault=='future_retry':record[outcomes.RETRY_KEY]={'retry_after':now[0]+1}
    elif fault=='max_attempts':record[outcomes.KEY]*=outcomes.MAX_ATTEMPTS
    elif fault in {'current_policy','future_policy','boolean_policy'}:
        version=outcomes.RESPONSE_SCHEMA_POLICY_VERSION if fault=='current_policy'else outcomes.RESPONSE_SCHEMA_POLICY_VERSION+1 if fault=='future_policy'else True
        record[outcomes.KEY][-1]['diagnostics']={'response_schema_policy_version':version}
    elif fault=='no_returned_response':record[outcomes.KEY][-1]['responses']=0
    else:record[outcomes.KEY][-1].update(calls=None,responses=None)
    before=deepcopy(record);assert not outcomes.due(record,now[0])
    assert record==before and runner.store.load()['pages'][keys[0]]==old and not calls and not runner.db.writes


@pytest.mark.parametrize('field,value',[('run_id',True),('run_id',0),('sha',None),('sha','bad'),('evidence_digest',None),('evidence_digest','bad')])
def test_malformed_historical_provenance_is_not_evidence_of_a_returned_response(monkeypatch,field,value):
    runner,keys,now,calls=setup(monkeypatch,error('schema'));record=old_rejection(runner,keys[0],now[0],provenance=True)
    record[outcomes.KEY][-1]['provenance'][field]=value
    assert not outcomes.due(record,now[0]) and not calls and not runner.db.writes


@pytest.mark.parametrize('version',[0,True,3,'2',None])
def test_policy_marker_is_strict_and_never_makes_an_invalid_registry_valid(monkeypatch,version):
    runner,keys,now,_=setup(monkeypatch,error('schema'));old_rejection(runner,keys[0],now[0])
    current=runner.store.load();current['pages'][keys[0]][outcomes.KEY][-1]['diagnostics']={'response_schema_policy_version':version}
    with pytest.raises((StateError,ValueError)):validate(current,'anchor')


def test_unknown_sibling_still_blocks_new_external_analysis_of_the_same_original(monkeypatch):
    runner,keys,now,calls=setup(monkeypatch,error('schema'));old_rejection(runner,keys[0],now[0])
    current=runner.store.load();current['pages'][keys[1]]['status']='analysis_started';current['generation']+=1
    runner.store.save(current);before=deepcopy(runner.store.load())
    with pytest.raises(StateError):runner.analyze(keys[0])
    assert runner.store.load()==before and not calls and not runner.db.writes


def test_success_after_returned_schema_rejection_reuses_saved_result_and_posts_once(monkeypatch):
    from app.page_receipt_model import PageUnit,build_receipt_units
    from app.page_receipt_readonly import standalone_page_readings
    from app.general_receipt_completion import drafts_for_page
    from app.receipt_item_review import prepare
    from test_standalone_receipt_page import readings
    from test_pdf_intake_runner import CATEGORIES
    report=error('schema');runner,keys,now,calls=setup(monkeypatch,report,source_id='newReturnedReceipt01')
    old=old_rejection(runner,keys[0],now[0])
    page=PageUnit.model_validate(old['page']);pair=standalone_page_readings(readings(),CATEGORIES)
    result=build_receipt_units(page,*pair,CATEGORIES)
    manifest={k:result[k]for k in ('page_key','segmentation_digest')}
    manifest.update(source=page.source.model_dump(),page_number=page.page_number,stable_page_identity=page.stable_page_identity,
        units=[{k:u[k]for k in ('receipt_unit_id','receipt_index','parent_page_identity','bbox','accounting_status')}for u in result['units']])
    draft=drafts_for_page(page,manifest,*pair,categories=CATEGORIES)[0]
    report.clear();report.update(status='would_import',manifest=manifest,payload_sha256='b'*64,
        completion_drafts=[draft],item_records=[prepare(draft,CATEGORIES)])
    runner.analyze(keys[0]);saved=deepcopy(runner.store.load()['pages'][keys[0]])
    assert saved[outcomes.KEY]==old[outcomes.KEY] and saved['analysis'] and len(calls)==1
    runner.analyze(keys[0]);assert runner.store.load()['pages'][keys[0]]==saved and len(calls)==1
    uid=next(iter(saved['units']))
    assert runner.post_normal(keys[0],uid,apply=True)['status']=='imported'
    accounting=deepcopy(runner.db.data)
    assert runner.post_normal(keys[0],uid,apply=True)['replay']
    assert runner.db.data==accounting and len(runner.db.writes)==3 and len(calls)==1
