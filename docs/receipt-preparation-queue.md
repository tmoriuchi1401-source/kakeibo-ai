# Give cached analysis and new observation separate turns

The existing preparation process persists complete page privacy observations in
the native PDF registry before the ordinary receipt worker performs analysis.
A cold PDF observation can begin within the 120-second preparation admission
window and finish later. The shared worker clock is deliberately unchanged:
analysis needs 600 seconds of reserve before the 840-second admission horizon,
so its latest start is 240 seconds. A real scheduled run reached its first
analysis admission after about 270 seconds and deferred all 16 analysis checks.
It added five observed pages but no analysis result.

When both a fully observed, due, normal PDF queue and cold originals exist, the
scanner now alternates two preparation turns. The analysis turn emits the same
cached multipage plans and defers cold observations. The observation turn runs
the ordinary cold scan. Existing source/page rotation stays intact. This is
ordering in the existing owner and registry, not another worker or service.

The existing Root stores the bounded metadata `receipt_preparation_turn_v1`,
with schema 1 and turn `analysis` or `observe`; an absent record starts with
an analysis turn. The original four-field intake-progress codec is unchanged.
Only the existing authenticated normal preparation path saves the turn, using
the same freshness guard and lossless hosted-chunk preservation.
Updating a scan cursor and turn uses one metadata save. The independent scan,
PDF and page cursors and all input/history data remain intact. New originals are
deferred for that turn, never persistently excluded. No due normal queue, an
open transient circuit, UNKNOWN, incomplete or changed privacy observations
cannot activate the analysis priority.

The 120/600/840/1800-second bounds, Sheets attempt limit, medical restrictions,
STOP/UNKNOWN, source freshness, owner/parent authority, AI checkpoint and writer
contracts remain unchanged. A scheduling hint never grants an AI call or posting.
The scanner itself still receives no AI key. All effect-time checks remain in
the ordinary worker. A failed or unanswered progress write stops the scan; the
new helper introduces no retry. A positively delivered turn with a later worker
failure still alternates on the next run.

The older progress reader remains compatible and ignores the separate optional
turn metadata. Production activation still requires matching main/validated code
under the existing single owner and retention of the preceding Root/settings.
Do not discard either scheduling record during a rollback.

Synthetic scanner tests alternate three real preparation calls: no cold download
on the analysis turns, the normal download on the observation turn, unchanged
registry/ledger/other Root data, and the original analysis predicate accepting
the early worker and denying a late worker. These are synthetic timing results,
not a measured production throughput or API-consumption improvement. Live
activation and new AI sending remain separately gated while maintenance STOP
and financial OFF are in effect.
