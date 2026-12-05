# One inspected card failure before Google credential injection

Scheduled run47241529833, head591517a1b98c4562a73ff6dfe6b6d9f9ee064380,
job144733743122 failed in its initial identity/history guard. Its pinned
workflow blob is c72e0553e8d226330230c05c7661f1cdfa630095. Checkout and Python
setup succeeded; both dependency installation and the accounting step were
skipped. No Google credential, accounting target or card authority is supplied
before that accounting step. Checkout does not persist its read-only GitHub
token. The original guard exception was swallowed; its cause is not inferred
from the later Gmail invalid_grant or from a successful current history read.

The existing no-effect proof module recognizes only this exact execution,
owner/actor, workflow blob, hosted job and required step conclusions. It does
not recognize an arbitrary failed or precredential run. Current native
checkpoint, lease/capability/journal/UNKNOWN fences and every parent source's
readiness remain required before a writer. Existing historical reconciliation
and successful-coverage proofs still run. Other failed attempts remain stopped;
this old run cannot become the current execution or be resent.

This finding does not freeze unrelated normal accounting or rewrite the failed
run/history. It creates no state, workflow, credential, financial capability or
manual Apply. Main promotion needs separate owner approval because it lets the
already-approved card schedule pass this one no-effect history entry. Actual
scheduled success and independent business readback remain acceptance conditions.

The initial guard now reuses the existing closed-code exception classifier.
Only a fixed error code, exception category and bounded HTTP status are emitted;
private messages, URLs, headers and bodies remain suppressed. A future initial
failure can therefore be investigated without exposing credentials.
