"""Existing Actions projection-only scope; never invokes intake/OCR/accounting."""
from .monthly_projection import ProjectionError
from .monthly_projection_sheets import SheetsLedgerReader
from .projection_refresh import ProjectionRefresh
from .projection_store import ProjectionJournal, store_from_environment
from time import monotonic
from hashlib import sha256
import json


def pending_projection_parent(env, *, bootstrap):
    """Existing explicit projection apply may finish its own failed display stage."""
    if not env.get('KAKEIBO_RUN_LEDGER_FILE_ID'):return None
    from .drive_run_state import StateBinding,DriveStateTransport,StateError
    from .production_ledger import ProductionLedger
    from .google_clients import read_only_drive_service
    binding=StateBinding('production_run',env.get('SPREADSHEET_ID',''),
        env.get('KAKEIBO_STATE_FOLDER_ID',''),env['KAKEIBO_RUN_LEDGER_FILE_ID'])
    parent=ProductionLedger(DriveStateTransport(read_only_drive_service(),binding),binding)
    item=parent.value['sources']['expenses_refresh']
    owner=json.loads(env.get('GOOGLE_RECEIPT_OWNER_TOKEN_JSON') or 'null')
    expected=owner.get('projection_parent_sha256') if type(owner) is dict else None
    if expected and sha256(parent.payload).hexdigest()!=expected:
        raise StateError('source_reconciliation_required')
    if item['phase']=='ready':return None
    if (not expected or bootstrap or item['error']!='source_execution_failed' or any(
            x['phase']!='ready' or x['attempt'] or x['error']
            for source,x in parent.value['sources'].items() if source!='expenses_refresh')):
        raise StateError('source_reconciliation_required')
    return parent


def run_projection(env, *, apply=False, bootstrap=False, read_pacer=None):
    from .google_clients import read_only_sheets_service
    from .sheets import SheetsDB
    if bootstrap and not apply:
        raise ProjectionError("projection_bootstrap_requires_apply")
    sid=env.get("SPREADSHEET_ID","")
    store=store_from_environment(sid,env)
    if store is None:
        raise ProjectionError("projection_binding_missing")
    # This scope always has read-only ledger credentials, including bootstrap.
    db=SheetsDB(sid,service=read_only_sheets_service())
    if read_pacer is not None:
        db._read_pacer=read_pacer
        db._read_retry_base=20
    reader=SheetsLedgerReader(db)
    refresh=ProjectionRefresh(store,reader)
    if not apply:
        journal=ProjectionJournal(store).read()
        return {"projection_pending_ranges":len(journal["ranges"]),
                "projection_pending_months":len(journal["months"]),
                "projection_pending_append":int(journal["append"])}
    parent=pending_projection_parent(env,bootstrap=bootstrap);started=monotonic()
    result=(refresh.bootstrap(db.categories()) if bootstrap else refresh.refresh(db.categories()))
    from .daily_runtime import refresh_daily
    result.update(refresh_daily(db,store,env))
    result={**result,"projection_sheet_requests":reader.metrics.requests,
            "projection_sheet_cells":reader.metrics.returned_cells,
            "projection_drive_reads":store.metrics["reads"],"projection_drive_writes":store.metrics["writes"]}
    if parent is not None:
        from .production_run import require_success
        from .google_clients import drive_service
        from .drive_run_state import DriveStateTransport
        require_success(result)
        # Complete only after both existing refresh/readbacks succeed. The
        # normal _save prewrite/readback checks reject concurrent parent changes.
        parent.transport=DriveStateTransport(drive_service(),parent.binding)
        parent.complete('expenses_refresh',result,monotonic()-started)
        result['projection_parent_completed']=1
    return result
