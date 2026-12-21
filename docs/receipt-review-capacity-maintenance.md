# Same-tab forty-to-hundred product maintenance

This is an evidence-bound maintenance operation, not receipt approval or a new
financial path. It keeps the one-case-per-column review tab, original/item/case
IDs, request UUIDs, owner inputs, notes and all catalog/request history.

The existing hosted production owner, shared workflow concurrency, review-only
authority, native maintenance journal and ScriptLock are reused. A pinned private
Drive backup holds the complete writable grid, dimension/object metadata and
catalog/request history. Its exact version, compressed/raw hashes, size, parent
and existing owner/service-account permissions are checked before and after
reading. Neither a backup nor visible zero difference grants posting authority.

The native journal retains only the backup reference and compact intent, within
the existing physical Root limit. Historical inline archives keep their original
decoder and size limits. Owner quiescence must be explicitly confirmed; ScriptLock
does not exclude direct Sheet edits by the owner.

| Phase | Existing owner action | Release condition |
| --- | --- | --- |
| Preview | Read backup, fresh UI and protected state twice | Exact preimage/identities/history; no mutation |
| Started | Save intent, pause receiver, apply once | Own native/Script fences retained |
| Verified | Independently read complete postimage and unrelated state | Same old inputs, IDs, notes, typography, history and zero financial effects |
| Restart | Finish own fence, resume existing receiver | Independent postimage and receiver readback still agree |
| Complete | Retain immutable evidence and final result | No automatic replay of any earlier command |

Two row insertions create the additional fields. The plan writes new slots and
capacity labels; old owner values are moved by Sheets. Old fold groups are removed
and recreated in the same batch so boundary inheritance cannot put sixty products
inside an old group. Their original collapsed state, row visibility and sizes are
restored. Unsupported owner objects stop preparation rather than being discarded.

Only inserted product fields are decorated, except known forty-option target lists
and ordinary cases which the old forty-product bound made entirely uneditable.
Those cases regain the generated input colours/dropdowns while retaining values,
notes, typography and custom validation. Formula updates use the existing stable
column metadata. Generated decoration is coalesced; formula/decorative payloads
are split at two million UTF-8 bytes. Every send is single attempt. Unknown delivery
retains both fences and must not be retried merely because an exception occurred.

The independent reader checks all moved writable cells and dimension metadata,
the hundred-slot logical view, complete case tags, catalog/request history,
protection identities and fold state. It checks ordinary/manual displayed arithmetic
without using that display as financial authority. The normal financial validator,
source/privacy checks, duplicate checks, writer and exact readback remain separate.

Synthetic tests exercise the actual Script RPC and independent REST reader on a
forty-two-line ordinary case: same UUID, no registration, AI or accounting write,
and no replay. The real retained backup and captured wide UI also run through the
Script decoder/planner offline. These are not live Google or iPhone acceptance.

Activation remains incomplete: environment routing, safe restoration and refresh
of old PDF cases held only by the prior capacity/pending-analysis presentation
must be completed and tested. Existing edited inputs and old UNKNOWN reservations
must not be silently adopted or cleared. Do not deploy or invoke this maintenance
on production based solely on the synthetic tests.
