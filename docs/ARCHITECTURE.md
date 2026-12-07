# Architecture and decisions

V0: immutable Git commit pair -> per-file diff -> model adapter -> strict schema and changed-line validation -> findings and coverage.

The baseline intentionally has no repository retrieval or agent orchestration. This makes later ablations meaningful. It does not execute code from reviewed repositories. Explicit consent is required to transmit diffs; a conservative preflight guard blocks common sensitive paths and literal credentials, but is not comprehensive, so only use approved non-sensitive code. Model output is untrusted and is not automatically posted or applied.

Limitations: binary, submodule and metadata-only changes are skipped; oversized files are reported, not silently truncated. No semantic evidence verification yet. Exact line matching is only a preliminary metric. No claims of production readiness.

Roadmap: repository context and AST chunking; specialized agents and bounded recovery; verification and deduplication; historical bug and clean-change evaluation; GitHub App integration; dashboard and deployment.

## Resource limits

Git stdout, per-review retained patch bytes, changed-file counts and retained benchmark diffs are limited. Oversized patches are explicitly skipped, never truncated. Review trusted local Git configurations; this is not a process sandbox. The HTTP adapter requests a maximum completion length; provider support and billing vary. Failed requests may incur charges even when usage metadata is unavailable.
