# Saved normal candidates and review ownership

A saved PDF Unit can become independently ready after validator improvements
while its original native review request remains a draft. Excluding every
UI-owned Unit makes that ordinary receipt permanently require a human click.
Treating a machine click as human registration would also misstate its authority.

Reuse the existing owner, page registry, scheduler, ScriptLock, request table,
native intent, duplicate planner, financial writer and independent readback.
No new queue service, storage resource, authentication system or writer is added.

An automatic candidate must retain its original case/Unit/item identities and
UUID, have exactly one native draft owner and pass the current item validator
without human confirmation. Every source/privacy, category, item, quantity, tax,
discount and duplicate condition still applies. Legacy projected input and
existing confirmations are excluded from this lane, rather than reinterpreted.

The existing owner RPC observes all current cells under ScriptLock and rejects
every departure from the generated default, including a memo, payment change,
checkbox selection or a formula with the same effective value. Computed totals,
result display and item count are not treated as approval evidence. The later
claim repeats this comparison, so an edit after observation prevents the claim.
An unchanged Sheet is evidence about input only, never financial authority.

## Explicit automatic provenance

`receipt-review-automatic-v1` freezes unchanged inputs. It has no human approval
method. Forty-slot snapshots keep their original form when the display expands.
The same request table records its processing/result under the original UUID;
human registration is never manufactured or replayed.

`receipt-normal-candidate-intent-v1` has a separate `automatic` phase in the
native owner. Its cursor is:

```text
prepared (pure plan)
  -> claim_started (durable owner fence before Script)
  -> claimed (same-UUID request row, no human registration)
  -> writer_started (existing native claim / ScopedWriter)
  -> publishing (exact independent seven-table readback)
  -> complete (same-case result readback)
```

Fresh source/security, private production parent, receiver binding, categories,
registry preimage and ledger preimage are checked again before writes. The
existing purchase matcher may link one uniquely owned purchase with two metadata
rows and zero additional expense. Amount/payment labels alone cannot resolve an
ambiguous or unowned purchase. The existing writer and seven-table comparison
verify both modes; the candidate and original input history stay unchanged.

No append is retried after uncertain delivery. An uncertain last append can be
completed by exact seven-table readback and native completion metadata, without
repeating accounting. Not-written/partial outcomes retain their existing fences.
A lost Script claim response retains its existing STOP. No age-based reset,
automatic registration, new UUID or original move is used for recovery.

The fair scheduler admits ready native drafts as hints, then performs live checks.
It checks the remaining execution budget again before any durable automatic claim.
AI results are reused: candidate observation and completion consume zero AI calls.
Cell-size limits are checked before claiming; content is never truncated.

## Verification and rollout

Synthetic tests exercise real Script owner RPC, edits between observation/claim,
same-value formulas, native intent validation, dry-run, the existing materializer,
duplicate/ambiguous ownership, existing-purchase linking, idempotence, partial
writes and exact readback recovery. Existing registered/manual paths must pass
their regressions separately. These tests are not actual receipt completion.

Deployment uses the established main/validated and existing owner-only Script
procedure, preserving scopes, triggers, family manual entry and all settings.
Before actual processing, independently capture originals, current inputs,
native state and all seven accounting tables, validate the real dry-run plans,
and compare the actual result/readback by original ID. Measure live time/API
attempts separately from synthetic CPU time. The 100-slot tab migration still
requires its complete backup, same-tab migration and independent restoration
guards; this completion lane does not perform that migration.
