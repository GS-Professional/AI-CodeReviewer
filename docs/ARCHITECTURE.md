# Architecture and decisions

V0: immutable Git commit pair -> per-file diff -> model adapter -> strict schema and added-line validation -> findings and coverage.

The baseline intentionally has no repository retrieval or agent orchestration. This makes later ablations meaningful. It does not execute code from reviewed repositories. Explicit consent is required to transmit diffs; secrets are not yet automatically redacted, so only use approved non-sensitive code. Model output is untrusted and is not automatically posted or applied.

Limitations: deletions and binary changes are skipped; oversized files are reported, not silently truncated. No semantic evidence verification yet. Exact line matching is only a preliminary metric. No claims of production readiness.

Roadmap: repository context and AST chunking; specialized agents and bounded recovery; verification and deduplication; historical bug and clean-change evaluation; GitHub App integration; dashboard and deployment.
