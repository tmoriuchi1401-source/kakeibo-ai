"""Post private manual-entry requests through the established ledger writer.

Request UUIDs and inputs stay in the management spreadsheet. The existing Cloud
workflow polls only new queued requests under the shared production lock.
"""
from __future__ import annotations

from datetime import date
import hashlib
import json
import re

from .drive_run_state import StateError
from .sheets import SheetsDB

SHEET = "_手入力受付"
HEADER = ["request_id", "state", "payload_json", "submitted_at", "expense_id", "message"]
UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\Z", re.I)
FALLBACK = ("その他", "未分類")
MAX_QUEUE_BATCH = 10


def expense_id(request_id: str) -> str:
    return "MAN-" + hashlib.sha256(request_id.lower().encode("ascii")).hexdigest()[:24]


def _requests(db):
    rows = db.get_raw(f"'{SHEET}'!A1:F")
    if not rows or rows[0][:6] != HEADER:
        raise StateError("manual_sheet_header_invalid")
    requests = {}
    for number, raw in enumerate(rows[1:], 2):
        row = (list(raw) + [""] * 6)[:6]
        if not row[0]:
            continue
        if row[0] in requests:
            raise StateError("manual_duplicate_request_id")
        requests[str(row[0])] = (number, row)
    return requests


def _update(db, number, row):
    db.set_raw_range(f"'{SHEET}'!A{number}", [row])


def _payload(raw, categories):
    try:
        value = json.loads(raw)
        day = str(value["date"])
        if date.fromisoformat(day).isoformat() != day:
            raise ValueError()
        amount = value["amount"]
        if type(amount) is not int or not 1 <= amount <= 99999999:
            raise ValueError()
        merchant, note = value["merchant"], value["note"]
        major, minor = value["major"], value["minor"]
        if not all(isinstance(x, str) for x in (merchant, note, major, minor)):
            raise ValueError()
        if len(merchant) > 100 or len(note) > 300 or value["payment"] != "現金":
            raise ValueError()
        if (major, minor) != ("", "") and (major, minor) not in categories:
            raise ValueError()
        if (major, minor) == ("", ""):
            major, minor = FALLBACK
        return day, amount, merchant, note, major, minor
    except (KeyError, TypeError, ValueError, json.JSONDecodeError):
        raise StateError("manual_payload_invalid") from None


def execute(db, request_id, *, refresh_projection=lambda: {}, pending_state="dispatching", expected_row=None):
    if pending_state not in {"dispatching", "queued"}:
        raise StateError("manual_pending_state_invalid")
    if not UUID.fullmatch(request_id):
        raise StateError("manual_request_id_invalid")
    requests = _requests(db)
    if request_id not in requests:
        raise StateError("manual_request_missing")
    number, row = requests[request_id]
    if expected_row is not None and row != expected_row:
        raise StateError("manual_request_changed")
    if row[1] != pending_state:
        return {"manual_ignored": 1}
    try:
        payload = json.loads(row[2])
        if isinstance(payload, dict) and "target" in payload:
            target = str(payload["target"])
            if not UUID.fullmatch(target) or target == request_id or target not in requests:
                raise StateError("manual_cancel_target_invalid")
            target_num, original = requests[target]
            if "target" in json.loads(original[2]):
                raise StateError("manual_cancel_chain_invalid")
            if pending_state == "queued" and original[1] not in {"queued", "complete", "cancelled"}:
                raise StateError("manual_cancel_reconciliation_required")
            row[1] = "running"
            _update(db, number, row)
            ledger_id = expense_id(target)
            records = db.expense_records()
            entry = records.get(ledger_id)
            if entry:
                ledger_row, values = entry
                if values[8] != "manual" or values[10] != "manual:" + target:
                    raise StateError("manual_cancel_identity_conflict")
                if values[12] in ("", "active"):
                    db.set_raw_range(f"'支出明細'!M{ledger_row}", [["void"]])
            elif original[1] in {"running", "complete"}:
                raise StateError("manual_cancel_missing_expense")
            original[1] = "cancelled"
            _update(db, target_num, original)
            row[1], row[4] = "complete", ledger_id
            _update(db, number, row)
            if entry:
                refresh_projection()
            return {"manual_cancelled": 1}
        categories = set(db.categories())
        if FALLBACK not in categories:
            raise StateError("manual_fallback_category_missing")
        day, amount, merchant, note, major, minor = _payload(row[2], categories)
        row[1] = "running"
        _update(db, number, row)
        ledger_id = expense_id(request_id)
        records = db.expense_records()
        entry = records.get(ledger_id)
        if entry:
            _, values = entry
            if values[8] != "manual" or values[10] != "manual:" + request_id:
                raise StateError("manual_expense_identity_conflict")
        else:
            db.ensure_expense_status_column()
            db.append_raw("支出明細", [[ledger_id, day, merchant, "手入力", amount,
                major, minor, "現金", "manual", "", "manual:" + request_id, note, "active"]])
            if ledger_id not in db.expense_index():
                raise StateError("manual_expense_readback_failed")
        row[1], row[4] = "complete", ledger_id
        _update(db, number, row)
        refresh_projection()
        return {"manual_posted": 1}
    except Exception:
        # A claimed request may have changed the ledger. Never auto-replay it.
        if row[1] in {"running", pending_state}:
            row[1], row[5] = "error", "処理状態を確認してください"
            try:
                _update(db, number, row)
            except Exception:
                pass
        raise


