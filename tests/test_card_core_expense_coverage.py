"""Actual CORE expense writer -> unchanged checkpoint -> GET-only history gate."""
from copy import deepcopy
import base64
import hashlib
import json
import sqlite3

import pytest

from app import aupay_card_core_expense_coverage as coverage,aupay_card_scheduled_no_write as fixed
from app.aupay_card_expense_stage import execute_selected
from app.aupay_card_incremental_recovery import _rows,_hash
from app.drive_run_state import validate
from test_card_selected_expenses import case,C1


def fixture(monkeypatch,tmp_path,second=False):
    db,state,durable,registry,args=case(tmp_path)
    from app.aupay_card_batch import SqliteBatchManifestStore,SqliteBatchCapabilityStore,SqliteBatchJournal
    from app.aupay_card_production import SqliteLeaseManager
    from app.drive_run_state import DurableState,envelope,snapshot
    from test_card_selected_expenses import Transport
    for cls,name in [(SqliteBatchManifestStore,'manifests.sqlite3'),(SqliteBatchCapabilityStore,'capabilities.sqlite3'),
        (SqliteBatchJournal,'journal.sqlite3'),(SqliteLeaseManager,'leases.sqlite3')]:
        cls(args['state_dir']/name,repo_root=tmp_path/'repo')
    durable=DurableState(Transport(envelope(durable.binding,snapshot(args['state_dir'],durable.binding))),durable.binding)
    from app.aupay_card_recurring import SqliteRecurringRunState
    full_dir=tmp_path/'complete-native';durable.restore(full_dir)
    args.update(durable=durable,state_dir=full_dir,state=SqliteRecurringRunState(full_dir/'recurring.sqlite3',repo_root=tmp_path/'repo'))
    old=validate(durable.transport.read(),durable.binding);rows=_rows(old,'recurring.sqlite3','recurring_runs')
    for key,value in dict(BASE_GENERATION=old['generation'],BASE_ROWS=len(rows),
        BASE_RECORDED_AT=max(r['recorded_at'] for r in rows),BASE_LOGICAL_ROOT=coverage.logical_root(old,rows)).items():
        monkeypatch.setattr(coverage,key,value)
    execute_selected(**args)
    if second:
        from app.auto_expense import AutoExpensePipeline
        from test_card_selected_expenses import OTHER
        plan=AutoExpensePipeline(db).plan_card_expenses([OTHER],categories_by_id={OTHER:['食費','食料品']})
        execute_selected(**(args|dict(plan=plan,registry=args['state'].alias_registry())))
    native=validate(durable.transport.read(),durable.binding)
    return db,native,old


def test_existing_real_expense_write_is_retained_and_gate_performs_no_second_write(monkeypatch,tmp_path):
    db,native,old=fixture(monkeypatch,tmp_path);before=deepcopy((native,db.rows,db.expenses,db.writes))
    assert _hash(native)!=_hash(old) and native['generation']==old['generation']+2
    assert coverage.verify(native,C1,db=db,rule_enabled=False)
    assert (native,db.rows,db.expenses,db.writes)==before and len(db.writes)==2
    # The old exact-byte gate still denies without the independent reader.
    parent=dict(sources=dict(aupay_card=dict(phase='ready',attempt='',error='')))
    for key,value in dict(GUARD_CHECKPOINT=C1,GUARD_NATIVE=_hash(old),
        GUARD_PARENT_CARD=_hash(parent['sources']['aupay_card']),
        GUARD_ANCHOR=_hash(json.loads(_rows(old,'recurring.sqlite3','recurring_runs')[0]['summary_json']))).items():
        monkeypatch.setattr(fixed,key,value)
    with pytest.raises(RuntimeError,match='no_write_state_changed'):fixed.verify_guard_state(native,parent,C1,github=None)
    fixed.verify_guard_state(native,parent,C1,github=None,core_expense_db=db)
    assert (native,db.rows,db.expenses,db.writes)==before


