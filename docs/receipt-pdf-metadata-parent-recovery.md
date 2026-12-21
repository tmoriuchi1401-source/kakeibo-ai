# Completed PDF metadata and parent reconciliation

A normal receipt run can finish saving a page analysis, continuation position
and an exception draft before a later state read fails. The parent remains
pending. Neither an analysis-started proof nor an unchanged-state proof describes
this outcome. A successful independent ledger comparison alone does not authorize
a new run or clearing that parent.

The existing `receipt_confirmation` operator accepts the bounded
`receipt-pdf-metadata-progress-parent-reconciliation-v1` record. It reuses the
existing hosted execution guard, shared production lock, metadata archive,
parent release, exact delivery readback and idempotent delivered-state check.
It creates no normal schedule branch or automatic recovery. The private record
must be separately approved and installed in the existing owner configuration,
as required by `receipt_parent_recovery.py`; ordinary registration cannot create it.

Before approval, retain the actual failed run/attempt/head and both independent
snapshots. Audit the existing intent-before-write contract and all seven financial
tables, formulas and metadata. Unknown financial delivery remains ineligible.
The record binds the before/after evidence and the failure-evidence digest.

The additional proof reconstructs every earlier Root key and registry record:

- Only 1–3 untouched `observed` normal pages may become `units_observed`, with
  saved analysis and held Units. Old page fields and authority remain exact.
  New Units have no financial intent, readback, posting authority or projection.
- Only 0–3 new completed intake drafts may be removed in the reconstructed
  before view. Their standard request, catalog case, source/hash and current
  native reference must agree. A draft remains a draft; it grants no registration.
- Only the saved continuation position may additionally differ in Root.
  Changed cursors must reference existing registered pages and sources.
- The complete old review view must reconstruct, including all cells and their
  properties, dimension metadata, catalog, history and protection fields. New
  case columns must be the last contiguous occupied case headers. Existing
  empty tail columns are retained. API chunk boundaries and empty cell objects
  are representational; conflicting chunks or unknown data shapes reject.
- Google may reorder `unprotectedRanges`. Their order is normalized while all
  entries, multiplicity, IDs, editors and remaining protection fields are kept.
  This comparison grants no UI mutation or security authority.
- All target source inventories must be complete and normal. Medical, payroll,
  sensitive, unresolved, changed privacy or started analysis on those sources
  rejects. Financial intents anywhere must be absent or already complete.
  All pre-existing AI UNKNOWN records remain byte-for-byte logical evidence.

The financial-enabled, non-stopped normal state, exact ready pre-run parent,
failed pending parent and unchanged peers are required. The parent must equal
the ready parent plus the existing begin/failure transitions only. Counts and
last success are preserved. Source owner/service-account metadata is independently
read twice each; review binding, pending registration and processing status,
financial tables and full current review snapshots remain pinned through release.

Preview writes nothing. Apply can write the existing Root archive once and the
exact parent release once. Registry, original, UI, financial, AI, registration,
native financial intent and checkpoint writers are not exposed. Unknown archive
or parent acknowledgements require actual readback and never blind resend. Old
zero-effect and analysis-started schemas keep their original stricter contracts.

After separately approved recovery, independently read the archive, parent,
all financial tables, registry, originals and review view again. Restore the
temporary owner configuration exactly before considering a new normal run.
Preserve the original failed conclusion and saved continuation; never relabel
the failed run as successful or replay it. Further processing uses a fresh normal
run only after this reconciliation. This document grants no production approval.

## Completed intake with unchanged analysis

The same operator also accepts the separate
`receipt-pdf-completed-intake-parent-reconciliation-v1` record. This describes
1–3 already completed normal intake drafts when a later read fails, with the
entire registry unchanged and no new analysis. The earlier Root and complete
review view must reconstruct by removing only those exact new drafts and the
allowed continuation difference. Every old input, UUID, history and UNKNOWN
stays exact. Current source/privacy, literal cases, references, financial
tables, manifest, execution and common-parent checks remain mandatory.

It cannot enter the metadata-analysis schema or disguise changed analysis as
intake-only progress. Preview writes zero. Apply adds one audit archive and
releases only the exact receipt parent once. It does not deliver cases, change
drafts, reparse AI, write registry/originals, register or touch finance. A prior
archive with an unreleased parent stops; only an already delivered release can
be read back without another write. A separately approved fixed record and
independent readback/restoration are still required. No automatic recovery or
new owner authority is created.
