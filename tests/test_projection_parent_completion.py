"""Existing projection refresh and parent completion; synthetic memory IO only."""
from copy import deepcopy
from types import SimpleNamespace
import json
from hashlib import sha256

import pytest

from app import projection_runtime as runtime
from app.drive_run_state import StateBinding,StateError
from app.production_ledger import ProductionLedger,initial_ledger
from test_production_ledger import Drive
from test_projection_refresh import initialized,row


def setup(monkeypatch,*,pending=True):
    env=dict(SPREADSHEET_ID='synthetic-ledger',KAKEIBO_STATE_FOLDER_ID='synthetic-folder',
             KAKEIBO_RUN_LEDGER_FILE_ID='synthetic-parent')
    binding=StateBinding('production_run',env['SPREADSHEET_ID'],env['KAKEIBO_STATE_FOLDER_ID'],env['KAKEIBO_RUN_LEDGER_FILE_ID'])
    transport=Drive(initial_ledger(binding));parent=ProductionLedger(transport,binding)
    if pending:
        parent.begin('expenses_refresh','a'*32);parent.fail('expenses_refresh')
    env['GOOGLE_RECEIPT_OWNER_TOKEN_JSON']=json.dumps(dict(projection_parent_sha256=sha256(transport.read()).hexdigest()))
    transport.writes=0
    store,reader,_=initialized([row('synthetic-expense')])
    reader.metrics=SimpleNamespace(requests=0,returned_cells=0)
    store.metrics=dict(reads=0,writes=0)
    calls=[];ro=object();rw=object()
    monkeypatch.setattr('app.google_clients.read_only_sheets_service',lambda:ro)
    monkeypatch.setattr('app.google_clients.read_only_drive_service',lambda:ro)
    monkeypatch.setattr('app.google_clients.drive_service',lambda:rw)
    def bound(service,actual):
        assert actual==binding and service in (ro,rw)
        calls.append('parent_write_binding' if service is rw else 'parent_read_binding')
        return transport
    monkeypatch.setattr('app.drive_run_state.DriveStateTransport',bound)
    monkeypatch.setattr(runtime,'store_from_environment',lambda sid,e:store)
    def db(sid,*,service):
        assert sid==env['SPREADSHEET_ID'] and service is ro
        return SimpleNamespace(categories=lambda:[('食費','食料品')])
    monkeypatch.setattr('app.sheets.SheetsDB',db)
    monkeypatch.setattr(runtime,'SheetsLedgerReader',lambda db:reader)
    def daily(*args):calls.append('display_verified');return dict(daily_changed_blocks=0,daily_write_requests=0)
    monkeypatch.setattr('app.daily_runtime.refresh_daily',daily)
    return env,binding,transport,store,calls


def test_verified_display_completes_only_its_failed_parent_once(monkeypatch):
    env,binding,drive,store,calls=setup(monkeypatch)
    before=json.loads(drive.read())
    result=runtime.run_projection(env,apply=True)
    after=json.loads(drive.read());item=after['sources'].pop('expenses_refresh')
    old=deepcopy(before);old['sources'].pop('expenses_refresh');old['generation']+=1
    assert after==old and item['phase']=='ready' and item['error']==item['attempt']==''
    assert drive.writes==result['projection_parent_completed']==1
    assert calls.index('display_verified')<calls.index('parent_write_binding')
    assert ProductionLedger(drive,binding).value['sources']['expenses_refresh']['counts']['daily_write_requests']==0
    with pytest.raises(StateError,match='source_reconciliation_required'):
        runtime.run_projection(env,apply=True)  # Consumed hash never accepts a repeat.
    env['GOOGLE_RECEIPT_OWNER_TOKEN_JSON']='{}'
    assert 'projection_parent_completed' not in runtime.run_projection(env,apply=True)
    assert drive.writes==1


@pytest.mark.parametrize('fault',['display_failure','result_failure','concurrent_parent','write_unknown','write_after_persist_unknown'])
def test_failure_or_unknown_never_resends_or_releases_other_state(monkeypatch,fault):
    env,binding,drive,store,calls=setup(monkeypatch);before=drive.read()
    def daily(*args):
        if fault=='display_failure':raise RuntimeError('synthetic-readback-failed')
        if fault=='result_failure':return dict(failure=1)
        if fault=='concurrent_parent':
            value=json.loads(drive.read());value['generation']+=1
            drive.payload=json.dumps(value).encode()
        return dict(daily_write_requests=0)
    monkeypatch.setattr('app.daily_runtime.refresh_daily',daily)
    if fault=='write_unknown':drive.fail_at=1
    if fault=='write_after_persist_unknown':
        def uncertain(value):
            drive.writes+=1;drive.payload=value
            raise StateError('synthetic_response_unknown_after_save')
        drive.write=uncertain
    with pytest.raises((StateError,RuntimeError)):runtime.run_projection(env,apply=True)
    assert drive.writes==(1 if fault in {'write_unknown','write_after_persist_unknown'} else 0)
    if fault not in {'concurrent_parent','write_after_persist_unknown'}:assert drive.read()==before
    current=json.loads(drive.read())
    assert current['sources']['expenses_refresh']['phase']==('ready' if fault=='write_after_persist_unknown' else 'pending')
    assert all(current['sources'][k]==v for k,v in json.loads(before)['sources'].items()if k!='expenses_refresh')


@pytest.mark.parametrize('fault',['bootstrap','other_pending','still_running','missing_hash','wrong_hash'])
def test_unreconciled_states_stop_before_projection_or_parent_write(monkeypatch,fault):
    env,binding,drive,store,calls=setup(monkeypatch)
    value=json.loads(drive.read())
    if fault=='other_pending':value['sources']['receipts'].update(phase='pending',attempt='b'*32,error='source_execution_failed')
    if fault=='still_running':value['sources']['expenses_refresh']['error']=''
    drive.payload=json.dumps(value).encode();before=drive.read();writes=deepcopy(store.writes)
    expected=sha256(before).hexdigest()
    env['GOOGLE_RECEIPT_OWNER_TOKEN_JSON']=json.dumps(dict(projection_parent_sha256=expected))
    if fault=='missing_hash':env['GOOGLE_RECEIPT_OWNER_TOKEN_JSON']='{}'
    if fault=='wrong_hash':env['GOOGLE_RECEIPT_OWNER_TOKEN_JSON']=json.dumps(dict(projection_parent_sha256='0'*64))
    with pytest.raises(StateError,match='source_reconciliation_required'):
        runtime.run_projection(env,apply=True,bootstrap=fault=='bootstrap')
    assert drive.read()==before and drive.writes==0 and store.writes==writes and 'display_verified' not in calls


@pytest.mark.parametrize('owner_payload',['valid',None,''])
def test_preview_and_ready_parent_do_not_change_parent(monkeypatch,owner_payload):
    env,binding,drive,store,calls=setup(monkeypatch,pending=False);before=drive.read()
    if owner_payload is None:env.pop('GOOGLE_RECEIPT_OWNER_TOKEN_JSON')
    elif owner_payload=='':env['GOOGLE_RECEIPT_OWNER_TOKEN_JSON']=''
    runtime.run_projection(env,apply=False)
    assert not calls
    result=runtime.run_projection(env,apply=True)
    assert 'projection_parent_completed' not in result and drive.read()==before and drive.writes==0
