# Fixed Amazon pending recovery design — not activated

The entry prepares one state-only reconciliation of failed run `46166522669`.
It reuses `DurableState.release_after_reconciliation`,
`ProductionLedger.release_after_reconciliation`, the existing exact-payload
`ReleaseOnlyTransport`, RSA/AES/PSS capsule decoder, GET-only observers and the
`kakeibo-production` concurrency group. There is no ingestion or financial writer,
new service, database, credential, Secret, Variable or local resident process.

## Approved work and execution boundary

PR223 deployment was separately authorized. This new workflow/code is a proposal;
its merge, production Preview dispatch and state release require subsequent owner
decisions. Amazon native159 and the original Amazon parent source remain pending;
the parent generation and other sources may advance through normal scheduled runs.
CORE=false, card/bank schedules=true. No release capsule is issued by this PR.

The workflow is manual only, defaults to `preview`, and requires the owner as both
actor and triggering actor, attempt1, GitHub-hosted Linux, main/ref/workflow/event
identity, and checkout/event/workflow/expected/validated SHA equality. Fresh GitHub
GETs recheck main, current run, the original failed run and all active/waiting runs.
Another active or queued run stops execution. The shared lock is preserved with
`cancel-in-progress: false`, `queue: max`. Choose an idle maintenance interval away
from bank 06:47 and card 09:23 JST; this entry never delays/retries or changes cron.

Repository Variables are the trusted job-start snapshot, matching the existing
production guard. `GITHUB_TOKEN` cannot continuously read repository Variables;
no PAT is introduced. The entry never mutates configuration. Independent operator
checks must confirm flags before/after a future approved run.

## Private evidence and separate approval

The signed current record contains:

- Exact state bindings for Amazon, parent, card and bank; the projection folder.
- Before payload hashes and independently observed metadata digests for all four.
- The original checkpoint and fixed failed run; the current parent generation is read at execution start.
- Financial values AND formulas (whole-table, including controls), five protected
  money/journal documents, category-rule values/formulas, relevant ACLs, and peer
  state hashes (preserving card alias/UNKNOWN/archive and bank history).

The original audited record remains an immutable anchor. The complete Amazon
native payload (including pending identity/checkpoint/files) and the original
Amazon parent-source subtree are separately pinned. The complete current record
is no longer pinned to the first observation: it is signed afresh and frozen for
that execution. Normal card/bank runs therefore do not require a code change.

Changed state must be explained by an independently audited, bounded set of normal
scheduled runs from the anchor to the latest snapshot. Each run's audit binds the
same anchor/latest state/protection fingerprints, actual parent before/after bodies, source, run/job IDs and a private
business-audit evidence hash. It must attest exact business-delta verification,
protected-history preservation and no unexplained changes. The code checks real
scheduled owner/main/attempt1 run and processing-job/step success, main ancestry,
normal parent begin/complete generation+2 per audited run, and preservation of every unaudited parent
source. Only audited sources' native/metadata and normal financial/document effects
may differ; Amazon, rules, ACLs and unaudited peers remain fixed. The operator uses
existing card/bank planners/readback/history/alias evidence to audit actual rows,
amounts and protected holds; workflow success alone is never business proof.
No intermediate Drive payload/metadata snapshots are required for unattended runs;
the known anchor, latest independent readback and complete verified run inventory
must account for the whole difference. Every run has a distinct ID, and missing or
duplicate runs cannot explain the parent generation change.

A failed/skipped/cancelled scheduled run can be recorded only as a separately
audited zero-effect observation with an unchanged snapshot. It never explains a
delta. Missing run evidence, unknown changes or new pending/unknown money intents
deny recovery. These signed audits are reviewed evidence, not an automatic rule
that declares arbitrary changes normal. During the recovery itself all current
hashes and metadata are frozen and independently rechecked; later normal updates
require a fresh record and Preview, not paused schedules or a new code pin.

Use the existing SA key and existing capsule format, a new purpose label and
operation-specific scope. Signed approval binds record hash, exact code tree and
main SHA, operation, observed time and expiry (maximum900 seconds), owner approval,
`financial_write_authority=false`, and `state_release_authorized` equal to whether
the operation is release. Preview approval can never authorize release.

