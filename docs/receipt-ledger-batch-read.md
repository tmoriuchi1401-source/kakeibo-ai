# Fresh ledger snapshots use two requests

Each receipt prefix/readback snapshot previously made six Sheets GET requests:
three tables in literal and formula modes. The existing SheetsDB batch reader
now supports formula mode too, so each snapshot uses two fresh batchGet calls.
All three ranges, render options, date serials, header and 10,000-row extent
checks remain enforced. Both render-mode headers are validated.

This changes transport request count, not the number or timing of observations.
No snapshot is cached across a write. Every prefix, duplicate and exact readback
still obtains current values and formulas; an unrelated formula edit prevents
completion. Transport errors do not fall back to stale or partial results. The
existing read retry, quota meter and work-window admission apply to each batch.

The bounded protocol test measures six requests becoming two per snapshot, a
reduction of four. This is not a measured production latency or success-rate
improvement; full financial observations, owner RPCs and source reads remain.
