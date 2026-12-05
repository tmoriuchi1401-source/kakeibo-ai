# Fixed Amazon pending recovery design — not activated

The entry contains two closed, independently pinned cases. The default historical
case `46166522669` retains its original contract. The proposed current case
`47197420784` uses the same observer, capsule and two-marker engine; it does not
add another workflow, authentication basis or financial path.
It reuses `DurableState.release_after_reconciliation`,
`ProductionLedger.release_after_reconciliation`, the existing exact-payload
`ReleaseOnlyTransport`, RSA/AES/PSS capsule decoder, GET-only observers and the
`kakeibo-production` concurrency group. There is no ingestion or financial writer,
new service, database, credential, Secret, Variable or local resident process.

## Approved work and execution boundary

PR223 deployment was separately authorized. This new workflow/code is a proposal;
its merge, production Preview dispatch and state release require subsequent owner
decisions. For the historical case, native159 and its original source subtree
were pinned and CORE=false was required. For the current case, native175 and its
different source subtree are pinned and CORE/card/bank=true are retained under the
same common lock. The state-release capability is never inferred from schedule
settings. No release capsule is issued by this change.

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

Release additionally requires explicit `RELEASE_AMAZON_PENDING_<case_run>`, and a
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
| Release: Amazon native | 159→160 for the historical case; 175→176 for the current case; only pending/attempt cleared, all files/checkpoint/history exact |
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

## Current failure and Gmail restoration (2026-12-04)

The fixed current failure is scheduled run `47197420784`, head
`591517a1b98c4562a73ff6dfe6b6d9f9ee064380`, checkpoint
`2026-12-03T01:14:36+09:00`. Independent Drive revision evidence proved that its
native files/checkpoint were unchanged and only the pending envelope advanced.
The anchor also retains the legitimate bank run `47319489254` and parent1504.
Only that native payload and Amazon parent-source subtree are eligible; the
historical case cannot claim this request, and swapping the two bindings stops
before either writer is allocated. All earlier attempts/evidence remain intact.

The owner separately authorized renewal of the existing Gmail-only grant.
Auth-only run `47325721091` passed with the same client and scope and one official
refresh; mail/state/financial calls were zero. The current recovery checks this
fixed owner/main/attempt1 job, its successful auth step and skipped state step,
main ancestry, and the unchanged auth-module blob. This is connection evidence,
not a state-release or financial approval. The state step receives no Gmail or
AI credential and cannot acquire a Sheets writer.

`case_run` is a closed workflow choice. Its ID, private anchor, native generation,
checkpoint and target hashes are pinned in code. The selected entry must match
the signed record before opening Google clients. Auth-only runs and the old
case have disjoint target hashes and do not consume this case; every prior
release/unknown dispatch bearing the current case identity still consumes it.
Old-case history/flags and all signed Preview/TTL/content/readback guards remain.

Operator evidence is finalized and checked inside `kakeibo-production`, then the
native/parent writes and independent reads finish under that same lock. Normal
bank/card activity before lock acquisition is accepted only through the existing
bounded, independently verified audits and a fresh record/Preview. Unknown drift
stops before writes. A normal schedule is not paused merely to keep an old record
current, and the GET/write/GET store is not described as distributed CAS.

Existing iPhone review inputs, original references, catalog/history and the 30
manual-entry rows are independently compared by the operator before and after;
the release engine has no capability to mutate those assets. No UI migration,
new posting, catch-up, original action or deletion is included. CORE/card actual
scheduled success remains a separate completion condition. The first child
`clients / OtherError` remains historically unresolved; later `invalid_grant`
and a successful new grant do not rewrite that old exception.

The existing Gmail project was also observed in OAuth Testing status. Gmail
refresh grants in external Testing normally expire after seven days; renewal
alone is not a permanent operating fix. Publishing status, grant-duration policy
and any further credential exchange remain separate approvals, with the existing
account/client/scope retained. No publishing-setting change is included in this PR.
See [Google refresh-token expiration](https://developers.google.com/identity/protocols/oauth2).

## Retaining the approved evidence changes Drive versions

The owner authorized permanent retention of the two existing pending revisions
before release. Both keepForever updates and independent old-byte readbacks
succeeded. Drive advanced native metadata355→356 and parent2891→2892 while all
four state payloads, checkpoint, accounting values/formulas, documents, ACLs,
inputs and histories stayed byte-identical. The old record correctly stopped
before release; no release dispatch or financial write occurred.

The original anchor/record and successful Preview47336617299 remain unchanged.
One additional, closed full-snapshot anchor is proposed:
`eecc6c86d6dab7e698cf533325170c1bcf80ab7804242b68225e7d71e9e066b0`.
Its derived record is
`03fb07e974a17c6def7999a2b6dd7cdef4334efa430dba99aa1aaa4506761276`.
Independent reconstruction of each previous metadata object by subtracting
exactly one version reproduced the original pinned metadata hash; every other
field and protected-content hash matched. This is evidence for these two
completed operations, not a generic permission to disregard future versions.

Validation still requires the complete reviewed anchor and every fresh metadata
proof. Arbitrary retention snapshots, other metadata changes, new payloads or
another case fail closed. Current pending/native/source hashes and all old-case
and release-history fences stay pinned. A separately approved main promotion
and a new successful Cloud Preview at that main/record are required before the
previously approved single release. The old keepForever requests are not resent.
