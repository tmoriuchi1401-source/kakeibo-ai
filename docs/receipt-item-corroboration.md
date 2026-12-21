# Receipt item corroboration

An ordinary receipt could retain `reread_item_structure_changed` when two
independent reads differed only in full-width/half-width presentation. Draft
validation used exact names while item annotation already used a normalized
mapping. A saved structural issue then survived every retry, even with an
unchanged complete item list. A matching total does not establish completeness.

Use width-only Unicode decomposition and canonical composition for the shape
comparison. Preserve symbols, whitespace, item order, count, individual amounts
and explicit/unknown quantities. Do not fuzzy-match names, infer quantity, merge
duplicate products, strip tax/discount markers or use general compatibility
folding (for example circled digits and unit symbols remain different).

New drafts use that comparison before category corroboration. Retained records
can revalidate the single item-reread issue only when every original item has
at least two stored agreeing samples. Recompute agreement from samples, without
trusting cached flags. Do not rewrite candidate/item IDs, evidence, legacy
issues, frozen inputs or requests. Replay, settlement, actual item changes,
missing amount/category and bound-human-edit requirements remain enforced by
both native and plan validators. Existing review ownership still prevents
automatic posting of a case just because it now validates.

The existing Google page registry already separates saved analysis from financial
intent/readback. This change reuses it and introduces no queue, external API,
AI replay, writer or deployment setting. Native and plan validators share a
small pure comparison module; both paths are checked for identical outcomes.

Validation includes newly scanned synthetic width variants through dry-run,
the existing writer, exact readback and idempotent replay, plus zero-difference
negative cases for item value/quantity/name/order/evidence and settlement/replay
gates. Production adoption and retained case completion require their separate
operational evidence; successful validation alone is not completion.
