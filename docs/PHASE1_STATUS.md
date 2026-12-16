# Phase 1 status

[Pull request #1](https://github.com/GS-Professional/AI-CodeReviewer/pull/1) merged the diff-only engineering foundation. Its [historical CI run](https://github.com/GS-Professional/AI-CodeReviewer/actions/runs/47843266511) covered Python 3.11–3.13 and the pilot preflight. The default strategy remains `diff` for future comparisons.

Implemented capabilities include immutable Git ingestion, both diff sides, explicit file coverage, sensitive-content checks, bounded retries, request and output limits, provider usage accounting, a CLI, loopback HTTP tests, exact-location scoring, report-bound human adjudication and an offline no-findings control.

The research gate remains open. Five patch-inspected development cases across three repositories are insufficient for estimating model quality. The next evaluation needs reproducible regressions, clean executable controls, repository-disjoint held-out data, authorized inference, independent judgments and measured latency and cost. The [Phase 2 offline comparison](../evaluation/README.md#local-coverage-comparison) exercises input coverage only.
