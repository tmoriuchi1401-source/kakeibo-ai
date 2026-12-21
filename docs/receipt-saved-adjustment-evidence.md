# Reuse categories retained by the old annotator

The previous annotator set `category_agrees` after independently matching each
reading's name, quantity, amount, current category and confidence threshold. It
then blanked the category for every tax/discount item, even when that proof was
positive. The newer annotator fixes new analyses; saved records still contain
the historical blank.

Automatic evaluation now uses a separate in-memory view for this exact case.
It requires the positive stored category result, two complete samples, exact
positional name/quantity/amount correspondence and membership in the current
category master. Quantity omission/disagreement, invalid numeric types, missing
or conflicting samples and existing nonempty categories cannot be repaired by
this view. Confidence numbers are not reconstructed or invented.

The stored record, digest, item IDs, original manifest, UI defaults and request
UUID remain unchanged. A derived view runs through the existing arithmetic,
tax/discount target/allocation, settlement, structural and duplicate checks.
Mixed-category tax allocation and conflicting adjustment categories remain held.
Amounts, quantities, targets and category definitions are never inferred.

The normal saved-candidate lane still checks unchanged actual owner inputs,
current source/privacy, native ownership and every financial/readback guard.
Human registrations continue to validate their frozen original input. This
view is not a human approval or a way to reopen UNKNOWN requests.
