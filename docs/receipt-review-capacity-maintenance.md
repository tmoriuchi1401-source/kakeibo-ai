# Same-tab forty-to-hundred product maintenance

This is an evidence-bound maintenance operation, not receipt approval or a new
financial path. It keeps the one-case-per-column review tab, original/item/case
IDs, request UUIDs, owner inputs, notes and all catalog/request history.

Routine column reads also request compact JSON for the metadata probe, header
and complete controls/values ranges. With one hundred dropdowns per case, a
cell-count bound alone can leave little response-size headroom. This preserves
the existing fields, ranges, original/column identity and control comparisons;
it adds no retry, omission or change to financial authority. Regression tests
model a successful response truncated by a byte cap: compact forty- and
hundred-slot reads retain all controls without mutation where pretty bodies
would exceed that cap.

The existing hosted production owner, shared workflow concurrency, review-only
authority, native maintenance journal and ScriptLock are reused. A pinned private
Drive backup holds the complete writable grid, dimension/object metadata and
catalog/request history. Its exact version, compressed/raw hashes, size, parent
and existing owner/service-account permissions are checked before and after
reading. Neither a backup nor visible zero difference grants posting authority.

The native journal retains only the backup reference and compact intent, within
the existing physical Root limit. Historical inline archives keep their original
decoder and size limits. Owner quiescence must be explicitly confirmed; ScriptLock
does not exclude direct Sheet edits by the owner.

| Phase | Existing owner action | Release condition |
| --- | --- | --- |
| Preview | Read backup, fresh UI and protected state twice | Exact preimage/identities/history; no mutation |
| Started | Save intent, pause receiver, apply once | Own native/Script fences retained |
| Verified | Independently read complete postimage and unrelated state | Same old inputs, IDs, notes, typography, history and zero financial effects |
| Restart | Finish own fence, resume existing receiver | Independent postimage and receiver readback still agree |
| Complete | Retain immutable evidence and final result | No automatic replay of any earlier command |

Two row insertions create the additional fields. The plan writes new slots and
capacity labels; old owner values are moved by Sheets. Old fold groups are removed
and recreated in the same batch so boundary inheritance cannot put sixty products
inside an old group. Their original collapsed state, row visibility and sizes are
restored. Unsupported owner objects stop preparation rather than being discarded.

Only inserted product fields are decorated, except known forty-option target lists
and ordinary cases which the old forty-product bound made entirely uneditable.
Those cases regain the generated input colours/dropdowns while retaining values,
notes, typography and custom validation. Formula updates use the existing stable
column metadata. Generated decoration is coalesced; formula/decorative payloads
are split at two million UTF-8 bytes. Every send is single attempt. Unknown delivery
retains both fences and must not be retried merely because an exception occurred.

The independent reader checks all moved writable cells and dimension metadata,
the hundred-slot logical view, complete case tags, catalog/request history,
protection identities and fold state. It checks ordinary/manual displayed arithmetic
without using that display as financial authority. The normal financial validator,
source/privacy checks, duplicate checks, writer and exact readback remain separate.

The existing `review_column_cutover` configuration selects this operation by its
typed schema; it does not intercept scheduled normal receipt processing. Preview
and apply still use the existing manual scope, review-only parent and owner.
The existing `review_column_restore` selection permits only an explicit apply
of a completed cutover with independently retained full postimage evidence.
After normal-inbox activation the Root no longer contains the retired two-case
legacy review plan. An explicitly typed capacity configuration selects the same
metadata-only authority and READY-parent path without reinstalling that plan.
The financial parent is never reserved, completed or released by maintenance.
The native and Script gates still require financial-OFF and the pinned complete
UI preimage; no other maintenance schema obtains this admission. Historical
row-to-column operations retain their original legacy-plan requirements.

