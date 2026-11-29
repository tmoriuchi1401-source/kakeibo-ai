# Fixed scheduled card failure reconciliation

The first enabled scheduled card run, `46239248842`, failed before reservation
under main `e833638a6f2de266fb78f4755d88877ee14b7eac`. Its immutable identity is
job `141272094326`, attempt 1, event `schedule`, created
`2026-11-29T07:42:50Z`. The Apply job executed and failed; this is not a skipped
job or a successful financial completion.

## Independent no-write evidence

The owner's retained GET observations completed at `07:40:39Z` and `07:48:34Z`,
bracketing the job (`07:42:53Z`–`07:44:32Z`), have identical four-state payloads
and metadata, complete financial values/formulas and protected documents.
Card native143 remained ready at checkpoint `2026-11-26T21:43:48+09:00`;
parent1450 remained ready. The private source observations and original log
are retained separately; transaction data and credentials are not committed.

The fixed public diagnostic is `entry_start / guard_rejected /
repair_failed_closed`, HTTP status null. Financial processing was `not_reached`;
native/parent reservation, checkpoint and parent completion were `not_started`.
The independently observed delta was financial write 0, native write 0 and
parent write 0. Public evidence hashes are pinned in
`app/aupay_card_scheduled_no_write.py`.

The saved parent had Amazon `catch_up_pending=1`.
`amazon_completion()` deterministically rejects it with
`amazon_catchup_pending`; the diagnostic allowlist maps that code to
`repair_failed_closed`. Both direct invocation and the actual `observe()` path
reproduce the original diagnostic. The original log does not identify the
first failed guard, so a transient earlier refusal cannot be excluded.

## Narrow existing recovery path

The existing fixed no-write history proof is extended for this exact attempt.
No new workflow, Secret, transport, runtime recovery command or state archive
is introduced. The run remains failed and can never be resent. Precredential
checks may defer protected proof; they cannot authorize an effect.

At runtime, this proof requires the exact audited card/native object, retained
checkpoint anchor and unrelated parent sources. Amazon and bank fields and
parent generation are omitted from that immutable projection because their
normal independent progress is not evidence of a card write. All sources must
still be ready; the existing Amazon-completion and source guards remain active.
Before the first reservation, complete financial values/formulas and all five
protected documents must still match the independently audited hashes. Changed
finance/documents require a new review, rather than a blanket allowance.

Once the first **new** card execution has independently succeeded, daily reuse
requires its existing completion certificate, the retained old anchor, exact
checkpoint-before linkage, execution after the failed run, and an independent
GitHub GET confirming the successful execution identity. An arbitrary later
business checkpoint is insufficient. All older no-write/UNKNOWN/archive/alias
proofs and the writer's checks remain mandatory.

Amazon catch-up completed with native170/parent1460 and
`catch_up_pending=0`; existing older no-write proofs still passed. The new
card-only projection is identical before and after that normal progress.

## Approval and validation boundary

This PR prepares recognition of independently reconciled history. It does not
merge itself, promote validated, dispatch Apply, change Google state, or enable
CORE. Existing production main continues to refuse the failed dispatch until
the PR has been separately reviewed and deployed. Hosted synthetic CI has no
production credentials. Operator readonly validation is not a production
execution identity, manifest, capability or posting grant.

The first future Apply must repeat current authority/key, source/amount,
financial/protection, main/validated, exclusive-owner and exact readback guards.
The current plan and execution end can advance; reported candidate totals are
not a standing approval. An ambiguous response, changed proof, pending state,
unknown failure or retry remains a stop with no resend or rollback.
