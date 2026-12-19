# Card history proofs within the existing read budget

Before executing the approved recovery, the operator found that ten new money
reviews each invoke the full guard before their separate protected save. With
the accumulated fixed failure/coverage proofs, 18 conservative full history
epochs would issue 2,124 GETs. The ordinary GITHUB_TOKEN limit is 1,000 requests
per hour per repository. No financial trial or review reservation was dispatched
to discover the limit.

The existing history guard and every proof validator still run in every epoch.
An incremental run now shares a GET-only, process-local proof reader. It reuses
only two immutable document kinds:

* A file addressed by an exact 40-character Git commit, including the existing
  fixed workflow blob checks.
* A completed attempt-one job listing, keyed by its route and the digest of the
  ENTIRE freshly observed run JSON. Another attempt, status, conclusion, SHA,
  actor, timestamp or any other run field invalidates that job document.

Each history epoch clears run observations and fetches the complete current
card workflow inventory before the existing proofs. The unchanged guard then
fetches and validates the inventory again. Both passes are live, paginated and
bounded. Missing entries, new failures, duplicate/incomplete pages and reruns
still fail before the effect. A later inventory page-one observation drops its
previous listed executions, including entries that are now another attempt.

A full current listing supplies run metadata used by the proof checks. Runs
outside that listing still receive fresh direct run GETs. An incomplete listing
row does not substitute for the full run endpoint. Current main, current run,
active-run inventory, flags, Google native/parent, accounting, money, source,
authority, HMAC and expiry checks are never carried across epochs or cached by
this reader. The underlying API adapter is unchanged and has no mutation method.

The job reuse relies on GitHub's completed-attempt identity: a rerun is another
attempt, not an edit of the completed attempt's existing job execution. The fresh
run observation and the final fresh workflow inventory must still match the
existing fixed expected identity. This is not acceptance of arbitrary old
failures, a cached authority grant or permission to skip an existing validator.

Private GET capture followed by frozen-response measurement revalidated the real
native proofs over 18 epochs. History backing reads were 181 (62 initial, then
7 per epoch). Adding 180 uncached dynamic reads and 100 entry/other-read allowance
gives 461. This measures the read contract; it is not a claim of hosted financial
completion or a guarantee about unrelated service failures. No private response,
source identity, accounting payload or credential is committed.

The cache is bounded to 256 proof documents, exists only in this run's memory,
and adds no persistent store, retry, sleep, credential, authority, workflow,
financial writer or checkpoint update. When a document cannot qualify for reuse,
it is read through the existing GET adapter. HTTP or proof failure still stops.
Every old UNKNOWN/permanent fence and the exact no-write exceptions remain.

Validation covers live-route freshness, changed execution fields, absent fresh
identity, changed inventories in one epoch, another attempt, missing/new failed
history, copy isolation, no mutation surface and stdlib-only authentication.
Existing daily, incremental, saved recovery, fixed no-write and catch-up suites
also pass. Normal three-job PR and main CI remain required before activation.
