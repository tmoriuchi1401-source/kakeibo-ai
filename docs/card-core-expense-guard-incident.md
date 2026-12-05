# Card schedule after a normal CORE expense completion

The December 5 scheduled run `47497148115` reached the protected history guard
and stopped before reservation, Gmail collection or its financial writer.
Its deployed SHA was `b85b37f91b7864de00c34d47cca15768ca9e0b66`.
The precredential guard passed; the runtime diagnostic reported a guard rejection
with no effects started. `no_write_state_changed` was missing from the bounded
diagnostic allowlist, so the original public report did not identify that code.

Independent before/after snapshots preserved the seven accounting tables, the
parent and native states, receipt inputs/history and manual-entry history across
this failed run. A GET-only replay of the deployed guard identified
`verify_guard_state`'s whole-native equality. The protected card-parent image and
checkpoint still matched the earlier fixed proof. All 86 historical native run
rows and every other native table remained intact; one normal CORE completion
had appended a `CARD-EXPENSE` row and advanced only the native generation.

That row's `noop` status means **no checkpoint advancement**, not no accounting
change. The existing CORE expense stage had completed two expenses. Existing
literal-row owner/alias validators and the existing readonly selected-expense
materializer independently confirmed both completions, the exact recorded
contract and zero newly planned expenses. This is not a Gmail/OAuth diagnosis.
The original failed attempt remains failed and is never resent or rewritten.

## Proposed guard

The exact-byte path remains unchanged when the native matches its fixed proof.
At the same checkpoint, a changed native requires a separate positive proof:

* Retain the old native envelope, SQLite schemas, checkpoint, every historical
  table row and audit record in a pinned logical root. Extra or modified old
  data, lease/capability/journal changes and unexplained generations deny it.
* Accept only append-only records from the existing `CARD-EXPENSE` writer with
  the same checkpoint, complete expected fields, preserved owner/alias chains
  and the exact existing expense contract. Status `noop` alone grants nothing.
* Use the existing literal-row validators and readonly materializer against
  current Sheets. Every selected expense must already exist, with zero new
  planned rows. Re-read inputs to reject concurrent changes.
* Preserve the exact protected card-parent check, all-source pending barriers,
  native checkpoint/UNKNOWN/fence guards, independent final readback, normal
  authority and the existing common Actions lock. The later-checkpoint coverage
  path is unchanged.

The check also handles consecutive legitimate CORE expense completions. It
validates physical owners against the final append-only registry rather than
an intermediate registry whose later owners have already changed in Sheets.

The one audited failed run above is recognized by its fixed execution, job and
step identity. Other unproven failures still deny execution. Its own run ID and
all retries remain forbidden. This is recognition of an independently reconciled
past attempt, not a new general failure exemption or pending-release path.

Preview and Apply pass the same enforced readonly database adapter to the guard.
No new workflow, store, identity, PAT, scope, retry, writer or schedule is added.
Future diagnostic reports distinguish the release and native guard stages and
emit only fixed codes; no exception message, credential or transaction is logged.

## Verification and activation

Synthetic regression tests execute the existing CORE writer and durable store
before checking the same-checkpoint gate. They include consecutive completions,
changed historical rows/schema, contract/ownership/amount mismatches, ambiguous
receipts, missing/duplicate expenses and concurrent edits, fixed failure identity
and resend denial. Existing card execution/preview/UNKNOWN regressions also run.

Local verification against the real private native and accounting data used
only readonly ports: the candidate completion proof and full history guard passed,
without Gmail access, dispatch, financial writes or state changes. These private
snapshots are not committed or uploaded to CI. They do not replace Cloud CI or
the separately approved production rollout and real scheduled-run acceptance.

This PR does not merge held PR #244, deploy a Script, change authentication or
permissions, enable manual intake/posting, delete a review column or asset, or
activate a financial canary. Production main/validated promotion needs owner
approval of the final head and successful Cloud CI. Existing scheduled financial
authority/settings remain unchanged; no new manual financial approval is inferred.

The confirmed review UI also received its separately approved warning-only rule
on December 5, with all existing input exceptions and data retained. Warning
protection is not used as accounting authority or a safe column-deletion lock.