For an already active normal Root, the existing zero-accounting setting lane
accepts `receipt-capacity-financial-pause-v1`. It can pause only a previously ON
setting, with the exact Root, unchanged protected observations, the approved
capacity preimage and explicitly confirmed owner quiescence. It retains its
predecessor digest in the existing private Root. It cannot activate a Root that
was originally OFF; the earlier limited-canary activation condition is unchanged.
The existing kind-application setting and frozen inbox owner answers remain in
the owner payload and are schema-checked without executing their intake actions.
Other active maintenance configurations remain mutually exclusive. The capacity
status reader uses the existing public owner RPC, with no added credential scope.

Resumption requires a completed independently verified migration, or an exact
verified rollback, plus unchanged financial tables, registry, binding and intake
scope. Reconstructing the old Root in a comparison copy must recover the exact
pre-pause digest. Only verified capacity journals and same-UUID draft-refresh
predecessors may be reversed in that comparison; current data is not rolled back.
The current full writable grid must match the verified postimage. An owner-only
GET predicts the single layout property's peer hash without returning private
property values; all other settings must remain unchanged. Every native update
is single attempt and uses the existing physical size limit. Unproved delivery
is read-only reconciliation, never permission to resend or enable processing.

Restoration compares the entire writable postimage, including newly inserted
cells and formatting. New drafts, registrations, products, notes, formulas or
presentation changes stop it before a new intent. ScriptLock rechecks that exact
preimage immediately before its action. The inverse removes only the two known
insertions, recreates old fold/protection ranges with the same identities, and
restores only cells changed by the verified migration. It never clears the whole
grid. Independent readback must reproduce the complete archived writable grid,
dimension metadata and histories before resuming the old receiver. Every send
is single attempt; a lost response retains the native and Script fences.

Full postimage hashes encode numeric IEEE-754 bits to keep Python and Script
consistent without conflating numbers, strings or booleans. Thus `1.0` and `1`
from the two JSON readers represent the same Sheet number; text `"1"` stays
distinct. Hashes and backup references are evidence, not financial authority.
Google may reorder protection ranges or folds while applying a batch. Comparison
normalizes only those unordered metadata lists and their omitted empty/default
values, retaining duplicates, identities and permissions. Cell, input, history
and mutation-request ordering remains exact. The immutable backup keeps its
original bytes and producer hashes.

The current-native source reader binds accounting observations to the case's
retained forty/hundred-slot snapshot. A factory without the full case resolves
only a supported view matching the exact retained native-ref digest, then pins
that capacity. Expanding the receiver never silently rebases an old forty-slot
snapshot or its shared-source admission proof.

Synthetic tests exercise the actual Script RPC and independent REST reader on a
forty-two-line ordinary case: same UUID, no registration, AI or accounting write,
and no replay. The real retained backup and captured wide UI also run through the
Script decoder/planner offline. These are not live Google or iPhone acceptance.

Activation remains incomplete: live operator/deployment acceptance and refresh
of old PDF cases held only by the prior capacity/pending-analysis presentation
must be completed and tested. Existing edited inputs and old UNKNOWN reservations
must not be silently adopted or cleared. Do not deploy or invoke this maintenance
on production based solely on the synthetic tests.

The backup decoder verifies the pinned compressed bytes, gzip length, exact raw
UTF-8 hash, member hashes and complete cell coverage. Its producer uses ASCII
JSON with escaped owner text. The Script hashes that exact string instead of
creating a JavaScript number array for every expanded byte. A thirty-MiB complete
synthetic archive is checked in a 256-MiB Node heap; actual Google acceptance is
still separate. Value-free phase markers identify backup metadata, download,
decompression, parsing and verification without logging original content.

An explicitly selected `receipt-capacity-no-effect-continuation-v1` can continue
only an untouched `started` operation before receiver pause. It reconstructs
the exact pre-pause ON Root in a comparison copy and verifies current financial,
registry, original metadata, catalog and full writable UI against the retained
preimage. The existing ScriptLock performs an independent read-only full-tab
verification twice; a failure label or HTTP status is insufficient. A paused
receiver, changed input, another started attempt or uncertain continuation blocks.

