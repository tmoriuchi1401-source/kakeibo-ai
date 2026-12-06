# Existing PDF item validation connection

The unified PDF input adapter retains the native Unit, immutable candidate,
original item IDs and registration UUID. Quantity changes use the existing
receipt quantity validator and item-review evaluator. Only a confirmation bound
to the complete frozen input can accept those changes. Added/excluded items,
allocation changes and unrelated native holds remain closed.

PR233's explicit printed-tax memo clause is shared with native item review:
`原本の外税：税抜1000円／税率8%／税額80円／税込1080円`.
The shared checker requires one exact clause, an 8% or 10% rate, integer
round-down tax, the exact net item sum (including discounts), and the exact paid
total. Missing evidence never creates a balancing row. Existing settlement
normalization supplies one tax row only for a single proven category; mixed
categories and conflicting existing tax remain held. The original item list is
not reminted. The normalized tax row also counts toward the forty-item limit.

The column total reuses the existing manual printed-tax formula helper. Legacy
manual eligibility remains eight positive products; PDF eligibility separately
checks its existing complete item slots, category and capacity. No new field,
layout, tax calculator, writer or confirmation service is introduced.

Tests exercise the actual existing Script registration and owner RPC with
synthetic inputs. They do not authorize deployment, source/privacy changes, AI
or financial writes. Production code, necessary existing Script updates and
existing-case memo/formulas require a fixed-diff rollout approval. A successful
financial-OFF validation remains unposted.
