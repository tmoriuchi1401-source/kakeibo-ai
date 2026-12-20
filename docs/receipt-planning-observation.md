# One observation for receipt work selection

The PDF worker previously loaded the current registry separately to select held
sources, pending pages, and fair work. These are read-only planning decisions.
Use one validated observation for those three selectors within that processing
call. It grants no authority and is not a persistent or cross-request cache.

Keep the fresh source/page reads, all-source privacy and UNKNOWN checks,
per-wire permission, durable claims, conditional registry writes, accounting
validation and exact readback. Candidate ownership and fair cursors are unchanged.
In the normal all-inbox path, choose the AI/write reserve from the fresh page's
saved analysis/Units, not its membership in an older pending list. A retry that becomes due after planning
cannot borrow the shorter write reserve or bypass the selected AI slots; it
waits for a fresh ordinary selection.
The tests inject a new UNKNOWN after selection: the actual analyzer must refuse
that original before creating an AI client, while independent normal originals
still finish posting and exact readback. A failed financial response still stops
before another original under the existing regression tests.

A fixed synthetic three-original case (one held, two ready) reads the registry
33 times before this change and 31 times after, with two postings in both cases.
An exact replay reads nine versus seven times and appends zero new rows in both.
The three selection reads themselves become one; actual effect boundaries still
read independently. These are real local versioned-reader invocation counts in
the synthetic harness, not measured production wire/API totals. Production
savings depend on plan composition and the existing read retry behavior.

This candidate follows PR313. Production evaluation/activation uses the existing
full CI, protected-state comparison and hosted receipt flow; it adds no source
override, UI, authentication, scheduler or au PAY changes.
