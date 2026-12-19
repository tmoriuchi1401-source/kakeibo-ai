# Workflow log protection

Receipt hosted bindings contain personal and deployment identifiers. Store the
unchanged production and isolated E2E bindings in Actions Secrets, never
Repository Variables. Move storage only: owner, resource IDs, OAuth permissions,
financial authority, privacy and UNKNOWN fences do not change.

GitHub masks a JSON Secret as one value; its individual fields also need masks.
The standard-library bootstrap in `.github/scripts/mask_sensitive_env.py` is
embedded before output in jobs with job-level credentials, and before
credential-scoped commands. Retired and credential-free jobs stay unchanged.
Embedded copies support historical pinned checkouts without adding
credentials or relying on a new file in an old revision. The regression suite
checks every copy and reconstructs each previous workflow's complete semantics.
Schedules, inputs, conditions, permissions, concurrency, commands and credential
scope remain unchanged except for the two binding references moving to Secrets.

The bootstrap registers sensitive nested fields, multiline key components and
email addresses with Actions. Public source/state/workflow labels remain readable.
Percent, CR and LF are escaped as command data.
It performs no network calls, state writes, credential rotation or accounting.
Diagnostic code must still use explicit safe fields: masking is no permission
to log prompts, images, tokens, personal information or raw API responses.
Synthetic CI canaries verify derived-field redaction on the actual runner.

Deploy and validate the Secret-based workflow before removing old Variables.
Retain a verified encrypted local recovery copy without putting it in Git or
Artifacts. Pinned historical branches must be reviewed separately before they
are used again. Do not restore plaintext Variables to make an old entry work.

Changing repository visibility is separate from these code changes. Check the
actual account allowance, spending limits, Pages, active integrations and OIDC
conditions first. Existing public forks and copied history are not withdrawn by
making a repository private. Audit old logs, Artifacts and all reachable Git
history without reproducing sensitive values; plan evidence preservation,
targeted log removal and credential revocation separately. Never force-push or
delete historical evidence as a side effect of a logging change.

## Receipt API diagnostics and synthetic comparison

Receipt API telemetry uses a fixed key/value vocabulary, not exception messages,
request bodies or response content. It records model, input MIME/byte size,
API stage, elapsed milliseconds, bounded retry position, reading number, status
source and error class. A request identifier is correlated only by a SHA256 of
a supported opaque ID; raw header values, email-like values and credential
prefixes are rejected. HTTP-response status and SDK-reported status are labelled
separately. Telemetry cannot retry, replace a returned result or change the
original exception. Only validated records cross the receipt child boundary.
Key/value output remains readable even when an older multiline JSON Secret
causes Actions to mask JSON punctuation. No diagnostic state is added to Google.

The existing `gemini-availability.yml` has an opt-in `compare_formats` input.
It uses the same normal receipt model, Interactions v1, 90-second API timeout,
single-send SDK configuration and actual page prompt/schema. Each case receives
a fresh client. The fixed fabricated first-page text, standalone PNG/JPEG,
local PDF rendering, rendered PNG and existing ordinary PDF memory intake are
compared. The PDF engine retains privacy and finite retry, and every financial
append is forbidden. Only the existing Gemini key is available to this job.
No original data or Google store/owner credentials are accepted. Admission ends
at 12 minutes or 10 wire calls, inside the unchanged 15-minute workflow limit.
Partial or failed cases remain explicit; no fallback or automatic rerun occurs.

## Receipt stage timing

`KAKEIBO_RECEIPT_TIMING` is a closed key/value schema enabled only inside the
existing receipt preparation/execution or synthetic comparison. Timed calls
cover Drive download/source verification, PDF decoding/rendering, local OCR,
privacy checks, Sheets reads, API calls, retry/pacing waits, accounting validation
and exact readback. Nested elapsed and exclusive milliseconds must not be added
to each other. A failed clock or log sink cannot change the original return,
exception, retry count or effect. Other source paths have no active observer.
The shared Drive timer wraps only the existing GET helper and its finite waits;
the writer is unchanged. Whole-file reversal to the reviewed original rejects
any other transport change, including retry expansion or write replay.

Entities are process-local ordinal numbers with source/page/Unit relationships;
file IDs, hashes, contents, amounts, names, prompts and exception text are absent.
Preparation and execution run in separate children, so their ordinal namespaces
are separate. Correlation across children/runs requires independent private state
evidence; public ordinals are not stable source identity or financial authority.

Duration, admission decision and actual deferral have distinct event types.
Count affected entities once per phase/stage/reason; do not sum these events,
source deferrals, page deferrals and Unit deferrals into one total. Admission
records distinguish start deadline, remaining completion reserve and Sheets read
attempts. Gemini attempts are observed client-call attempts; this adds no global
AI budget. Synthetic wire calls have a separate authoritative counter, since a
local admission denial can prevent a client attempt from reaching transport.
Local mock prompt/schema setup is excluded from the timing/attempt observer.
Legacy page/Unit limits and circuit holds are separately labelled.

The existing 120/300/840-second boundaries, 600-second analysis reserve,
220-attempt Sheets admission threshold, finite retry, privacy, intent and unknown
delivery behavior remain unchanged. No timing record persists business state.
The observer emits at most 2,000 records per child; truncated diagnostics must
not be treated as a complete count of attempts or processed entities.

See [GitHub's secure use guidance](https://docs.github.com/en/actions/reference/security/secure-use)
and [repository visibility consequences](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/managing-repository-settings/setting-repository-visibility).
