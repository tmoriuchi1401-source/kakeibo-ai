# Source identity and one-shot registration restoration

The 2026-12-10 owner approval covers implementation, offline verification and
production preparation only. Merge, Script deployment, baseline adoption,
registration recovery and real financial effects require separate approval.
Receipt financial/schedule OFF, paused follow-up 5/8, P-1 NO-GO and A01–A15 stay.

Drive `version` reflects all server changes, not just content changes. See the
[official File resource](https://developers.google.com/workspace/drive/api/reference/rest/v3/files).
This implementation distinguishes immutable legacy evidence, a complete observed
baseline, and a version pinned throughout an execution. A hash alone is never
the new acceptance criterion. It does not establish who changed past versions.

## Permanent validation improvement

`receipt_source_identity` validates original ID/MIME/SHA256/size/content revision,
owner/location/complete returned private permission security attributes,
inheritance settings and application properties. Public/unsupported permissions,
incomplete metadata, unknown permission attributes and changed security refuse.
Each client compares app-private properties to its own prior observation.
The receiver's ScriptApp token is a third OAuth client: it checks the complete
public/content tuple and the worker's pinned version, not another client's
private property map. The owner API and SA check their own private maps before
backend effects; no ScriptApp private property is used to grant authority.
Only a complete baseline can admit a between-execution noncontent version
increase. Two fresh reads and later guard calls pin the execution's actual
version. Privacy, native ownership and financial authority remain separate.

Ordinary new receipts capture this baseline after the existing privacy and
ownership gates, in the same durable pre-AI reservation. It lives in the existing
hosted source record, so the existing storage-v3 compression also covers it.
It is not an additional resource, approval UI, writer or ordinary retry facility.
Existing shared/PDF source validation uses the same predicate in Python/Script.
Legacy cases lacking a complete baseline remain held until explicit adoption.

An adopted legacy baseline is added to the existing Root, preserving the old
source version, native snapshots/refs, binding plan and its installation history.
The current revision must never be recorded as if observed at the old version.
Adoption and recovery can run together or separately; recovery reuses an
already installed complete baseline without adopting it again.
Validation reports the immutable source and actual observation separately.
Source bytes, grants, privacy classifications and original metadata are unchanged.

## Temporary operator operation

The existing `review_source_binding_installation` setting accepts the new typed
restoration record (and existing bounded gzip container); no new setting key is
added. This selects the existing receipt source-operation workflow
only for owner `workflow_dispatch`, attempt 1, common production concurrency and
an unchanged READY parent. The existing ReviewOnly authority cannot write the
ledger. The config/archive reuse the existing bounded gzip proof container.
No schedule or ordinary intake can select this operation.

The approved record fixes the native preimage, baselines, current observations
(including the exact worker-observed versions pinned by the receiver before
registration), case/UUID/input snapshot and owner-reported real edit evidence. Preflight denies
late/duplicate requests, native intents, target accounting rows and active work.
It retains the original Python logical digest and wire SHA256 separately from
the receiver's complete logical digest obtained through the existing status.
Python and JavaScript represent legacy numbers such as `1.0`, `-0.0` and small
exponents differently; no existing value or hash is rewritten to normalize them.
Both preimages must match their own unchanged representation. Missing or changed
receiver proof refuses before the native started reservation, and the receiver
reconstructs and verifies its full preimage again before registration.
The existing native save/readback records `started` BEFORE the owner RPC. The
existing owner-only Hosted endpoint rechecks the exact preimage and source,
then invokes `receiptReviewRegister_` under ScriptLock. It does not fabricate
an edit event, issue a new UUID, or construct/write a frozen request itself.
A separate per-UUID Script property prevents duplicate delivery. The completed
archive retains the request-row digest; an uncertain/partial result stays started
and blocks retry. Another ordinary edit cannot enter during the started window.

Adoption/recovery touches no financial state. The existing validator, PDF/native
writer, exact ledger readback and same-case result still run afterwards under
their separate scope. Source adoption is not posting or AI/source-action authority.
Remove the temporary config after execution. Preserve the proof and per-UUID
fence. Reassess/remove temporary execution code after migration; keep only the
minimal history validation needed to retain completed and UNKNOWN evidence.

## Diagnostics and acceptance

Existing registration catches store only an allowlisted stage, error code and
timestamp in Script properties. Existing owner status exposes these fields
without raw exception text or source/user/credential data. Diagnostic failure
never replaces the original exception or clears STOP. Success still uses the
existing case result formula; no new monitoring or management UI is added.

Tests run the actual Script and existing materializer, including storage-v3,
safe noncontent drift, changed content/revision/permissions, missing baselines,
mid-execution drift, late requests, duplicate delivery, lost response, preview,
posting/readback and result display. Synthetic success is not real deployment
or posting acceptance. The fixed real batch remains 3 receipts/7 expense rows/
3 imports and +7,093 yen, with original Unit IDs/UUIDs and existing attempt limits.
