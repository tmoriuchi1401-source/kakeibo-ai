# Unknown quantity at the external PDF parser

The historical receipt model supplies a default quantity of one. Using that
default for a newly received AI response fabricates a quantity when the field
is omitted, which can produce a false `1` versus `null` reread disagreement.

Use a wire-only item model whose omitted quantity remains `null`. Explicit
quantities and line amounts are unchanged. Tell the model to extract printed
counts/weights, distinguish department/tax prefixes and leave an unprinted or
unreadable quantity unknown. This instruction is not verification: differing
explicit and unknown quantities still fail existing corroboration.

Historical models, saved readings, defaults and frozen snapshots remain intact.
The wire adapter adds no request, retry or writer. This change does not prove
that a historical `1` was omitted; the old response would be needed for that.
