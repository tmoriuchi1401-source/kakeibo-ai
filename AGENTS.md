# Codex working guidance (KakeiboAI)

## Mandatory system architecture

Read [docs/architecture-contract.md](docs/architecture-contract.md) before planning
or changing execution paths. A01–A15 apply globally and take precedence over
historical subsystem plans. Preserve STOP/UNKNOWN/permanent fences. The fixed
card repair approval does not activate receipt connection or any schedule.

## Manual entry preservation (2026-12-04 owner requirement)

Keep the existing manual-entry system, including the wife's authenticated use,
entry, cancellation, stable UUIDs, ledger writer and history. Its current family
identity/backend Scripts, deployments, required settings, workflow and intake
sheet are protected from asset cleanup. Revoking an exposed credential does not
authorize retiring the feature. See `docs/manual-entry.md` for the PAT-free
replacement and separate production/activation approval. Do not resend historical
dispatching, failed, running or unknown requests during a transport migration.

## Receipt/PDF review and iPhone UI work

Before planning or changing the receipt-review, medical manual-entry, PDF page/grouping, unified review, authentication/confirmation UI, or related Cloud deployment path:

1. **Read `docs/iphone-receipt-review-mvp-spec.md` in full.** Treat it as the persistent user-approved product direction, *not* as approval for deployment or financial writes.
2. Optimize for a usable, low-maintenance **iPhone review flow**, not for building Cloud infrastructure. Google Sheets app (method A) is now adopted for the synthetic review UI based on user iPhone evaluation. Preserve its confirmed design in section 10 of the spec; do not restart method selection or switch to Apps Script / Cloud Run without prior user approval.
3. Preserve native purpose boundaries, source/page/Unit identity, medical privacy restrictions, verified owner/session/CSRF, duplicate/replay/fail-closed authority and existing writer. Do not replace them with UI-level checks.
4. Treat PR #123/#124 as **Draft**; do not merge, publish, enable production write, migrate legacy holds, or deploy Cloud resources without explicit separate approval.
5. Report what is actual production behavior versus synthetic/CI-only evidence. Do not claim iPhone Safari completion without device testing.

This guidance is scoped to receipt/PDF review and its UI/deployment. Other KakeiboAI subsystems keep their own requirements. If the referenced spec is missing, ask for it; do not substitute guesses.

## Confirmed iPhone UI contract (2026-12-02 owner amendment)

- **Always read `docs/iphone-receipt-review-mvp-spec.md`, including section 10 (「iPhone UI確定仕様」), before resuming any receipt/PDF review development.** It is the persistent source of the user-approved UI decisions.
- Keep one 「確認」 tab integrating general, medical, PDF and held cases: **one column per case**, labels in A and cases from B, fields/products vertically. Freeze A and the top case identity rows. Same-case operations use vertical scrolling; horizontal scrolling changes cases. Do not return to stacked case blocks or permanent parallel UIs. The owner approved implementation/verification on 2026-12-02; see spec 10.9.
- Keep common actions and medical/PDF/correction/reconciliation fields above products 01–100 (owner approval 2026-12-21; spec 10.14). Use the single capacity in `receipt_review_layout.py` and its checked generated Script manifest. Preserve deployed 40-slot bindings and frozen eight/40-slot inputs until evidence-bound migration. Over-capacity cases are held without omission, aggregation or partial posting.
- Preserve original links, draft values, intermediate notes, validations and holds. Device acceptance includes search, original round trips, held-case display, input retention and reduced zoom retained after app restart. Do not restore internal full-URL navigation that opens Safari.
- Any future change to the confirmed UI needs a stated reason and impact scope, including input preservation and validation, and **explicit user approval before implementation**.
- Historical device acceptance covers the former row UI, not the new column layout. New device/native Google acceptance remains required. Sheet editing or changing status must never by itself execute posting. Never use row/column numbers as durable identity; independently validate case ID, source ID/hash/version, item IDs, UUID, purpose and frozen snapshot downstream. Preserve old eight-slot snapshots verbatim; the presentation adapter is not permission to remint IDs or registrations.
- Keep H301 LEGACY_UNMAPPED_HOLD display-only and G103 held with existing inputs. Sorting/insertion/deletion/regeneration/concurrency must not transfer inputs to another case. Cell protections are not a safety boundary; owners can bypass them.
- Do not resume Cloud work or edit production or approved validation workbooks. New Drive resources require advance approval. PR #123/#124 stay Draft and unmerged. The Phase 1 Markdown-only PR may merge after clean diff/CI under the 2026-10-17 user instruction; Phase 2–3 processing changes stay on an independent branch and require separate approval for main merge or activation. No real posting, source move, AI sending or real authority update.
- Before a separately approved UI cutover, retain a complete restorable snapshot of the existing tab and prove its logical inputs, results, catalog and request history. Restore must stop over new drafts/registrations or extra items that the old UI cannot represent. The 2026-12-02 UI approval does not grant main merge, deployment, real migration, financial write or deletion.
