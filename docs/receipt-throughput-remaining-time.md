# Receipt admission and short-lived observation reuse

Normal all-inbox runs retain the shared production lock, saved cursor, privacy
gates and durable intents. Admission
uses the shared start time, an 840-second new-work boundary and the existing
Sheets attempt ceiling. Preparation still stops starting at 120 seconds. New AI
keeps its 600-second reserve for the existing independent readings/retries;
saved posting/work needs 180 seconds, and exception projection needs 120 seconds.
The legacy one-to-three-file path keeps its 300-second processing boundary.
An admitted operation always completes its existing intent/readback protocol;
admission is never cancellation, write authority or UNKNOWN recovery.

The all-inbox receipt scanner and worker now share one finite 1,800-second hard bound
including preparation. This replaces their 900-second abort, which could kill
an admitted intake after the receiver committed but before native metadata
finished. Other sources and receipt paths without that shared window retain
900 seconds. The extra time is completion room:
the 120/840-second admission limits, all stage reserves, API attempt ceilings,
380-second receiver RPC timeout, existing retry/503 pause policy, stage count
and common concurrency stay unchanged. No new work can start in that extra
room. A hard timeout still fails closed with pending/UNKNOWN; it never resends
or claims that an uncertain write did not occur. This finite allowance cannot
guarantee success under arbitrarily slow services.

After a normal all-inbox child completes, the unopened ordinary worker now
rechecks the same work reserve before opening clients or another child. If
there is insufficient room, its new work is deferred with zero financial/AI
calls. The completed inbox result and its saved continuation are retained.
This does not cancel in-flight intake or reset the shared clock. Fixed operator
scans, the legacy limited path and other sources keep their existing routes.

Allowlisted receipt error JSON without a stage now retains its fixed child
phase/class/site diagnostic in the parent report. It does not publish exception
messages, SDK bodies, original identities or inputs, and grants no retry.

PDF intake admission is rechecked after slow status/provenance preflight and
immediately before persisting started metadata. Exhaustion before that point
defers the case; after started, the existing single intake and exact native
finish continue. Native staging duration uses the existing numeric timing
schema. On a hard child timeout, only strict validated timing rows from partial
stderr are forwarded, never raw stderr/stdout, exception text, IDs or contents.

The existing bank/card execution-contract allowlist recognizes only this exact
receipt shared-file change. A fixed whole-file reversal reconstructs reviewed
main318 before all historical bank/card boundary tests; mutations to bank scope,
global timeout, raw output, workflow, state transport or authority still fail.
The bank/card business branches, timeouts, grants, records, state and settings
are unchanged; no bank or card run is dispatched by this change.

The additional unopened-worker block reverses byte-for-byte to reviewed
main320 before the existing whole-file reversals and bank/card mutation tests.
Only that exact receipt block is recognized; it adds no bank/card execution.

Each page AI wire permission creates a private, one-entry PNG text-extraction
scope. Its complete successful extraction can serve repeated local gates for
the exact immutable bytes/MIME within that permission only. Classification,
provenance, source, current page and grants are still checked. Independent AI
readings and retries create fresh scopes. Failed/incomplete extraction is never
cached; exception exit clears all private observations. No OCR text enters logs.
The ordinary Tesseract text/token calls now emit value-free `local_ocr` timings,
covering calls that previously lacked that instrumentation.

The PDF Context retains at most one original during its processing call. Fresh
metadata reads bracket every source observation. Downloaded immutable bytes can
be reused only when a positive Drive version and all selected metadata match;
missing/changed version, metadata, location or a failed observation invalidates
the cache. Processing exit clears it even if a deferred projection retains the
Context. Drive documents version as monotonic for every server-side change:
https://developers.google.com/workspace/drive/api/reference/rest/v3/files
Registry/Root state, ACL, authority, accounting and financial readbacks are not
cached by this change.

The pre-change ordinary run at the PR312 main took 348.581 source seconds,
saved one page analysis and three new page observations, and posted/linked zero
transactions; independent seven-table reconstruction accepted zero accounting
delta and no new AI UNKNOWN. It recorded 388 `drive_read` observations,
15 logical `sheets_read` calls and two Gemini wire attempts. There were three
PDF time deferrals and 13 receipt-budget deferrals (overlapping counters).
Existing Tesseract OCR was not instrumented, so its baseline count is unknown.
`drive_read` includes metadata/media/registry GET wrappers and original download
calls. It is not a download count or a total wire-API count. Comparisons must
retain those distinctions and account for different originals/workloads.

Regression coverage includes late saved posting and reserve exhaustion,
in-flight exact readback, financial UNKNOWN stopping later originals, replay
zero writes, fair successors, privacy failure/medical/payroll/provenance,
permission-scope resets and source version/race/cache-lifetime checks. Fixture
permission tests reduce three complete extraction requests to one per permission
while each independent reading still reloads source and current authority.

## Deferred native PDF exceptions

The all-inbox PDF handoff shares the same 840-second finish boundary. It no
longer applies the legacy absolute 600-second projection deadline on top of the
shared window. New case collection and each intake recheck the existing
120-second completion reserve and Sheets read-attempt ceiling, including after
the existing inter-case pacing. A started intake still completes its existing
claim, exact readback and native finish. The bounded staging count, legacy
projection deadline, privacy, whole-original ownership, frozen inputs and old
requests are retained. This changes scheduling, not the column layout, native
purpose, registration or financial authority.

With identical invented native data, the old all-inbox handoff stages zero
cases at elapsed 500, 660 and 719.999 seconds despite the worker admitting the
projection stage. The residual-window path stages that one saved exception,
with no AI or accounting call and no repeated intake on replay. At 720 seconds
or with 220 observed Sheet attempts it starts no case. A pacing delay or read
budget exhaustion between cases defers the next one. Clock/quota exhaustion
after the first intake does not abandon its native finish/readback. These are
synthetic boundary results, not claims of live handoff throughput or iPhone
device acceptance.

A definitively returned, non-retryable `analysis_review` can also resume its
missing whole-source structure case in the ordinary remaining-work pass. The
selector deduplicates one target per source and preserves any existing structure
case, including an old frozen reference. A fresh registry read must retain the
saved rejection and complete normal privacy; any unknown AI page or incomplete
financial intent holds the source. The ordinary native intake still verifies
the current original and whole-source ownership. This handoff does not reopen
AI, repeat the Context PDF download, modify the registry/history or advance the
AI page cursor. An existing due spatial-policy evaluation and 503 retry/pause
keep their original routes and reserves.
