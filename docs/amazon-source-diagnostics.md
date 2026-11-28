# Amazon source failure diagnostics

Amazon CLI failures now carry bounded source phase, allowlisted exception class,
HTTP status (including chained HTTP exceptions), retry classification and external
write entry status through the existing parent report. Exception text, HTTP body,
headers, URLs, credentials, IDs and traceback are never forwarded. Malformed child
output and child timeout conservatively report unknown effects during Apply.

`read_retry_candidate` describes a transient read failure only. It does not permit
an Apply retry, release pending, change authority, or advance a checkpoint. An
entered projection/financial write stays `attempted_unconfirmed`, even when the
call returned: diagnostics do not replace exact independent readback. The effect
field describes child business writes; parent/native reservations already made
outside the child remain governed by the existing durable-state gates. Legacy
failure counters are not proof that no write was attempted.

The observer delegates the same projection writes and existing `append_raw`
calls, once, with unchanged arguments. It adds no retry, state transition, writer,
authority, workflow or schedule. Other sources keep their existing reports.
The shared parent files participate in the existing reviewed bank-code hash.
This diagnostic-only version adds one exact reviewed hash; every prior hash and
all bank evidence/content checks remain required. No wildcard or guard bypass is added.

For the stopped fifth catch-up window, old source stdout/stderr were deliberately
captured only in memory and replaced with `source_command_failed`. No artifact
retains the original exception. This change cannot retrospectively identify its
HTTP status or distinguish a transient transport/auth/API failure from another
child exception. A successful current readonly probe is not proof of the original
failure cause or proof that write credentials remain usable.

Recovery still requires independent accounting/document readback and explicit
operator approval before the existing `DurableState.release_after_reconciliation`
and `ProductionLedger.release_after_reconciliation('amazon', ...)` APIs. These
preserve the old checkpoint and history. Normal restore/begin continue rejecting
pending state. An operator may exercise these APIs on memory-only transports and
run the existing dry runner on a disposable local state copy with GET-only Google
clients; this is a maintenance Preview, not production recovery or cloud Apply.
No deployment, release, re-dispatch or schedule activation is authorized by this PR.
