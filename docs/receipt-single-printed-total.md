# Ordinary receipts with one printed total

The existing fiscal parser required a separate `総合計` or `税込金額合計`
label even when a receipt printed its net subtotal, tax and a single `合計`.
Support the latter format without deriving tax from the receipt difference.

The fallback requires one complete monetary total line, an explicit net
subtotal and explicit tax, with exact arithmetic. Counts and partial labels do
not supply a total. Duplicate, malformed or conflicting dedicated gross labels
cannot fall through to this path. Included tax, ambiguous discount positions,
missing tax and inconsistent amounts remain held. Explicit voucher-discount
decisions retain their previous separate-subtotal requirements. Full-document
voucher policy still runs independently after local fiscal extraction.

In the two-reading AI normalization path only, an existing external-tax row may
follow the independently corroborated category of all positive products. This
requires printed fiscal evidence validated against both readings, identical
item shapes and quantities, one valid product category across both readings,
and adequate confidence. Ambiguous categories, different items or quantities,
and unrecognized tax names keep the old result. The derived tax category carries
a printed-evidence digest in its note. Amounts, quantities and product fields
remain unchanged, and raw input objects are never modified. Existing manual
input/tax-append callers keep their explicit tax category.

This normalization grants no posting authority and does not update saved Units,
frozen input, registration or accounting history. Existing historical candidates
need a separately verified result-adoption path; rerunning their unchanged
saved-item evaluator does not automatically apply this parser policy. Do not
reconstruct provider responses or invent confidence values from partial saved
evidence. Current source, quantity, duplicate and financial checks still apply.
