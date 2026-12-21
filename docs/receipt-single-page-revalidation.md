# Single-page geometry and accounting revalidation

The ordinary single-receipt page adapter previously required balanced item
arithmetic before normalizing unstable receipt geometry to the whole page.
Exact local unit OCR and the printed external-tax normalizer run later. A
receipt missing its explicit external-tax row could therefore fail geometry
before reaching the component able to validate that tax.

For two independent readings agreeing on one complete standalone purchase,
date, merchant and positive total, permit item arithmetic disagreement to reach
the existing accounting validator. Keep other invalid fields, multiple receipts,
continuation/mixed-page flags and frozen manifests on their old path. Geometry
normalization adds no accounting authority. Tax still requires printed net,
gross and tax evidence; a difference alone adds nothing. Every item and every
independent quantity/amount disagreement remains subject to validation.

Preserve independently corroborated tax/discount categories instead of blanking
them solely because the row is an adjustment. The existing allocation validator
still holds mixed-category global adjustments and product-target conflicts.

Increment the segmentation policy to version 3. Only explicitly returned old
spatial rejections can receive its one new evaluation, retaining all earlier
outcomes. The finite history bound is four, allowing that evaluation after three
older outcomes. Missing/ambiguous rejection evidence, UNKNOWN delivery, saved
Units and future retry deadlines do not acquire a new AI attempt. A version-3
rejection cannot loop on the same policy.

Synthetic validation covers new external-tax receipts through dry-run, the
existing writer/readback and idempotent replay, plus unprinted/conflicting or
included tax, mixed allocation, actual item disagreement and legacy history.
