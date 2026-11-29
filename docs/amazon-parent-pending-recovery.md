# Amazon parent-only pending recovery — proposal, not activated

This entry addresses partial release run `46215359352` at production SHA
`24f432e1714eb3d622906213941c867fd795e250`. Its native write committed the
exact approved generation160 payload. Parent Amazon remained pending; parent
write was not attempted. The old two-target entry is consumed and cannot be
resent. This proposal neither retries it nor gives native160 another writer.

Merge/deployment, production Preview dispatch and parent release are separately
unapproved. CORE=false, card/bank=true. All current preparation uses readonly
Google access and memory transports. Financial and production-state writes=0.

## Historical failure: established facts and limits

The saved cloud report contains `stage=amazon_gmail_independent_readback`,
`exception_class=guard_rejected`, `http_status=null`, native `attempted_unknown`,
parent `not_attempted`. Native bytes were subsequently independently confirmed
as the approved ready160 payload. Parent, other sources and protected financial,
document/rule/ACL fingerprints were unchanged immediately after failure.

The production exception classifier maps `aupay_card_window_preview.Stop` to
`guard_rejected`, while this entry's own `StateError` maps to `state_error`.
The old main discarded the safe `error_code` and metadata mismatch-field names.
The original stage also covered a later parent prewrite guard, but its native
marker would then already have been `ready_verified`. The actual marker remained
`attempted_unknown`. The old code and concrete transport types therefore narrow
this failure to the post-native `recheck()` observation, before native verification
was marked complete, rather than a successful native check followed by parent write.

### All checks reachable while the original stage was active

| Check | Original rejection and relevance |
|---|---|
| Direct GET native transport metadata: not trashed, exact folder, JSON mime; read succeeds | `StateError`; not the reported exception type |
| Direct GET bytes equal the approved native after-payload | `StateError`; not the reported exception type |
| Initial reads of all four state files: exact ID, folder, non-trash, JSON mime, nonempty version | `Stop(state_target_mismatch)`; candidate |
| Each state metadata before/after its media read exactly equal | `Stop(state_changed_during_read)`; candidate, allowed field differences are id/parents/trashed/mimeType/version/modifiedTime/size/md5Checksum |
| Card/bank envelope validation, ready and no attempt | state validation / `StateError`; distinct classification |
| Financial metadata spreadsheet ID | `Stop(financial_target_mismatch)`; candidate |
| Required financial/control sheets present, no duplicate titles | `Stop(financial_sheet_missing)`; candidate |
| Financial batchGet spreadsheet ID and response-range count | `Stop(financial_collection_incomplete)`; candidate |
| Each returned financial range matches its requested sheet | `Stop(financial_range_mismatch)`; candidate |
| Total serialized financial snapshot <=64 MiB | `Stop(financial_snapshot_too_large)`; candidate |
| Five protected projection reads and money schema/closed-intent checks | projection/money errors; distinct classifications |
| Rule reads, ACL reads, GET-only allowlist/deadline/read-failure checks | evidence/API errors; distinct classifications |
| Repeat all four state reads: same target and stable metadata around media | the same two `Stop` candidates above |
| Repeat-read state bytes and full proof equal the initial observation | `StateError`; not the reported exception type |
| Full protection equality: financial values/formulas, five documents, rules, ACL, peers | `StateError`; not the reported exception type |
| Exact native-after and parent-before bytes | `StateError`; not the reported exception type |
| Full parent/card/bank proof equality, including metadata; native proof then adopted after its exact-byte check | `StateError`; not the reported exception type |
| Later parent-prewrite live guard and another full recheck, before the original stage label was replaced | live env/main/current-run/original-failure/active inventory/release-history checks plus the same recheck; actual native marker excludes reaching this later point |

The live guard checks owner/manual/main/attempt1/GitHub-hosted Linux,
checkout/event/workflow/expected/validated SHA equality, no debug/AI/Gmail input,
all required flags, confirmation, fresh main/current run identities, the original
failed Amazon run, every active/queued/waiting/pending/requested run inventory,
complete paginated recovery history and no prior release/unknown dispatch.
The expiry check denies starting effects; after native was attempted the existing
bounded-completion rule retains live checks without cancelling already-started work.

These facts leave seven fixed nested `Stop` reasons as candidates, not one proven
historical cause. No per-read response/metadata or individual rejection code was
saved at that instant. A synthetic metadata-race reproduction produces the same
old report shape, but does NOT prove that the real failure was a metadata race.
Subsequent stable reads cannot establish immediate read consistency retroactively.

ACL permission-array order remains significant to the existing digest. A changed
order, financial value/formula changes or document fingerprint changes still fail
closed; no sorting, retry-until-equal, metadata exemption or guard relaxation is
introduced. A direct fingerprint mismatch would have produced `state_error`,
which is different from the reported old exception. The exact observations during
that failed read are unavailable, so transient concurrent anomalies are not inferred
away merely because later hashes match.

## Fixed diagnostics, no values

