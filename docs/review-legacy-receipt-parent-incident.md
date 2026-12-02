# Retained receipt judgments and the legacy review parent

Scheduled run `46923586353` used main `2d5003e` and completed the Amazon and
au PAY balance stages, then failed in `review_apply`. Its child exited normally
with `errors=2`; the parent correctly rejected that result and retained pending.
The subsequent reconcile/auto-expense/review/expense refresh stages did not run.
This is an application failure, distinct from the unresolved correspondence
between the previously missing expected schedule and the provider's event time.
No schedule flag change or automatic retry is justified by that uncertainty.

Two retained receipt judgments belonged to receipts already completed through
the unified itemized path. The legacy pipeline checked the terminal import
status before its receipt aggregate prohibition. It therefore reported errors
instead of holding those inapplicable legacy requests. Earlier tests covered
the receipt prohibition on reviewable imports, but did not combine retained
judgments, completed import statuses, the real child result parser and the
parent completion boundary.

The aggregate prohibition now precedes terminal-status handling. It changes
only the legacy result cell and held count; receipt judgments and notes remain
evidence. No receipt aggregate writer is reached. Unrelated invalid requests
still produce errors and the existing parent pending guard still applies.
The regression invokes the real pipeline through the parent child-result
boundary and verifies both successful completion and unrelated failure.

## Separately approved operator reconciliation

`review-apply-parent-reconciliation-v1` is a typed branch of the existing
receipt-confirmation operator, not a normal intake or scheduled recovery path.
Implementation/CI is not approval to install its record or execute it.
Main merge, record installation, preview and application require separate
explicit authorization. No Script change or additional OAuth scope is needed.

The existing `kakeibo-production` concurrency owner must hold the lock for the
entire operator run. The existing execution guard checks fresh main/validated
SHA, the owner-only first manual attempt, the original failed scheduled run,
and absence of another writer. Ordinary guards and native receipt fences remain.

The fixed record binds the exact current parent/native payloads, manifest,
completed two-receipt plan, the financial seven tables in both value/formula
forms, financial metadata, current column UI/catalog/status, original metadata
and the two retained legacy judgments/import rows. Registration/backend may
remain enabled; financial write must remain disabled. Current original
references use the cutover's existing bound-owner GET path, including strict
version/owner/folder checks on the fixed manual pair. No source bytes are read.

The initial failed parent is retained verbatim in the record and the immutable
related evidence is digest-bound. A later current parent is allowed only as
another explicitly approved exact snapshot; this code does not derive a new
approval after ordinary scheduled work changes it. The pending attempt must
still equal the initial attempt, all other sources must be ready, and every
observation must match before release. A stale record stops without updates.

Preview performs no updates. Apply first appends the fixed record and exact old
parent bytes to the existing receipt store, confirms that archive independently,
then calls `release_after_reconciliation` for `review_apply` only behind an exact
payload transport. Existing histories, attempts, UUIDs, receipt records and
fences are retained. The operator independently reads both stores and all
observations again. Partial/unknown results stop without resending, overwriting
the archive, replaying the child or automatically starting CORE. Normal scheduled
success and any needed catch-up must subsequently be confirmed separately.

## Remaining integration boundary

This fix does not retire the whole legacy review command: non-receipt category,
matching and correction callers still depend on it. Old six-case intake, PDF
source/Unit binding, normal unified routing, device acceptance and deletion
remain incomplete. Shared originals require fixed native source bindings using
existing permissions; the ordinary current-inbox ownership gate is unchanged.
Medical AI prohibition, UNKNOWN non-replay, permanent fences and financial
approval boundaries remain mandatory.
