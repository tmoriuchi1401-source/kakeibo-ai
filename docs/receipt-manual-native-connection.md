# Manual review and the existing native writer

`NativeReceiptWriter.prepare_manual(entry, snapshot)` prepares a financial plan
from the existing frozen, native-purpose manual request. It reuses the manual
item/category/privacy/tax/duplicate validator and `ReceiptConfirmation` planner.
It does not recover historical AI output or replace its evidence. Corrected
date, merchant and item values come from the separately bound owner snapshot.

The resulting plan uses the existing legacy update/append writer and exact
ledger reconciliation. Receipt/import headers can be updated; item expenses
can be appended. Existing expense rows, old judgments and unrelated values
and formulas remain protected. An explicitly verified existing payment uses
the existing linked plan: no extra expense and no change to its amount/category.

Apply requires the existing production parent's current private receipt attempt
and the caller's exact durable intent. Before effects, the writer recreates the
manual plan from the original entry/snapshot and fresh native accounting data.
It repeats authority/intent/review checks before every scoped update or append.
Partial outcomes stop; a second invocation cannot fill missing rows. A lost
final response can succeed only through exact full-plan readback.

This is an adapter development change, **not a financial activation**. The
production factory still fixes `native_apply=False`; the installed review-only
plan and `ReviewOnlyReceiptAuthority` still forbid financial apply. No Script,
UI, credential, workflow, source action or production state changes here.
Synthetic tests exercise the existing writer, normal/medical manual input,
tax/discount items, same-payment linking, authority/input/category/native
changes, partial delivery and final-response loss.

Remaining connection work must preserve one registration and its UUID/history.
Already validated zero-write requests must not be re-claimed or resent to turn
them into financial authority. The same owner must persist a separately
authorized financial intent, independently revalidate the frozen input and
source ownership, publish an unknown-count writing marker before finance, and
publish completion only after exact readback. Existing financial approval and
main/deployment gates remain required. Adapter tests alone do not demonstrate
that production owner/result connection, real posting or iPhone acceptance.