Only after those checks does the same hosted metadata owner retain the original
started operation, failed execution reference and exact no-effect proof inside
its new durable continuation intent. A separately named pause command checks
that intent and the full preimage again under ScriptLock. The remaining original
apply, verify, finish and resume phases each run once. The old attempt is never
deleted or silently treated as complete, and an uncertain continuation cannot be
selected again. No permission, financial validator, UNKNOWN fence or writer limit
is relaxed. Completion still requires independent exact postimage and unrelated
state readback before restoring the previously ON financial setting.

Full writable-grid reads also require a response-size boundary. A dense tab's
49,000-cell response can be far larger than a values-only response; an actual
owner-only verification reached JSON parsing failure around 51 million
characters without changing any tab, property or accounting record. An independent
complete GET of that same range returned valid JSON of about 56.8 MB. Apps Script
[documents a 50 MB URL Fetch response limit](https://developers.google.com/apps-script/guides/services/quotas).
That limit does not itself prove the exact cause of a malformed response.

The same reader now requests compact JSON in at most 16,000-cell row ranges.
A successful but oversized or malformed multi-row response is subdivided into
two complete smaller reads. No response fragment is repaired or accepted. Each
accepted range retains the full field mask and must match the same sheet and
structure; the final full preimage/postimage comparison remains mandatory.
A malformed single row, HTTP rejection or network failure stops. The operation
has a finite 96-read budget and paces its read starts, preserving quota headroom.
This read-only subdivision never retries a mutation or clears delivery fences.
Synthetic tests cover dense wide/hundred-slot tabs, preserved last cells and
metadata, oversized/truncated responses, concurrent structural changes, HTTP
rejection and the finite subdivision bound. Live Google acceptance is separate.

### Closing an unchanged failed continuation

A capacity apply or its continuation can fail after pausing the receiver. Neither its
HTTP error nor its `started` journal permits replay. The explicitly selected
`receipt-capacity-no-effect-v1` lane instead records a separate append-only
reconciliation in the existing Root. It preserves the original failed operation
and any entire failed continuation verbatim. It does not send a migration batch,
restore a stale snapshot, replace a UUID, register a case or write accounting.

The existing hosted metadata owner reconstructs the exact pre-pause Root in a
comparison copy and verifies current financial/registry/source observations. It
compares the complete writable tab, catalog and request history to the pinned
backup twice before writing its reconciliation intent. Under the same existing
ScriptLock, both finish and resume independently repeat the pinned backup and
full-tab comparison. A different STOP, changed input, new request, corrupt backup,
unrelated Root change or lost response blocks. Each mutation is sent once.
An additional owner-only verify command performs those reads without changing
any property and grants no recovery or posting authority.

Only a completed typed reconciliation can resolve this maintenance fence. The
failed journals remain `started` and immutable. A separate restoration of a
previously ON financial setting may recognize this unchanged **40-slot** result,
but must reconstruct the same original ON Root, compare the original peer
properties and independently observe all protected state. It cannot claim a
100-slot migration or restore ON for a previously OFF setting.

The lane uses the existing Actions owner, common concurrency, Root, private
backup and owner-only Script deployment. There is no new service or permission.
Synthetic tests and retained-data replay are not live Google acceptance. The
Google [503 troubleshooting guidance](https://developers.google.com/workspace/sheets/api/troubleshoot-api-errors)
identifies both service unavailability and request/spreadsheet complexity as
possible causes; an unchanged readback alone does not distinguish them.

The initial insertion batch now joins disjoint literal-only column updates into
fully covered rectangles. It preserves every targeted cell, including explicit
empty clears, string/number/boolean distinctions, and all nonvalue requests and
their order. Holes and nonvalue operations remain boundaries; formula, note,
broader-mask, overlapping or oversized input is rejected. If compaction would
increase the request count or encoded size, the original plan is retained.
The same one-send atomic mutation, full preimage/postimage checks, 2 MB bound,
native journal and STOP/UNKNOWN behavior remain in place.

An offline replay of a retained complete plan reduced its initial batch from
1,315 operations / 1,737,052 bytes to 438 operations / 1,414,791 bytes. All 95,917
literal cells and every nonvalue request matched exactly. This is a planning
measurement, not a proven 503 cause or a live migration success. It introduces
no extra API call and does not authorize replay of the failed operation.
