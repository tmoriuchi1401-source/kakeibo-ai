# Receipt failure diagnostics

A failed receipt stage may already have committed earlier receipts. The parent
must remain failed and the production ledger must remain pending until readback
and reconciliation; a failed run is not evidence of zero writes.

The receipt adapter now reports fixed error codes and one of these stages:

- `receipt_preflight`: inbox listing or the approved source-plan checks.
- `receipt_processing`: receipt parsing and accounting materialization.
- `receipt_archive`: moving a recorded source to the existing processed folder.
- `receipt_projection`: refreshing derived views after completed receipt writes.

On failure, `counts` describes only completed source results. A commit followed
by a lost response can therefore be absent from these counts. They are diagnostic
lower bounds, not authoritative accounting totals or evidence for releasing a
pending marker. `failure` remains nonzero and dependent accounting remains skipped.
The ledger's stored counts continue to describe its last successful run.

Only enumerated error/stage strings and nonnegative integer count fields cross
the child boundary. Exception bodies, stdout/stderr, filenames, source IDs,
receipt amounts, and provider response bodies are not added to the report.
Unknown error text is still suppressed. No write retries or pending-state recovery
are introduced by this change.

This improves diagnosis of production run 35544075700, whose original child
exception was discarded. It cannot recover that past exception or establish its
root cause. Existing successful receipt writes must be reconciled before a new
bounded production attempt.

## Sheets batch rejection during column UI cutover

A cutover can have paused its receiver and persisted its native archive before
the first Sheets batch fails. Keep that started intent and its Script STOP;
neither a failed job nor a rejected-response diagnostic releases either fence.
This UI-only path leaves the unrelated financial parent ready, but receipt
registration remains unavailable until separately approved reconciliation.

For a non-200 batch reply, the Script now emits only the HTTP code, allowlisted
Google canonical status, and a request index/type bound to the outgoing batch.
Malformed or unbound details use `UNKNOWN`, `-1`, and `unknown`. The provider's
message, response body, stack, URLs, cell values, and credentials never become
diagnostics. The owner RPC and child/parent sanitizers preserve only this small
`sheets_batch` object. Transport exceptions retain their existing unknown path.
No retry, deferral, restoration, receiver restart or intent release is added.

The first-batch rejection regression runs the actual Script and checks the old
UI, packed archive, UUID/request history, native receipt state and financial
parent remain preserved while replay remains denied. Its HTTP 400 reason is
synthetic. It cannot establish the rejection reason of a past production run:
the previous Script discarded that response. An actual native Sheets canary
requires its own fixed target, backup, no-effects/restore proof and approval;
the fake Sheets implementation is not a live API compatibility check.

Native Google verification reproduced an adjacent-group rejection: adding the
next sibling extends the preceding group, so the following exact-range update
fails. Keep each section's first heading outside the group. The same audit
found dimension metadata belongs in `data.columnMetadata.developerMetadata`,
with output `locationType=COLUMN`; BOOLEAN rules omit `showCustomUi`; and a
value/run batch can discard archived cell links. Read the actual metadata,
compare native checkbox semantics, and reapply archived links last in the same
atomic batch. Rollback and ordinary new-case insertion preserve links too.
Unsupported mixed link/run content or pre-existing dimension metadata stops
preparation rather than guessing a mapping. No capacity, IDs or writer change.

The separately approved existing synthetic book proved 1/8/9/38/40 item totals
and zero differences through the native metadata-directed formula API. Its
original eight cases, table, protection, all cell attributes and dimensions
were independently checked and the approved canary range restored. This is
native compatibility evidence, not production cutover or device acceptance.

## Separate no-effect operator closure

`review_column_no_effect` is an explicit owner-maintenance sidecar, not an
automatic retry or recovery default. It binds the exact failed operation hash,
fixed cutover digest and failed-run reference. Under the existing common lock,
reconstruct the exact pre-intent native payload and compare its saved hash;
independently prove the entire old UI, catalog, requests, original metadata and
auxiliary state unchanged. The exact receipt-native preimage rules out a new
claim/writer intent. Completed unrelated periodic progress may advance the
global financial observations before the new lock window: freeze the complete
current seven-table values/formulas/metadata inside that lock and compare it
throughout closure, retaining both historical and fresh observation hashes.
Any financial drift during the window stops. Registration/backend must be
OFF with exactly this operation's STOP. Drift, partial effects, another fence,
or an existing closure attempt blocks every operation.

Keep the original started operation and packed archive unchanged. Append a new
closure intent to the existing native store. The same ScriptLock rereads the
exact archive/UI/history before clearing only that temporary STOP, then before
resuming the receiver. Complete the appended proof only after independent
readbacks. A lost response leaves the native fence unresolved; no repeat,
forced completion, UI restoration or financial write is attempted.

The ordinary owner recognizes only a complete, hash-bound closure proof. The
original cutover digest remains present and is NEVER eligible for apply again.
A later separately approved UI cutover therefore needs a new configuration
digest bound to the same preserved source archive. This change adds no source
authority, permanent-fence release, credential, scope, server or store.

GenAI Interactions uses a different API-error hierarchy from
`google.genai.errors.APIError`. Both the current GAOS compatibility hierarchy
and the earlier Interactions hierarchy must be recognized explicitly. Otherwise
Interactions 429/503 responses miss the existing extraction-deferral policy and
are reported as unknown source failures. Status attributes on unrelated errors
(including Sheets/Drive errors) do not authorize deferral. Connection/timeout and
invalid-response errors remain failures with fixed diagnostics, without automatic
replay. The exact provider error in past runs remains unknown.