@pytest.mark.parametrize('change',['status','window','plan','amount','before_hash','aliases','history','schema'])
def test_modified_core_record_or_old_sqlite_image_cannot_be_accepted(monkeypatch,tmp_path,change):
    db,native,old=fixture(monkeypatch,tmp_path);value=deepcopy(native)
    raw=base64.b64decode(value['files']['recurring.sqlite3']['data'])
    con=sqlite3.connect(':memory:');con.deserialize(raw)
    triggers=con.execute("SELECT name,sql FROM sqlite_master WHERE type='trigger' AND tbl_name='recurring_runs'").fetchall()
    for name,_ in triggers:con.execute('DROP TRIGGER "'+name.replace('"','""')+'"')
    identifier,body=con.execute("SELECT run_id,summary_json FROM recurring_runs WHERE run_id LIKE 'CARD-EXPENSE:%'").fetchone()
    s=json.loads(body)
    if change=='status':s['status']='failed'
    if change=='window':s['source_window_end']='2099-01-01T00:00:00+09:00'
    if change=='plan':s['expense_contract_sha256']='0'*64
    if change=='amount':s['expense_yen']+=1
    if change=='before_hash':s['financial_after_sha256']=s['financial_before_sha256']
    if change=='aliases':s['card_aliases'][0]['aliases']['aupaycard-mail:'+'f'*24+':001']='0'*64
    if change=='history':con.execute("UPDATE recurring_runs SET status='changed' WHERE run_id='initial'")
    if change=='schema':con.execute('CREATE TABLE extra(value TEXT)')
    con.execute('UPDATE recurring_runs SET summary_json=? WHERE run_id=?',(json.dumps(s),identifier))
    for _,sql in triggers:con.execute(sql)
    con.commit()
    data=con.serialize();con.close();value['files']['recurring.sqlite3'].update(data=base64.b64encode(data).decode(),sha256=hashlib.sha256(data).hexdigest())
    before=deepcopy((db.rows,db.expenses,db.writes))
    with pytest.raises(RuntimeError):coverage.verify(value,C1,db=db,rule_enabled=False)
    assert (db.rows,db.expenses,db.writes)==before


@pytest.mark.parametrize('bad',[None,'head_sha','run_attempt','event','path','created_at','job','step'])
def test_only_new_fixed_failure_has_the_audited_identity_and_steps(bad):
    from test_card_review_parent_no_effect import GuardGitHub
    class Github(GuardGitHub):
        def get(self,path):
            if path==f'actions/runs/{fixed.CORE_EXPENSE_GUARD_RUN}':
                row=dict(fixed.CORE_EXPENSE_GUARD_EXECUTION)
                if bad in row:row[bad]='changed'
                return row
            if path==f'actions/runs/{fixed.CORE_EXPENSE_GUARD_RUN}/jobs?per_page=100':
                value=super().get(f'actions/runs/{fixed.GUARD_RUN}/jobs?per_page=100');job=value['jobs'][0]
                job.update(id=fixed.CORE_EXPENSE_GUARD_JOB,run_id=fixed.CORE_EXPENSE_GUARD_RUN)
                if bad=='job':job['id']+=1
                if bad=='step':job['steps'][2]['conclusion']='success'
                return value
            return super().get(path)
    if bad:
        with pytest.raises(RuntimeError):fixed.verify_core_expense_guard_run(Github())
    else:fixed.verify_core_expense_guard_run(Github())


def test_new_failure_is_never_a_resend_authority():
    from app import aupay_card_incremental_guard as guard
    from test_aupay_card_incremental_apply import env
    from test_card_review_parent_no_effect import GuardGitHub
    with pytest.raises(RuntimeError,match='previous_dispatch_no_retry'):
        guard.controls(env()|dict(GITHUB_RUN_ID=str(fixed.CORE_EXPENSE_GUARD_RUN)),'a'*40,GuardGitHub())


def test_subsequent_legitimate_core_expenses_do_not_require_repinning_the_whole_native(monkeypatch,tmp_path):
    db,native,old=fixture(monkeypatch,tmp_path,second=True)
    assert native['generation']==old['generation']+4
    before=deepcopy((native,db.rows,db.expenses,db.writes))
    assert coverage.verify(native,C1,db=db,rule_enabled=False)
    assert (native,db.rows,db.expenses,db.writes)==before and len(db.writes)==4


@pytest.mark.parametrize('change',['old_history','generation','checkpoint','missing_expense','wrong_expense','wrong_owner','duplicate_expense','new_receipt','concurrent_edit'])
def test_unproven_or_concurrent_changes_never_become_coverage(monkeypatch,tmp_path,change):
    db,native,old=fixture(monkeypatch,tmp_path)
    if change=='old_history':monkeypatch.setattr(coverage,'BASE_LOGICAL_ROOT','0'*64)
    if change=='generation':native['generation']+=1
    if change=='checkpoint':monkeypatch.setattr(coverage,'BASE_RECORDED_AT','2099-01-01T00:00:00+09:00')
    if change=='missing_expense':db.expenses.clear()
    if change=='wrong_expense':db.expenses[0][4]+=1
    if change=='wrong_owner':db.rows[0][9]='wrong'
    if change=='duplicate_expense':db.expenses.append(deepcopy(db.expenses[0]))
    if change=='new_receipt':db.rows.append(['receipt','','receipt','receipt','2026-11-01','合成店',4386,'','canonical_receipt','','',''])
    if change=='concurrent_edit':
        get=db.get;calls=[0]
        def changing(rng):
            result=get(rng)
            if rng=='取込データ!A2:L':calls[0]+=1
            if calls[0]>=3 and rng=='取込データ!A2:L':result[-1][-1]='concurrent note'
            return result
        db.get=changing
    before=deepcopy((native,db.rows,db.expenses,db.writes))
    with pytest.raises(RuntimeError):coverage.verify(native,C1,db=db,rule_enabled=False)
    assert (native,db.rows,db.expenses,db.writes)==before
