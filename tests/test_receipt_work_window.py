"""Normal all-inbox admission; invented sources, no network or financial client."""
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.drive_run_state import StateError
from app.drive_receipts import receipt_batch, receipt_files
from app.receipt_work_window import WorkWindow, START_ENV, PROGRESS, rotate, advance, progress


def test_all_originals_are_candidates_after_individual_exclusions():
    files=[dict(id=str(i),mimeType='application/pdf') for i in range(350)]
    files.insert(0,dict(id='not-a-receipt',mimeType='text/plain'))
    before=deepcopy(files)
    assert len(receipt_batch(files,'all',excluded={'0','12'}))==348
    assert files==before
    assert [v['id'] for v in receipt_batch(files,'2',excluded={'0'})]==['1','2']


def test_paginated_inventory_finishes_without_truncating_or_writing():
    api=Mock()
    api.files().list().execute.side_effect=[
        dict(files=[dict(id='one')],nextPageToken='next'),dict(files=[dict(id='two')])]
    assert receipt_files(api,'synthetic-inbox')==[dict(id='one'),dict(id='two')]
    assert api.files().list.call_args.kwargs['pageToken']=='next'
    api.files().update.assert_not_called()


def test_inconsistent_inventory_is_not_partial_permission():
    api=Mock()
    api.files().list().execute.side_effect=[
        dict(files=[dict(id='one')],nextPageToken='next'),dict(files=[dict(id='one')])]
    with pytest.raises(RuntimeError,match='collection_incomplete'):
        receipt_files(api,'synthetic-inbox')


def test_time_and_api_admission_leave_started_operations_to_existing_readback():
    now=[0];metrics={'attempts':0}
    window=WorkWindow({START_ENV:'0'},db=SimpleNamespace(sheet_read_metrics=lambda:metrics),clock=lambda:now[0])
    assert window.can_start('prepare') and window.can_start('analysis')
    now[0]=121
    assert not window.can_start('prepare') and window.can_start('analysis')
    now[0]=241
    assert not window.can_start('analysis') and window.can_start('write')
    metrics['attempts']=220
    assert not window.can_start('write')
    metrics['attempts']=0;now[0]=301
    assert window.can_start('write') and window.can_start('projection')
    now[0]=660
    assert window.can_start('write')
    now[0]=660.001
    assert not window.can_start('write') and not window.can_start('work')
    assert window.can_start('projection')
    now[0]=720.001
    assert not window.can_start('projection')
    assert not hasattr(window,'write') and not hasattr(window,'cancel')


@pytest.mark.parametrize('start',['nan','inf','bad','20','-2000'])
def test_untrusted_timer_cannot_extend_the_window(start):
    with pytest.raises(StateError,match='work_window_invalid'):
        WorkWindow({START_ENV:start},clock=lambda:10)


def test_cursor_moves_past_a_hold_and_past_a_removed_original():
    sources=[dict(id=x) for x in ('blocked','healthy-a','healthy-b')]
    assert [s['id'] for s in rotate(sources,'blocked')]==['healthy-a','healthy-b','blocked']
    assert [s['id'] for s in rotate(sources,'healthy-aa')]==['healthy-b','blocked','healthy-a']
    assert sources[0]['id']=='blocked'


def test_cursor_is_scheduling_only_and_preserves_existing_root():
    root=dict(records={'posted':{'intent':'unchanged'}},history=['keep'])
    saved=[]
    store=SimpleNamespace(value=deepcopy(root),payload=b'old',transport=SimpleNamespace(read=lambda:b'old'))
    def save(value,**kwargs):
        assert kwargs==dict(preserve_hosted=True)
        saved.append(value);store.value=value
    store.save=save;guard=Mock()
    advance(store,'scan','healthy-b',guard)
    assert saved[0]==dict(root,**{PROGRESS:dict(schema=1,scan='healthy-b',pdf='',pages={})})
    guard.assert_called_once()
    store.transport.read=lambda:b'changed'
    with pytest.raises(StateError,match='progress_changed'):
        advance(store,'pdf','another',guard)
    assert len(saved)==1


