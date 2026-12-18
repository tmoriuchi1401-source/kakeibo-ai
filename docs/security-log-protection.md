# Workflow log protection

Receipt hosted bindings contain personal and deployment identifiers. Store the
unchanged production and isolated E2E bindings in Actions Secrets, never
Repository Variables. Move storage only: owner, resource IDs, OAuth permissions,
financial authority, privacy and UNKNOWN fences do not change.

GitHub masks a JSON Secret as one value; its individual fields also need masks.
The standard-library bootstrap in `.github/scripts/mask_sensitive_env.py` is
embedded before job output and before credential-scoped commands in every
workflow. Embedded copies support historical pinned checkouts without adding
credentials or relying on a new file in an old revision. The regression suite
checks every copy and reconstructs each previous workflow's complete semantics.
Schedules, inputs, conditions, permissions, concurrency, commands and credential
scope remain unchanged except for the two binding references moving to Secrets.

The bootstrap registers nested string values, multiline key components and
email addresses with Actions. Percent, CR and LF are escaped as command data.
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

See [GitHub's secure use guidance](https://docs.github.com/en/actions/reference/security/secure-use)
and [repository visibility consequences](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/managing-repository-settings/setting-repository-visibility).