def execute_queue(db, *, apply=False, refresh_projection=lambda: {}):
    """Only new queued requests are eligible; historical attempts are never adopted."""
    requests = _requests(db)
    for _, row in requests.values():
        if row[1] not in {"dispatching", "dispatch_failed", "running", "error", "unknown"}:
            continue
        try: payload = json.loads(row[2])
        except (ValueError, TypeError): continue
        target = payload.get("target") if isinstance(payload, dict) else None
        if isinstance(target, str) and target in requests and requests[target][1][1] == "queued":
            # Never turn an uncertain cancellation into a new expense next run.
            raise StateError("manual_cancel_reconciliation_required")
    def order(item):
        # A cancellation accepted during the six-hour wait must reach the
        # existing cancel validator before its still-unposted original.
        try: payload = json.loads(item[1][2])
        except (ValueError, TypeError): payload = None
        return (not (isinstance(payload, dict) and "target" in payload), item[0])
    selected = sorted(((number, row[:]) for number, row in requests.values() if row[1] == "queued"), key=order)
    if any(not UUID.fullmatch(str(row[0])) for _, row in selected):
        raise StateError("manual_request_id_invalid")
    if not apply:
        return {"manual_queued": len(selected), "manual_selected": min(len(selected), MAX_QUEUE_BATCH), "write_requests": 0}
    counts = {"manual_posted": 0, "manual_cancelled": 0, "manual_ignored": 0}
    for _, row in selected[:MAX_QUEUE_BATCH]:
        # A preceding cancellation can legitimately cancel another selected row.
        # Preserve that result, while rejecting changes to a still queued snapshot.
        current = _requests(db).get(row[0])
        if current is None:
            raise StateError("manual_request_missing")
        if current[1][1] == "cancelled":
            if any(current[1][i] != row[i] for i in (0, 2, 3)):
                raise StateError("manual_request_changed")
            counts["manual_ignored"] += 1
            continue
        result = execute(db, row[0], pending_state="queued", expected_row=row,
                         refresh_projection=refresh_projection)
        for key in counts:
            counts[key] += result.get(key, 0)
    return counts


def queue_boundary(env, head):
    from .production_flow import verify_execution_boundary
    verify_execution_boundary(env, head)
    if (env.get("RUNNER_ENVIRONMENT") != "github-hosted" or env.get("RUNNER_OS") != "Linux"
            or env.get("GITHUB_RUN_ATTEMPT") != "1"
            or env.get("GITHUB_WORKFLOW_SHA") != head
            or env.get("GITHUB_WORKFLOW_REF") != "tmoriuchi1401-source/kakeibo-ai/.github/workflows/manual-entry.yml@refs/heads/main"
            or env.get("GITHUB_EVENT_NAME") not in {"schedule", "workflow_dispatch"}
            or env.get("KAKEIBO_MANUAL_QUEUE_MODE") not in {"preview", "apply"}
            or env.get("KAKEIBO_LEGACY_DISABLED") != "true"
            or env.get("MANUAL_REQUEST_ID")
            or env.get("MANUAL_QUEUE_MODE") not in {"preview", "apply"}
            or (env.get("MANUAL_QUEUE_MODE") == "apply" and env.get("KAKEIBO_MANUAL_QUEUE_MODE") != "apply")
            or env.get("RUNNER_DEBUG", "0") != "0"
            or env.get("ACTIONS_STEP_DEBUG") or env.get("ACTIONS_RUNNER_DEBUG")):
        raise StateError("manual_queue_boundary_required")
    if env["GITHUB_EVENT_NAME"] == "workflow_dispatch" and (
            env.get("GITHUB_ACTOR") != "tmoriuchi1401-source"
            or env.get("GITHUB_TRIGGERING_ACTOR") != "tmoriuchi1401-source"):
        raise StateError("manual_queue_owner_required")


def main():
    import os
    import subprocess
    from .sheets import SheetsReadPacer
    from .projection_runtime import run_projection
    env = dict(os.environ)
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    try:
        queue_boundary(env, head)
        pacer = SheetsReadPacer()
        preview = env["MANUAL_QUEUE_MODE"] == "preview"
        from .google_clients import read_only_sheets_service
        db = SheetsDB(env["SPREADSHEET_ID"], service=read_only_sheets_service() if preview else None,
                      read_pacer=pacer, read_retry_base=20)
        result = execute_queue(db, apply=not preview,
            refresh_projection=lambda: run_projection(env, apply=True, read_pacer=pacer))
        print(json.dumps(result, sort_keys=True))
    except Exception:
        # Google API exceptions can contain private request content.
        print(json.dumps({"success": False, "error": "manual_entry_failed"}))
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
