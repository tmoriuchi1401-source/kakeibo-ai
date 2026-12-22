# Returned receipt response rejection

A completed `response_schema` rejection has a returned-response record. It is
different from an unanswered `analysis_started` reservation. Previously, an old
rejection remained in `analysis_review` permanently after a parser/prompt update:
the versioned re-evaluation path covered only specific spatial rejections.

Policy 2 permits one current-policy analysis when the latest old rejection has
positive call/response counts, or the existing strict historical reconciliation
provenance. It requires no saved analysis, owned Units or pending reading, a due
retry time and room within the existing four-entry history bound. A current
returned schema failure is tagged with policy 2 and is held rather than looped.
Historical records stay unchanged; unanswered reservations and their whole-source
guards stay closed. This does not grant posting authority.

The wire adapter now applies the existing downstream text/item bounds at their
individual fields. Oversize responses produce a precise safe field path instead
of only a containing-receipt validation error. No response is truncated. The
prompt states the text bounds and nonempty ordered box geometry. Quantity remains
nullable; historical persisted defaults are unchanged. Google documents string
length constraints as unenforced in its generation grammar, so application
validation remains mandatory; those keywords are omitted from that grammar.
See [structured output documentation](https://aistudio.google.com/docs/structured-output).

Synthetic tests cover field boundaries, preserved amounts, returned-failure
history, saved-result reuse, ordinary posting once and replay without another
posting or analysis, plus UNKNOWN/owned/pending/future/exhausted rejection.
An offline comparison of retained production records can establish selector
eligibility, but cannot establish successful fresh analysis or bookkeeping.
Historical generic validation errors do not reveal which field caused them;
that distinction requires the next positively returned response.

The updated prompt/schema identity deliberately differs. Existing returned
reading checkpoints must match their request identity; this change does not
rewrite a checkpoint or convert an unanswered reading into a returned one.
Deployment and real-data acceptance remain separate from these tests.
