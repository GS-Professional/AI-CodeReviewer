# Phase 1 status

Prior CI verified commit cbac2eff611cf59a99479264517118b1b601f4b3 on Python 3.11–3.13 (run 47707384059). New changes require fresh CI.

Implemented: immutable Git ingestion, both diff sides, explicit unsupported files, conservative sensitive-diff blocking, strict output schema, validation/HTTP retries, request budgets, provider-reported usage, exact-location benchmark runner, offline preflight, human semantic adjudication, historical pilot manifest with provenance, synthetic Git integration tests and CI.

Open: actual checkout/preflight of historical pilot, larger independently validated benchmark with clean executable changes and held-out repositories, live inference and cost/latency measurement, final resource-limit audit and latest CI. The pilot is not a representative benchmark. No performance claims.