Every `require` call site in the two recovery modules has a fixed `AR_*` or `AP_*`
code enumerated in `amazon_recovery_diagnostics.GUARD_CODES`. Full protection
comparisons now report the rejected category; state proof checks distinguish
payload hash and metadata digest per fixed source. Comparison truth conditions
are preserved, including key completeness and ACL-array order.

Nested state/financial guards have distinct fixed codes. Observation context
identifies initial/repeat state source, financial, protected-document key, rules
or ACL. Metadata mismatch diagnostics expose only allowlisted field NAMES.
New stage names distinguish prewrite live checks from postwrite independent
readback. Outputs include the existing safe exception classification/status and
safe error code. Arbitrary text, bodies, headers, URLs, credentials, IDs/bindings,
state contents and hashes are not used as diagnostic values. Diagnostic failures
never cause another read/write attempt or alter a state transition.

## Separate parent-only approval boundary

`amazon-parent-pending-recovery.yml` is manual/owner/main/attempt1 only. It uses
GitHub-hosted Linux, the existing `kakeibo-production` concurrency group with
cancel-in-progress=false and queue=max, existing key/capsule/GET clients, and no
new Secret, Variable, service or resident process. No ingestion, Gmail/AI input,
financial client or native writer is available on its write path.

The purpose label, preview/release signature scopes, confirmation and workflow
history are distinct from the consumed two-target entry. The original source
failure and partial-release run remain fixed at attempt1. The old release history
allows only that fixed failed release; it is never reset or replayed. Known old
readonly Previews do not block this case, preserving the existing Preview allowance.
Any previous parent release/unknown dispatch consumes this new case too. Failed
Previews do not consume release authority. Complete history is paginated.

The immutable partial-state anchor binds native160, original parent Amazon source,
checkpoint and exact state bindings. Native160 must match the entire approved
payload hash `e9ce095a6dca7fa551ce1365799efe2b54fe1304963168a1d23d7e52f0842ebd`.
The original Amazon subtree stays pinned to its pending/error/attempt identity.
Existing bounded normal-card/bank audit validation is shared without relaxing it:
each unique scheduled run must have successful real job/processing step, main
ancestry, independently verified business delta and preserved old evidence, no
unexplained changes, and account for parent generation+2. Native/Amazon and every
unaudited source remain fixed. No intermediate unattended Drive metadata snapshots
are required. During an execution, the fresh signed snapshot is frozen exactly.

Current independently audited evidence includes bank scheduled run `46216855570`,
job `141202815949`: successful apply, financial write_requests=0, written=0,
one new noop run and its matching checkpoint, all 62 older run records retained.
Parent1447→1449 changed only bank completion data; bank114→116 completed normally.
Native160/card143 and financial/documents/rules/ACL remained exact. This normal
update is retained, so the current memory plan is parent1449→1450.

Preview uses only memory `ProductionLedger.release_after_reconciliation('amazon')`.
Release creates one lazy Drive writer bound ONLY to the parent file, calls that
existing API once through exact-payload `ReleaseOnlyTransport`, and independently
rechecks all state/content/metadata. No source-selector/native writer factory is
accepted. Signed approval explicitly requires native_write_authority=false and
financial_write_authority=false. Its max900-second lifetime is checked before
starting; live checks continue through started bounded completion.

Release requires a successful same-SHA/same-record parent Preview, actual job AND
processing/upload steps, canonical receipt artifact with state/native/financial
writes0 and equal fingerprints, plus separately signed independent post-Preview
readback. The old two-target Preview does not authorize this parent operation.

| Target | Exact proposed change |
|---|---|
| Parent | Execution-start generation G→G+1; only Amazon phase/attempt/error cleared |
| Native160 | Complete payload/checkpoint/files/history and metadata preserved; writes0 |
| Other parent sources, card/bank, financial, protected documents/rules/ACL, originals/config | Fully preserved; writes0 |

Drive compare-before-write is not an atomic CAS. Existing shared exclusion and
single writer remain required. A changed payload before write, competing run,
failed/unknown response, mismatched readback, expired approval or unexplained
change stops. No retry, rollback, deletion, SQL mutation, checkpoint advance,
catch-up Apply or CORE activation exists in this entry. A lost parent response
consumes the attempt even when later readonly reconciliation finds ready state.

## Validation and deployment status

Synthetic regressions cover partial-state Preview and exact parent-only release,
zero native writer allocation, normal peer updates, fingerprint/metadata/ACL-order
rejection, independent guard codes, metadata races, lost/corrupt responses,
duplicate/replay, concurrent runs, compare-before-write, signature scope/expiry,
actual entry adapters and existing two-target/state/ledger/catch-up behavior.
Cloud CI uses synthetic fixtures and no production Secrets.

Readonly current-data memory validation proves the proposed bytes only. It is NOT
a production cloud Preview or release approval. PR deployment, production Preview,
parent release, Apply and CORE remain separate decisions. Cards/bank schedules,
protected documents and old evidence remain unchanged by this proposal.
