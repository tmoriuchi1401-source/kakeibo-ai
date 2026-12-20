# Defer unchanged incomplete receipt Units before financial preparation

The first two PR314 production runs saved two and one new page analyses and
passed independent accounting/original/input/history readback. They made no
financial writes. Their timing sessions reached the 2,000-row execution cap;
the second observed at least 776 `drive_read` wrapper calls at Unit level.
Those observations are lower bounds, not complete wire/API totals or proof of
production savings. A validation hold should not repeatedly enter financial
preparation only to return the same missing-amount or structure result.

In the normal all-inbox hosted path, use the existing item validator to identify
an incomplete, untouched, automatically normal Unit. Reload the exact current
Unit and defer financial preparation only when it is unchanged and still has
no intent, readback, posting authority, legacy posting, confirmation journal or projected
input. This observation grants no authority. Changed Units fall through to the
existing fresh safeguards. Ready Units keep the full original/source, privacy,
Root/owner, duplicate, reservation, writer and exact-readback path. The existing
exception projection still independently checks current source, ownership,
privacy and frozen candidate before staging a case. No AI, claim, financial
write, original operation, permission, timeout or retry policy is added.

In the same local synthetic case (one structure hold and two normal originals),
registry reads change from 32 to 31 on the first run and 8 to 7 on replay.
The held candidate's normal-post preparation changes from one to zero in both
runs; authority/original rechecks change from 16 to 14 initially and 2 to zero
on replay. The two ready originals still post and read back exactly, replay
appends zero new rows, and the held page remains exact. These are local reader
and guard invocation counts, not production API totals. Every actual financial
operation still performs its previous independent checks.

Regression coverage includes an actual new lost-response intent after an old
hold observation, retained posting/review ownership, ready candidates, multiple
originals, replay, medical/privacy boundaries, late completion and finite retry.
Production evaluation follows PR/main CI, protected-state comparison and the
existing hosted receipt path; it does not alter au PAY, scheduling, UI layout,
authentication, category policy or the permitted unclassified fallback.
