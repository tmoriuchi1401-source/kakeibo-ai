# Fixed card guard failure during the review-parent incident

Run `46977531740`, job `143809126848`, was the first scheduled attempt at
`2d5003e`, created `2026-12-02T21:44:11Z`. Its release/identity guard and pinned
dependency installation succeeded. The Apply step stopped with the existing
value-free diagnostic: `entry_start`, `guard_rejected`, `repair_failed_closed`;
financial `not_reached`, native/parent reservation, checkpoint and parent
completion all `not_started`. No reservation evidence was emitted.

The individual initial guard exception was not retained by the old diagnostic.
The parent was then blocked by `review_apply`; this is consistent with the
card's `parent_pending` gate, but is not claimed as the exact initial exception.
`parent_pending` and `previous_dispatch_no_retry` are now admitted as exact
diagnostic literals. Arbitrary exception messages remain suppressed.

Independent observations establish that the card native file was last modified
before this attempt; its checkpoint and permanent fences still validate. The
parent card source is identical to the preserved pre-failure parent. Financial
seven-table values/formulas/metadata equal their pre-failure evidence, including
the already-accounted ordinary import and legacy result-cell changes. No Apply,
retry, rollback, native release or card-state repair was performed to establish
these facts. The failed run and all original history retain their conclusions.

The existing scheduled no-write proof module now recognizes this single exact
execution/job/step identity. Runtime additionally requires the pinned card
native payload, parent card digest and existing successful coverage anchor, and
all parent sources ready. The regular checkpoint, lease, journal, UNKNOWN,
authority, live-main, financial plan and exact-readback guards still execute.
Other failed attempts remain unrecognized. The failed run itself cannot be used
as the current execution.

Unrelated source progress does not invalidate the historical finding that this
attempt had no effects. It is not a permanent freeze of all current accounting
tables or unrelated parent counters. Before the first successor, card native
and parent-card bytes stay pinned. After its checkpoint advances, the existing
authenticated successful-coverage chain must contain exactly one completed
successor starting from the pinned checkpoint, executed after the failed run.
No checkpoint value or wall clock alone supplies that proof.

This reuses the earlier fixed scheduled no-write proof contract. It adds no
operator, store, credential, receipt issuer, workflow or writer. Its immutable
private audit references are retained outside Git; only run metadata and hashes
are in code. The bank code-contract paths are unchanged.

**Separate production approval is required.** Development and synthetic/live
read-only eligibility checks are not production activation. Main merge and SHA
promotion would let the existing approved card schedule progress past this
fixed history entry, subject to every existing authority and financial guard.
They do not authorize a manual card Apply, resending the old run, new financial
scope, changing schedule flags or clearing any permanent fence. Actual scheduled
success, source coverage/backlog and protected-history readback remain separate
acceptance evidence.
