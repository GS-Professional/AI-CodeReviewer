# Phase 1 status

Engineering review baseline: commit 1179a1cc99845b4e5af5a8ce50cc68df72e49f95 passed all three Python matrix jobs and historical preflight (run 47842634126). This update adds a fifth historical pilot case, offline negative comparator, and two tests; its CI must pass before merge.

Implemented: immutable Git ingestion, both diff sides, explicit skip/failure coverage, sensitive-diff guard, strict schema, bounded retries, Git ingestion and model output limits, provider usage and failure accounting, CLI, real loopback HTTP test, exact-location scoring, human semantic adjudication, artifact fingerprints, benchmark preflight and offline scoring control.

Review readiness is not full research acceptance. Five development cases across three public repositories are too few for generalization; labels are patch-inspected, not independently executed. Full held-out dataset, approved live-model inference, independent semantic judgments, cost/latency and measured quality remain open. No paid inference or live-model accuracy claims. Trusted local Git configuration is required; privacy guard and provider token caps are best-effort. Oversized patches are explicitly skipped; chunking belongs to the next architecture increment.

This PR may be reviewed as the engineering foundation, subject to green CI. Do not claim the complete Phase 1 benchmark gate has passed.
