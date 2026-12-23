# Complete generated receipt controls while keeping STOP

The owner-approved capacity maintenance can finish dropdowns, generated formulas
and warning masks without authorizing registration, AI, or accounting. The old
completion path also clears Script STOP and resumes its receiver; those effects
are outside this maintenance approval.

Select `review_capacity_derived_steps_keep_stopped` (initial approval) or
`review_capacity_derived_steps_keep_stopped_reconcile` (fresh continuation) in the
existing owner configuration. These selectors accept the existing typed approval
and exact Root/UI bindings, are exclusive with the original derived selectors,
and run through the existing hosted owner and production concurrency. The Script
sources and deployment remain unchanged.

Each window still admits at most eight new deltas and 900 seconds; each delta
retains the 4,096-cell and 1 MiB bounds. Pending deliveries require independent
positive reconciliation and fresh bindings. No failed intent is resent.

The stop-preserving path requires registration/backend OFF and Script STOP ON,
including during final full-grid verification. It leaves the operation at
`verified` with its complete readback and the existing derived journal intact.
This means generated controls are complete, **not** that the receiver lifecycle
or receipt processing Goal is complete. A fresh continuation at that verified
state only rechecks the target and fences; it writes no additional history and
never calls `capacity_finish` or `capacity_resume`. Resumption requires separate
explicit approval through the existing lifecycle path.

Synthetic tests exercise real Script fixtures, bounded continuations, preserved
inputs/UUIDs and failed journals, lost replies, read-only repeat observations,
receiver fence checks and zero AI/financial calls. Actual Google readback and
fixed-original acceptance must be reported separately.
