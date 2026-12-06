# Phase 1 status

Prior CI verified d0a967b87b4413f1fce66718371b2954811a91c7 (run 47707775690) on Python 3.11–3.13. New changes require fresh CI.

Implemented: immutable Git ingestion, both diff sides, explicit unsupported files, conservative sensitive-diff blocking, strict output schema, validation/HTTP retries, request budgets, provider-reported usage, exact-location evaluation, offline preflight, human semantic adjudication, artifact fingerprints, four development pilot cases from two public repositories, synthetic Git integration tests, and automated historical preflight.

Open: verify new CI and actual historical preflight; expand the independently checked benchmark and held-out repositories; run live inference with an approved endpoint and record cost/latency; final resource-limit audit. The pilot is too small to support quality claims. No paid or live model experiments yet.
