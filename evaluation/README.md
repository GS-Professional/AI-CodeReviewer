# Evaluation protocol

The runner accepts a JSON list of cases: each has id, repository (local directory alias), base and head (full commit SHAs), and expected (list of objects with path, line and optional side (LEFT for removed, RIGHT for added; default RIGHT)). Clean controls have an empty expected list. Repository directories must already be present. The runner does not clone or execute reviewed code.

Run: python -m reviewer.evaluate cases.json --repositories ./repos --endpoint http://localhost:11434/v1/chat/completions --model MODEL --allow-send-code

Ground truth anchors must exist in the actual diff. The runner records exact-location micro precision/recall/F1, per-case coverage, findings, latency and provider usage. These are localization proxy metrics, not semantic defect accuracy. Skipped cases remain in scoring; incomplete coverage is separately reported and returns exit 2. Manual adjudication is needed for novel valid findings.

Collect independently verified bug-introducing commits and clean controls. Pin revisions and ground-truth locations. Keep later fixes and labels out of reviewer input. Split development and held-out cases by repository. No real benchmark cases or live model results have been established yet. Synthetic Git fixtures in tests are infrastructure checks only.
