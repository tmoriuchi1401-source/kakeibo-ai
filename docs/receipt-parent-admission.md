# Observe native receipt fences before parent reservation

An ordinary receipt schedule could reserve the financial parent before its child
discovered financial OFF, STOP or an unresolved UI maintenance operation. The
child then failed correctly, but the new pending parent also prevented later
maintenance previews from entering the shared production path.

The hosted ordinary receipt apply path now reads the existing native store and checks
its existing owner fences before `ledger.begin`. Financial OFF, STOP, unresolved
native history, invalid state or a changed wire prevent reservation and child
execution. The child retains all its later checks. A failure after reservation
still preserves pending and requires positive reconciliation; this change never
releases, replays or approves a historical attempt.

The existing typed metadata authority still requires a READY parent. The
financial writer, ordinary source readiness check, parent schema, AI/privacy
checks, Script deployment, schedules and other sources are unchanged.
This adds a read of native state before ordinary receipt apply;
it is not an analysis-only execution mode or permission to resume operation.
The existing local CLI composition is preserved. Production main still requires
the hosted execution boundary before reaching either composition path.

Typed manual/PDF posting retains its own execution request and native preflight
before reservation. Those limited contracts require ordinary financial intake
to be OFF; applying the normal intake-ON predicate to them would reject valid
existing posting. A missing or invalid typed contract never skips normal
admission. A failed purpose-specific preflight still prevents reservation.

Tests use the real parent and native owner boundaries to exercise maintenance,
normal completion, an already pending parent, concurrent state change, preview
and a child failure after reservation. The exact additive shared-code fixture
also proves unrelated bank and source execution remains byte-for-byte unchanged.
Synthetic tests and CI are separate from real original acceptance. Existing
pending parents remain unresolved until an evidence-bound operator is approved.

## Separately selected STOP-only maintenance

`review_stopped_capacity_parent` is an explicit additional owner packet, absent
by default. Installation and execution require explicit owner authorization for
these maintenance effects. An existing approval to complete the same bounded
generated controls can cover this selection when its effects and limits remain
identical; a new internal key alone does not expand that authorization. It
binds the exact pending parent bytes and digest to a fresh existing STOP-only
capacity continuation. All other parent stages and omitted native dependencies
must remain READY. The same hosted owner, concurrency, ScriptLock, source/UI
checks, bounded deltas and full readback remain required.

This authority cannot claim, release, replay or update the parent. It subclasses
the existing review-only authority, so the native financial writer still rejects
it unconditionally. Ordinary processing and the old review-only authority keep
their pending-parent denial. The parent remains pending after generated controls
reach verified; receiver resumption and accounting are separate decisions.

If a separately pinned financial observation changed only because sheet row
capacity grew, the optional blank-grid proof reconstructs the exact old metadata
and both value/formula reads from the current full reads. Every newly included
cell must be empty, including zero and FALSE being rejected as nonempty. Any
other metadata, retained cell, formula, partition, source or hash change stops
the operation. The current observations remain pinned throughout each window;
the old failed operation and its observations are never overwritten.

The existing resumption approval_reference stores a canonical bounded reference
containing the full blank-grid proof, exact unchanged parent digest and full
operator-packet digest. This preserves the deployed Script v33 journal schema.
It is an audit reference and supplies no financial permission. The full pending
parent remains in its original Google file; its later reconciliation must retain
the original attempt through the existing separately approved archive contract.

Synthetic tests, private retained-data rehearsal and CI do not approve this
additional packet or establish real receipt posting or iPhone acceptance.
