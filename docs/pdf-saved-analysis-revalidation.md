# Saved PDF analysis policy revisions

The old daily runner returned saved analysis immediately, including after a
parser correction. Its window scheduler also bypassed analysis for every saved
page. Retrying the run therefore reproduced old hard reread errors indefinitely.

The existing Page registry now retains one bounded policy revision beside the
immutable original Units. Only old, automatically normal, fully observed saved
pages with `reread_item_structure_changed`, or the old producer's specific blank
gross-total failure with no other hard error, qualify. The latter required the
item amounts to equal the gross total before allowing prefill, so a legitimate
external-tax receipt could remain blank even after arithmetic handling improved.
It must have the exact `field_validation_failed` amount reason and a net/gross
gap; an explicit amount disagreement is not reopened by this condition. The last
saved total and an inferred tax rate never supply missing evidence. The existing
fresh independent pair, normalization and every item/tax/discount/quantity gate
must succeed. Old inputs, totals and errors stay unchanged. New initial results record
their parser policy; genuine disagreement under the current policy does not
trigger an endless new analysis loop. Historical unanswered initial calls and
medical, payroll, privacy holds and native financial intents remain fenced.

The existing renderer, exact-payload privacy gates, two-reading model adapter,
local normalization, item corroboration and financial validator are reused.
Each wire call first saves its reservation with the existing strong CAS store.
Returned typed readings survive interruption. One cached reading needs one more
call; two need none. Unanswered sends never retry. Explicit returned 429/503 and
schema failures use bounded durable backoff. Each execution allows at most four
wire attempts, and total durable calls never reset. Returned 429/503s remain due
after their deadline even after four historical failures; they do not become a
permanent human-review hold. Historical budget reviews reopen only for those
proved HTTP failures after at least six hours, with their readings and counters
preserved. Schema-failure retries retain their existing four-attempt bound. The
existing circuit breaker also counts revision API backoffs.

A complete revision retains the normalized item records, manifest, predecessor
digests and exact reading-pair binding. Validated final evidence atomically
replaces the typed reading checkpoint. A reading and the result each have a
512 KiB limit. Before sending, both possible durable postimages (the reading
pair and the compacted result) must separately fit within the existing 4 MiB
registry limit. Mutually exclusive payloads are not added together. No size
limit is increased, and the final-result reservation remains mandatory.

A corroborated whole-page singleton maps to its existing native Unit. Multiple
receipts require the same count and a unique date, width-normalized merchant,
amount and spatial correspondence for every old Unit. Changed or ambiguous
inventory remains unresolved and cannot authorize posting or source completion.
No UUID, item ID, old hard error, human input or historical proof is overwritten.

Scheduling, inbox admission, candidate inspection and both automatic writer
entries use the same current evidence evaluator. Source identity, complete
privacy inventory, untouched user inputs, current categories, all ordinary
amount/item/quantity/tax/discount/settlement gates, duplicate checks, durable
owner intent and exact ledger readback still apply. The existing registry
digest in that intent binds the revision through posting. Evidence alone
grants no AI, posting or human-confirmation authority.

This extends existing persisted analysis and independent financial retry stages;
it introduces no queue service, scheduler, authentication scope or new writer.
Synthetic tests cover adapter execution, first-reading reuse after 503,
unanswered delivery, four-attempt bounds, preservation, time admission, dry-run,
same-UUID posting, exact readback and replay. Production acceptance, real API
costs and elapsed-time comparisons require the separate established deployment
and the original-level cohort audit; synthetic success is not that acceptance.
