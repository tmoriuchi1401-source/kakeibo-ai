# Returned page readings survive interruption

Previously, the first typed AI reading remained in memory while the second
request, local crops and validation ran. A failure could leave only an
`analysis_started` reservation and lose an already returned reading.

The existing PDF CAS registry now stores each bounded typed reading after its
response, under an exact page, authority, render, prompt, response schema,
parser and model binding. No raw response, image, credential, new store or
posting permission is added. Current categories are part of the prompt binding.

Before each external call, the same registry durably records its pending index.
The source/privacy/authority checks run immediately before that reservation.
An unanswered reservation remains UNKNOWN, including when a first reading was
saved. It is never resent. Historical reservations are unchanged.

After a successfully saved reading, the page is `analysis_checkpointed` and
can resume. One saved reading requires only the second call; two saved readings
require no AI calls. Reuse still rerenders the current exact page and rechecks
source/privacy/authority. Changed bindings stop before sending. Existing typed
503/429 handling closes a known returned failure and schedules durable backoff;
it does not resend inside the SDK while the reservation is pending.

The normal final Units retain their existing validated item evidence. Their
successful durable save removes the transient checkpoint to avoid permanently
duplicating large results. Each typed reading is bounded to 512 KiB and both
remaining slots must fit below the existing registry limit before a call.
Capacity errors before a call have no external effect; failed persistence after
a response keeps the pending fence. No safety limit is removed.

Synthetic tests cover process death after the first save, both-reading reuse,
second-call timeout with the first result retained, known 503 and backoff,
changed model/categories, CAS conflicts, capacity preflight, cache write failure,
closed segmentation review with zero new calls, and the real PageIntake save/
resume/final-compaction path. Existing analysis outcome, registry, recovery and
posting tests also run. This is not evidence that old UNKNOWN results have been
recovered or that production receipts have been posted.
