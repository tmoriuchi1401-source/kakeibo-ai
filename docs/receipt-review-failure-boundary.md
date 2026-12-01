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