def test_invalid_cursor_does_not_reset_history_or_authority():
    with pytest.raises(StateError,match='progress_invalid'):
        progress({PROGRESS:dict(schema=1,scan='',pdf='',pages={},financial=True)})


def test_another_original_does_not_reset_a_failed_pages_fair_successor():
    from app.pdf_intake_production import _fair_work
    def record(sid):return dict(page=dict(source=dict(source_file_id=sid)),status='observed',analysis={},units={})
    state=dict(pages={('a'*64):record('one'),('b'*64):record('one'),
                      ('c'*64):record('two'),('d'*64):record('two')})
    root={PROGRESS:dict(schema=1,scan='',pdf='one',pages={'one':'a'*64,'two':'c'*64})}
    plans=[dict(source_id=sid)for sid in ('one','two')]
    work=_fair_work(plans,state,root)
    assert [(s['source_id'],keys[0])for s,keys in work][:2]==[('two','d'*64),('one','b'*64)]
    root[PROGRESS]['pdf']='two'
    assert _fair_work(plans,state,root)[0][1]==['b'*64]


def test_scan_and_worker_share_bounded_completion_time_without_new_work_admission(monkeypatch,tmp_path):
    import json
    from app import production_flow as flow
    now=[10];calls=[]
    monkeypatch.setattr(flow,'monotonic',lambda:now[0])
    monkeypatch.setattr('app.receipt_work_window.monotonic',lambda:now[0])
    def child(command,**kwargs):
        calls.append((command,kwargs))
        if command[2]=='app.receipt_confirmation_production':
            now[0]+=80
            value=dict(found=4,medical_pending=0,blocked=1,medical_detected=0,written=0,
                       inbox_evaluated=200,intake_candidates=4,intake_excluded=196,receipt_budget_deferred=2)
        else:
            now[0]+=60
            value=dict(found=3,written=2,failure=0,receipt_budget_deferred=1)
        return SimpleNamespace(returncode=0,stdout=json.dumps(value),stderr='')
    monkeypatch.setattr(flow.subprocess,'run',child)
    result=flow.invoke('receipts',apply=True,env=dict(RECEIPT_CONFIRMATION_BINDING='synthetic',
                      RECEIPT_INTAKE_LIMIT='all',RUNNER_TEMP=str(tmp_path)))
    assert len(calls)==2 and [kwargs['timeout']for _,kwargs in calls]==[1800,1720]
    assert calls[0][1]['env'][START_ENV]==calls[1][1]['env'][START_ENV]=='10'
    assert result['inbox_evaluated']==200 and result['written']==2 and result['receipt_budget_deferred']==3


@pytest.mark.parametrize('elapsed,worker_calls',[(659,1),(661,0),(899.716,0)])
def test_finished_inbox_does_not_open_a_fresh_worker_without_completion_room(monkeypatch,tmp_path,elapsed,worker_calls):
    import json
    from app import production_flow as flow
    now=[10];calls=[]
    monkeypatch.setattr(flow,'monotonic',lambda:now[0])
    monkeypatch.setattr('app.receipt_work_window.monotonic',lambda:now[0])
    def child(command,**kwargs):
        calls.append(command[2])
        if command[2]=='app.receipt_confirmation_production':
            now[0]+=elapsed
            value=dict(found=3,medical_pending=0,blocked=0,medical_detected=0,written=0,
                inbox_evaluated=50,intake_candidates=3,intake_excluded=47,receipt_budget_deferred=10)
        else:
            # A late context cannot do useful new work; even opening its clients
            # must not be attempted. The existing in-flight inbox has completed.
            assert elapsed==659
            value=dict(found=0,written=0,failure=0)
        return SimpleNamespace(returncode=0,stdout=json.dumps(value),stderr='')
    monkeypatch.setattr(flow.subprocess,'run',child)
    result=flow.invoke('receipts',apply=True,env=dict(RECEIPT_CONFIRMATION_BINDING='synthetic',
        RECEIPT_INTAKE_LIMIT='all',RUNNER_TEMP=str(tmp_path)))
    assert calls.count('app.production_source')==worker_calls
    assert len(calls)==1+worker_calls
    assert result['found']==3 and result['written']==result['failure']==0
    assert result['receipt_budget_deferred']==10+int(not worker_calls)
