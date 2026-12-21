# Distinct native purchases in receipt duplicate checks

The existing amount/date duplicate check held every native payment expense,
even when the purchase was on another day and at another merchant. Its positive
distinct-purchase verifier covered manual and receipt ownership only. Thus an
unrelated card expense could block both a new receipt and a verified connection
to an existing payment.

Native payment expenses now use the existing purchase-owner verifier. A stable
expense ID must match its import ID; exactly one supported payment import and
active expense must agree on target, date, amount, merchant and source/method.
The existing card import-ID rule, refund/transfer exclusions and ambiguous or
already-linked ownership holds apply. No ID-specific whitelist is introduced.

The existing requirement for both another day and another merchant remains.
Same-day purchases, merchant aliases, unknown merchants, missing/duplicate or
inconsistent ownership and matching receipt totals remain held. No duplicate,
UNKNOWN or source fence is released, and no new posting authority is supplied.

Synthetic tests cover all three supported payment providers and missing or
conflicting evidence. Actual ordinary factory/writer tests exercise both a new
receipt and a link that adds no spending, including exact readback and replay.
Captured-ledger replay separately measures affected candidates; it is not live
posting or evidence that an ambiguous existing transaction is distinct.
