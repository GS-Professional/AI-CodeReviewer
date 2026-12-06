# Evaluation protocol

Collect independently verified bug-introducing commits and clean controls. Pin repository, base and head SHAs, defect category and ground-truth locations. Keep later fixes and labels out of reviewer inputs. Split development and held-out sets by repository where feasible. Record model identifier, configuration, latency, token usage, cost, coverage and errors per run. Manually adjudicate novel findings rather than treating all unmatched findings as false positives.

No real benchmark cases or measured results yet. Exact localization scoring is implemented in reviewer.metrics; semantic matching and reproducible dataset collection are pending.
