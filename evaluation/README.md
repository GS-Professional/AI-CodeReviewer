# Evaluation protocol

The runner accepts a JSON list: id, repository (local directory alias), base/head (full commit SHAs), expected (path, line, optional side LEFT or RIGHT default RIGHT, and defect_id for semantic adjudication). Multiple locations may share one defect ID. Clean controls have empty expected. The runner does not clone or execute reviewed code.

Offline preflight:
    python -m reviewer.evaluate evaluation/pilot.json --repositories ./repos --preflight

Live experiment (only with approved non-sensitive inputs):
    python -m reviewer.evaluate evaluation/pilot.json --repositories ./repos --endpoint http://localhost:11434/v1/chat/completions --model MODEL --allow-send-code > run.json

The exact-location proxy measures changed-line matching, not semantic correctness. Missing coverage remains visible and exit status 2 indicates incomplete review. The runner validates all case anchors before making any model requests.

Manual semantic adjudication: generate a report-bound judgment template with the command below. Complete one object per emitted finding: case_id, finding_index (zero-based), status (known, novel_valid, false_positive, uncertain), defect_id for known or novel_valid, and rationale. Independently inspect the code and match defect causes rather than just lines. Use consistent novel defect IDs for duplicates. Never use the model under evaluation as the sole judge.

    python -m reviewer.adjudicate evaluation/pilot.json run.json --template > judgments.json
    python -m reviewer.adjudicate evaluation/pilot.json run.json judgments.json

This reports known-defect recall, unique useful finding rate, duplicates, false positives, novel findings, uncertain findings and coverage. Do not treat uncertain findings as verified. Keep judgments and raw outputs as experiment artifacts.

See PILOT_PROVENANCE.md for the five historical development cases and limitations. More repositories, diverse clean executable controls, independently checked introductions and held-out cases remain necessary. The manifest and report fingerprints reject stale judgments, not malicious tampering. CI preflight clones upstream history without checkout or execution; it never calls an LLM. No live model results yet.

## Offline negative comparator

    python -m reviewer.evaluate evaluation/pilot.json --repositories ./repos --no-findings-control > control.json

The control always emits no findings; it does not use a model or send code. It verifies the end-to-end scoring pipeline and demonstrates why zero false positives alone are not a useful quality target. CI checks its expected missed-label count and archives its report. Coverage may be incomplete due to ordinary review limits; exit 2 is preserved. Do not present this report as inference quality.

## Live experiment gate

Use an approved endpoint supporting the chat-completions payload and max_tokens. Record the exact model version and pricing separately; token usage does not guarantee a bill. Retain the raw report, complete the report-bound independent judgment template, and publish measured results only with coverage and dataset limitations. A larger independently checked held-out benchmark remains required before comparative claims.

## Local coverage comparison

Fetch the three histories once. The runner leaves upstream code unexecuted.

```sh
mkdir -p repos
git clone --no-checkout https://github.com/pallets/itsdangerous.git repos/itsdangerous
git clone --no-checkout https://github.com/pallets/click.git repos/click
git clone --no-checkout https://github.com/pallets/markupsafe.git repos/markupsafe
python -m reviewer.evaluate evaluation/pilot.json --repositories repos --preflight
python scripts/check_pilot.py --repositories repos
```

The script checks the no-findings scores, identical chunk plans across the two splitting strategies, and successful context retrieval on the pilot. All calls are simulated locally. The control always misses the three labelled locations. These results measure the amount of input processed and the number of requests it would take under ideal response conditions.

| Patch limit | Strategy | Complete cases | Reviewed files | Simulated calls | Calls with context |
| ---: | --- | ---: | ---: | ---: | ---: |
| 24,000 | diff | 5/5 | 9/9 | 9 | 0 |
| 24,000 | chunked | 5/5 | 9/9 | 9 | 0 |
| 24,000 | context | 5/5 | 9/9 | 9 | 4 |
| 1,500 | diff | 1/5 | 3/9 | 3 | 0 |
| 1,500 | chunked | 5/5 | 9/9 | 28 | 0 |
| 1,500 | context | 5/5 | 9/9 | 28 | 16 |

To inspect individual snippets' provenance, generate a detailed offline report.

```sh
python -m reviewer.evaluate evaluation/pilot.json --repositories repos \
  --no-findings-control --strategy context --max-chars 1500 > context-control.json
```

For authorized live comparisons, keep model, commit pairs, patch budget and request limits fixed. Compare `diff` with `chunked` to measure the effect of splitting, then compare `chunked` with `context` to isolate retrieval. Live context runs require both `--allow-send-code` and `--allow-send-context`. Record the context allowance, actual retrieval coverage, interpreter version, request counts and failures with each result. Human adjudication is required for semantic quality claims.

## Syntax-aware stress test

```sh
python scripts/check_pilot.py --repositories repos --syntax-aware
```

The extended comparison runs five configurations at each of three patch limits. It checks that adding context leaves the diff chunks identical, that enabling syntax hints preserves file coverage, and that the pilot actually exercises a changed partition. The existing 24,000- and 1,500-character runs produced identical boundaries with and without syntax hints. At 500 characters the planner changed the partitions for two files.

| Strategy at 500 characters | Complete cases | Reviewed files | Simulated calls | Calls with context |
| --- | ---: | ---: | ---: | ---: |
| Whole-file baseline | 0/5 | 2/9 | 2 | 0 |
| Chunked | 5/5 | 9/9 | 67 | 0 |
| Chunked with syntax hints | 5/5 | 9/9 | 67 | 0 |
| Context | 5/5 | 9/9 | 67 | 41 |
| Context with syntax hints | 5/5 | 9/9 | 67 | 41 |

The stress run uses unusually small patches to exercise splitting behavior. The simulated responses are always empty, so these results cannot establish which strategy finds more defects. To examine individual decisions, pass `--syntax-aware --max-chars 500` to the context control command above.
