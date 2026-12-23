# Reconcile a parent stopped before business effects

This operator is an independently developed, inactive path. Completing generated
100-product controls does not approve parent reconciliation. Keep editing STOP,
registration/backend OFF and native financial writes OFF. It sends no AI request,
does not claim a new receipt attempt, and never changes a receipt, Unit, registry,
financial row, original, Script setting or access grant.

The ordinary admission introduced in PR #350 prevents a known native preflight
failure from first reserving the financial parent. It deliberately leaves old
pending attempts intact. This operator addresses only a separately approved old
attempt with positively established zero business effects. A generic child error,
successful CI or unchanged total is insufficient evidence.

Use the existing owner configuration `receipt_parent_reconciliation` with schema
`receipt-stopped-preflight-parent-reconciliation-v2`, existing manual confirmation
scope, owner authentication and shared production concurrency. The private packet
binds the failed run/event/commit, failure evidence, exact old and current parent,
native physical bytes and manifest, fully verified paused capacity operation,
all UI inputs/UUID/catalog/history, original metadata, registry, financial values
and metadata, and stopped receiver observations. Refresh the complete preview
packet before a separately approved apply; preview cannot authorize apply.

The proposal preserves all unrelated parent completions and histories. Only
receipts' phase, attempt and failure marker are reconciled using the existing
`ProductionLedger.release_after_reconciliation` contract. The full prior parent
is archived in the existing Root first, using its lossless hosted-chunk storage.
Both write capabilities accept only the independently computed exact postimage.
Ordinary native guards stay unchanged: validation projects only the completely
verified paused capacity lifecycle in memory, checks every other native fence,
and rejects active receipt records/requests. It does not finish the real capacity
lifecycle or permit a financial writer.

Unknown delivery is never retried. A Root-only archive with an unreleased parent
requires separate read-only investigation. A lost parent response can be observed
as complete only when both archived Root and released parent match exactly;
that repeat performs zero writes. A private packet's manual-run inventory floor
also binds it to a single new dispatch, preventing a fresh run from repeating an
unanswered first archive write whose postimage is absent. Public run metadata is
only a replay fence; the existing authenticated owner guard is still mandatory.
An incomplete run inventory, rerun or competing dispatch denies writes.

The version-2 packet also binds the complete parent storage identity, the exact
active financial-pause record and the count of pre-existing capacity resumptions.
For the existing financial-pause preimage check, only this validated immutable
archive is excluded from its comparison copy. The live archive remains intact.
The current complete capacity journal must reconstruct the exact earlier
verified operation by removing only later resumptions and lifecycle phase
changes. The financial-pause checker still compares its entire original Root;
unrelated state, corrupt archives and changed parent evidence remain denied.
Physical predecessor bytes must also reconstruct exactly before archiving.

Synthetic coverage includes actual existing Script finish/resume RPCs and
independent UI readback with the archive retained and native financial writes
still OFF. Those tests call the existing finish helper with a synthetic guard;
they do not connect or authorize a production STOP-resume entry. The ordinary
keep-stopped maintenance path continues to deny receiver resume.

Synthetic tests and code implementation are not live acceptance. Production use
requires the completed generated-control readback, retained original failure
evidence, concrete preview, fresh protected-state comparison, separate approval
for archiving/reconciling this parent, and successful required CI/deployment.
STOP release, financial activation, old UNKNOWN analysis reconciliation, retained
AI-result adoption and actual posting each remain their own effects and gates.
