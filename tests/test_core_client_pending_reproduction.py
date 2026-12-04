"""Synthetic reproduction using actual parent/native/child-output boundaries.

This demonstrates a possible clients failure, not the Cloud exception's identity.
No production credentials, original data or network are used.
"""
import json,socket
from pathlib import Path
from types import SimpleNamespace
import pytest

from app import production_flow as flow
from app.drive_run_state import StateBinding,DurableState,snapshot,envelope,validate,StateError
from app.production_ledger import ProductionLedger,initial_ledger
from app.production_run import SourceFailure
from app.aupay_card_recurring import SqliteRecurringRunState
from app.source_diagnostics import SourceDiagnostics
from app.amazon_gmail_preview import GmailPreviewAuthError

class Memory:
    def __init__(self,raw):self.raw=raw;self.writes=0
    def read(self):return self.raw
    def write(self,raw):self.raw=raw;self.writes+=1

@pytest.mark.parametrize('apply',[False,True])
def test_clients_failure_keeps_expected_financial_fences_and_never_retries(monkeypatch,tmp_path,apply):
    deny=lambda *a,**k:pytest.fail('network forbidden')
    monkeypatch.setattr(socket,'create_connection',deny)
    monkeypatch.setattr(socket.socket,'connect',deny)
    native_binding=StateBinding('amazon_gmail','synthetic-sheet','private-state-folder','fixed-state-file')
    parent_binding=StateBinding('production_run','synthetic-sheet','private-state-folder','ledger-file')
    state=SqliteRecurringRunState(tmp_path/'initial'/'recurring.sqlite3',repo_root=tmp_path/'repo')
    state.record({'run_id':'synthetic-complete','status':'complete','source_window_start':'2026-09-14T06:00:00+09:00',
                  'source_window_end':'2026-09-15T06:00:00+09:00'},advance_checkpoint=True)
    initial=envelope(native_binding,snapshot(tmp_path/'initial',native_binding))
    native=Memory(initial);parent=Memory(initial_ledger(parent_binding));ledger=ProductionLedger(parent,parent_binding)
    from app import google_clients
    monkeypatch.setattr(google_clients,'drive_service',lambda:object())
    monkeypatch.setattr(google_clients,'read_only_drive_service',lambda:object())
    monkeypatch.setattr(flow,'DriveStateTransport',lambda service,binding:native)
    calls=[]
    def child(args,**kwargs):
        calls.append(True)
        assert ledger.value['sources']['amazon']['phase']==('pending' if apply else 'ready')
        assert validate(native.raw,native_binding)['phase']==('pending' if apply else 'ready')
        assert ('--dry-run' in args) is (not apply)
        assert Path(kwargs['env']['AMAZON_STATE_DIR'],'recurring.sqlite3').exists()
        diagnostic=SourceDiagnostics();diagnostic.mark('clients')
        error=GmailPreviewAuthError('gmail_token_status: refresh_failed')
        return SimpleNamespace(returncode=1,stdout=json.dumps({'failure':1,'diagnostic':diagnostic.report(error)}),
                               stderr='synthetic secret provider details must not propagate')
    monkeypatch.setattr(flow.subprocess,'run',child)
    env=dict(SPREADSHEET_ID='synthetic-sheet',KAKEIBO_STATE_FOLDER_ID='private-state-folder',AMAZON_STATE_FILE_ID='fixed-state-file')
    work=tmp_path/'launch';work.mkdir()
    with pytest.raises(SourceFailure) as failure:
        flow.assemble(env,work,apply=apply,bank_apply=False,ledger=ledger)['amazon']()
    assert str(failure.value)=='source_command_failed'
    diagnostic=failure.value.amazon_diagnostics
    assert diagnostic['stage']=='clients' and diagnostic['external_writes']=='not_started'
    assert diagnostic['exception_class'] in {'OtherError','GmailPreviewAuthError'}
    assert validate(native.raw,native_binding)['files']==validate(initial,native_binding)['files']
    assert native.writes==int(apply) and parent.writes==2*int(apply)
    assert all(v['phase']=='ready' for k,v in ledger.value['sources'].items() if k!='amazon')
    assert len(calls)==1
    if apply:
        work2=tmp_path/'second';work2.mkdir()
        with pytest.raises(StateError,match='reconciliation_required'):
            flow.assemble(env,work2,apply=True,bank_apply=False,ledger=ProductionLedger(parent,parent_binding))['amazon']()
        assert len(calls)==1 and native.writes==1 and parent.writes==2
