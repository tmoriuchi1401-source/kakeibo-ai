# Receipt review failure boundary

The earlier parent runner reserved its financial `receipts` attempt before the
confirmation preflight and the review-only initialization. Any child failure
therefore retained the same parent pending marker. The common readiness check
correctly refused dependent accounting. This conflated a review metadata
operation with a financial attempt.

The parent captured child stdout/stderr privately but discarded unclassified
failure details. A `source_command_failed` report alone cannot establish the
original child's exception or failing native call. Read-only checks succeeding
later are not proof of the earlier failure's cause. The regression reproduces
the observed process-failure/pending/readiness sequence; its injected exception
is synthetic, not an attribution of a historical exception.

A concrete production/test dependency gap was also found: the production
install supplied `httpx2`, while `source_error_code` unconditionally imported
classic `httpx`. Only the test requirements supplied classic `httpx`. That
handler can replace an original error with `ModuleNotFoundError`, leaving the
parent without its JSON failure. Declare the direct runtime dependency and
keep the handler's built-in/fixed-code reporting usable if it is absent. The
existing OCR runtime CI job now exercises the real error mapper after installing
production requirements only, with network access denied. Tests also remove
classic `httpx` and exercise the actual CLI error/JSON path. This establishes
the diagnostic defect; it does not recover the lost original exception.

## Minimal boundary change

Only the existing typed, bounded review-only plan selects the metadata branch.
It requires the same hosted main/validated SHA/workflow/legacy guards, a fresh
exact READY parent and the existing shared Actions concurrency lock. Existing
pending markers still deny entry. This path neither begins nor releases the
financial parent; it cannot admit a financial plan through `NativeReceiptWriter`.
Its Sheets clients use read-only scopes; AI/mail/other financial authorities
are removed. Normal financial execution retains its original parent lifecycle.

Metadata uncertainty remains fenced in the existing native receipt store and
owner Script. Initial namespace installation first reserves the existing Script
STOP under ScriptLock. It can clear that particular reservation only after an
independent GET/hash/owner/financial-OFF/empty-state readback. Missing state or
ambiguous delivery cannot reset the reservation. Later intake preserves the
existing native started/request/UNKNOWN contracts. No original or financial
operation is introduced.

Bounded failure diagnostics retain only an allowlisted phase, exception class
and app filename/line. Raw HTTP errors, stderr, originals, credential values and
business input never enter public reports. Successful child parsing remains
strict; diagnostics grant no retry or write permission.

Earlier CI substituted factories/contexts and successful subprocess results in
separate tests. It did not compose a failed receipt child with the parent ledger
and subsequent CORE readiness assertion. New regressions exercise that chain,
actual owner Script/native store composition, lost responses, existing pending
and stale authority, plus mutation-sensitive whole-file checks of the unchanged
bank/card remainder.

## Separately approved operator reconciliation

The existing manual `receipt_confirmation` scope may carry one private fixed
reconciliation record in the existing owner configuration. This is separate
from review execution and requires main/state-operation approval. The record
binds the failed SHA/run/attempt, exact parent/native hashes, original source
metadata/hashes, seven financial tables in both formula and value rendering,
book metadata, review inputs/validations/catalog/history and the fixed plan.
Both receiver switches must remain OFF and STOP must be absent.

The read-only operator observer binds to the original folder in the approved
record and native manifest, which may be a historical processed folder. Every
original's exact parent and owner must agree with that immutable manifest and
the existing review binding. Today's ordinary intake inbox is a separate scope;
using it for this historical observer incorrectly rejects legitimate evidence.
No folder setting is rewritten and no binding check is removed. Normal intake
keeps its live-inbox check, and the observer provides no intake/write methods.

### Related legacy execution paths

The historical observer correction alone does not fix migration execution.
Namespace bootstrap, hosted runtime creation, source freshness checks and the
native legacy validation factory also previously supplied today's inbox. They
now share one resolver. A validated native manifest selects the historical
folder only when a typed owner-approved review-only plan exists. The existing
owner port must still agree with that folder, and any source check must exactly
match a plan entry. Conflicting installed/configured plans, a changed financial
book or substituted ID/hash/version stop before source access. Historical
evidence does not follow changes to today's inbox/processed settings. Neither
global folder settings nor the owner port's binding guard changes.

The scope audit covers saved-candidate staging (still subject to its explicit
migration authority), manual drafts, registration/backend validation, native
medical entries, PDF ownership and the synthetic hosted entry. Medical entries
retain their stored original folder; PDF and synthetic ownership keep their
own pinned bindings. The owner Script still checks exact parents/owner/hash/
version for each legacy original. No folder exception or AI access is added.
An ordinary inbox run cannot borrow a historical review binding.

Regressions deliberately use different inbox/processed folders and exercise
bootstrap, the actual hosted factory, native service validation and the real
owner port factory. Earlier migration tests replaced these factories and used
the same synthetic folder in both roles, hiding the execution-path mismatch.

It first appends an immutable copy of the exact old parent/attempt and evidence
to the existing native file. It then uses the existing operator-only
`release_after_reconciliation` through a one-exact-payload transport. Every old
native key/history remains intact. Independent readbacks surround both writes.
No source is rerun, history overwritten, native intent reset, new file created,
financial writer invoked or schedule changed. Any partial/unknown result stops;
there is no automatic replay, rollback or CORE catch-up. An already-started
archive requires fresh independent reconciliation, not another apply.

These tests establish synthetic contracts. They do not establish production
recovery, financial connection, iPhone acceptance, deletion safety or completion
of the integration goal. Those remain separately verified operations.

## UI cutover metadata reader incident (2026-12-02)

The approved cutover stopped while reading original metadata, before its native
intent, receiver pause or UI mutation. One historical displayed original was
visible through the existing owner OAuth but returned 404 to the accounting
service account. Independent reads established unchanged review cells/catalog/
request history, seven financial tables in value/formula rendering, original
metadata and native/parent bytes. There was no parent pending to release and no
cutover intent to reconcile. The failed run is retained without replay; only
the temporary cutover sidecar was removed after the no-effect proof.

The local preparation had used owner OAuth, while the actual child used the
accounting service account for all displayed originals. Earlier composed tests
substituted one universally readable Drive client and therefore missed this
principal difference. The correction uses the already-bound review owner for
original metadata only. It does not broaden scopes/sharing or transfer source
ownership. Existing fixed-manual-source version/location/owner requirements and
before/after metadata equality remain unchanged.

Permission-aware regressions now run the actual parent scan, sanitized child,
factory, owner HTTP boundary and Script receiver with a denied accounting
reader. Owner denial stops before intent and before pause in both modes. A
read-only Cloud preview reuses this path, including the same fixed UI preimage
and current READY parent, without creating a native intent or pausing intake.
CLI/environment mode mismatch stops before any context or authority is opened.
Unknown apply/restore deliveries keep their existing permanent no-replay guard.
Synthetic composition and local owner metadata reads do not establish live
Cloud preview, Google cutover calculation or iPhone acceptance.

The receipt-only shared-flow preview delta has an exact six-block reversal to
approved main237. The remainder must then pass the existing whole-file/AST
comparison with the reviewed bank/card contract. Its new exact code digest is
listed without changing historical proofs, business records, bank/card control
flow, schedules or authority. Modified preview scoping/credential conditions,
bank branches or unrelated shared lines fail the reversal and mutation tests.
This candidate digest remains subject to the fixed-head main approval gate.
