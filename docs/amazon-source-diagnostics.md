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

## Existing-grant Cloud authentication diagnosis

The December 4 scheduled failure left both parent and native Amazon reservations
pending before child business writes. Its bounded `clients / OtherError` report
does not identify the original exception. Independent envelope/revision and
accounting readback are still required; zero business writes do not authorize a
release or another Apply.

The existing `amazon-pending-recovery.yml` adds an owner-only
`auth` mode (`GMAIL_AUTH_READONLY`, no recovery record/capsule). It uses the same
validated main, first attempt and production concurrency. Only this mutually
exclusive step receives the existing Gmail grant; recovery steps never receive
it. The diagnostic uses the existing exact `gmail.readonly` credential parser
and permits at most one refresh request to the official Google OAuth endpoint.
It has no mail, Sheets, Drive, durable-state, writer or original access. No
credential, grant, Secret, file or checkpoint is persisted or replaced.

Output is limited to fixed credential/provider status enums, request/effect
counts and a digest of the public OAuth client ID. Error descriptions, exception
text, tokens and HTTP contents are suppressed. An unsuccessful/unknown response
does not retry. `invalid_grant` alone cannot distinguish expiry, revocation and
other issuer causes; a successful current check cannot prove the old failure's
cause. Local and Cloud grants must not be treated as identical without evidence.

The auth mode can run while the existing CORE flag stays ON because it cannot
enter recovery or a financial path. Previous fixed-run Preview/Release approval,
capsule, CORE-OFF and evidence checks remain unchanged. This addition grants no
release authority for the December 4 pending, credential replacement, OAuth
scope change, financial write or automatic re-dispatch. Production main/SHA
promotion and the auth-only invocation require their own explicit approval.