Release additionally requires explicit `RELEASE_AMAZON_PENDING_46166522669`, and a
signed successful Preview run ID. That run must be owner-dispatched, attempt1,
same main SHA/workflow and same record hash in its workflow-derived run title.
The selected `reconcile` job and named processing AND receipt-upload steps must
have executed successfully; skip is rejected even when the workflow is success.
The entry downloads the small safe receipt artifact from that run, validates its
canonical contents, zero financial/state writes, equal before/after fingerprints,
and independent-readback result. The release signature also binds the downloaded
artifact/receipt hashes and a separate operator GET-only post-Preview audit of the
same current snapshot. No state payload, personal data or HTTP body is uploaded.
The signed artifact redirect receives no GitHub token/cookie.

Any prior release/unknown dispatch consumes this fixed case even before its first
acknowledgement. Failed/skipped/rerun Previews do not consume release authority;
a new successful Preview with fresh evidence remains possible. Run history is
paginated so an older release cannot hide behind many failed Previews. An
incomplete or excessively large inventory fails closed; it is not silently ignored.

## Execution and exact planned delta

| Mode/target | External change |
|---|---|
| Preview | 0 writes; both APIs run only on memory transports |
| Release: Amazon native | 159→160, pending→ready, attempt cleared; all files/checkpoint/history exact |
| Release: parent | execution-start generation G→G+1; only Amazon pending/attempt/error cleared; all other fields exact |
| Financial, protected docs/rules, card, bank, originals, configuration | 0 writes |

Before allocating either target writer, repeat live execution checks and independent
protected-content/state observations. The exact proposed JSON is derived using the
existing APIs in memory. The only write capability accepts that exact payload hash
once. A Drive-only OAuth client is created lazily for the selected state target;
no Sheets mutation client or Gmail/AI credential is supplied. Native is released
first, independently read back through GET-only clients, then parent is rechecked
and released. Preserve the parent barrier if any intermediate check fails.

Both the API's own readback and an independent readback must match, followed by
fresh protected-content/peer checks. No retry, rollback, deletion, SQL edit,
checkpoint advancement, source replay, old-run success rewrite or CORE activation
is provided. Approval expiry prevents starting writes; it does not by itself
cancel completion of an already-started exact two-state operation. All execution,
concurrency and independent state/content checks continue during completion.
The existing compare-before-write rejects a changed payload; it is NOT an atomic
Drive CAS, and two Drive files are not one transaction. The shared cloud lock and
single authorized writer remain mandatory. Uncoordinated external writers are
unsupported; read/metadata checks detect changes before/between/after effects but
do not create a distributed CAS. No CAS/lock semantics are weakened or replaced.

On timeout/lost response, leave the actual state in place and report the fixed
stage, exception classification, HTTP status when available, and per-target
`not_attempted` / `attempted_unknown` / `ready_verified`. Neither field values nor
exception text, IDs/bindings, HTTP bodies, credentials or capsule are logged.
Independent operator reconciliation and a separately reviewed plan are needed
after partial/unknown state release; this fixed entry cannot resume itself.

## Acceptance before any production use

Synthetic tests cover encrypted/signed scope and record substitution, stale
approval, wrong main/actor/runner/attempt, competing runs, consumed release,
financial/state/metadata drift, peer pending, Preview writer allocation0, exact
two-API delta, first/second lost responses, no retry/rollback, and safe output.
Existing durable state, parent ledger, capsule and Amazon catch-up regressions
remain. Additional tests exercise normal card/bank deltas and dynamic parent
generations, unexplained-change rejection, failed Preview recovery, pagination,
skip/job/step/receipt/write-count rejection and compare-before-write races.
Cloud CI contains synthetic data only and no production Secrets.

Passing these checks is not production state-release acceptance. After an explicit
future merge/validated promotion decision, obtain separate Preview approval, run
the same latest signed record in cloud Preview, independently confirm write0, then seek
state-release approval. Preserve a separate decision for catch-up Apply and CORE.
Original failure HTTP status remains historically unavailable; none is inferred
from a successful current Preview or this proposal.
