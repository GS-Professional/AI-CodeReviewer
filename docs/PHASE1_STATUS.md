# Phase 1 status

Implemented: pinned Git ingestion, added-line anchoring, explicit skips, strict output schema, bounded validation retries, HTTP transient retries, request budget, provider token usage, exact-location benchmark runner and real temporary-Git integration fixtures.

Design choices: standard library only for baseline; no repository execution; no automatic model transmission; redirects disabled to reduce credential leakage. Token counts are provider-reported and missing usage is explicit. Request limits are not monetary cost caps. The per-file character cap is not a token cap.

Open acceptance gates: execute all tests, audit Git corner cases and resource limits, add actual historical bug-introducing and clean commits with independent labels, run live baseline experiments, record cost/latency and adjudicate findings. No production readiness or benchmark quality claims.
