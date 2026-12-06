# Evaluation protocol

The runner accepts a JSON list: id, repository (local directory alias), base/head (full commit SHAs), expected (path, line, optional side LEFT or RIGHT default RIGHT, and defect_id for semantic adjudication). Multiple locations may share one defect ID. Clean controls have empty expected. The runner does not clone or execute reviewed code.

Offline preflight:
    python -m reviewer.evaluate evaluation/pilot.json --repositories ./repos --preflight

Live experiment (only with approved non-sensitive inputs):
    python -m reviewer.evaluate evaluation/pilot.json --repositories ./repos --endpoint http://localhost:11434/v1/chat/completions --model MODEL --allow-send-code > run.json

The exact-location proxy measures changed-line matching, not semantic correctness. Missing coverage remains visible and exit status 2 indicates incomplete review. The runner validates all case anchors before making any model requests.

Manual semantic adjudication: create a JSON list with one object per emitted finding: case_id, finding_index (zero-based), status (known, novel_valid, false_positive, uncertain), defect_id for known or novel_valid, and rationale. Independently inspect the code and match defect causes rather than just lines. Use consistent novel defect IDs for duplicates. Never use the model under evaluation as the sole judge.

    python -m reviewer.adjudicate evaluation/pilot.json run.json judgments.json

This reports known-defect recall, unique useful finding rate, duplicates, false positives, novel findings, uncertain findings and coverage. Do not treat uncertain findings as verified. Keep judgments and raw outputs as experiment artifacts.

See PILOT_PROVENANCE.md for the first two historical development cases and limitations. More repositories, executable clean controls, independently checked introductions and held-out cases remain necessary. No live model results yet.
