# v0.2 local validation

Baseline: phase-2-citation-verification at 1205d89. All 54 tracked source files were reconstructed from GitHub and checked against their Git blob hashes before modification.

## Results

| Check | Result |
| --- | --- |
| Original regression suite | 180/180 passed |
| Updated unit and integration suite | 189/189 passed |
| New specialist, investigation, replay, comparison, feedback and PR integration tests | 9/9 passed |
| Regression oracles (8 base, 8 clean, 8 buggy) | 24/24 expected outcomes |
| Single-pass offline benchmark control | 16/16 complete, 16 control calls |
| Four-role context panel offline benchmark control | 16/16 complete, 64 control calls |
| Comparison of baseline and panel control reports | Passed |
| Source/test compilation and CLI help | Passed |

Run environment: Python 3.12.16, Git 2.56.1. No GitHub Actions were needed. The PR integration tests use local Git repositories and a fake GitHub API; the existing HTTP integration test uses a real loopback server with a deterministic response. The fixture controls intentionally return no findings and make no inference requests.

## Reproduce

```sh
python -m pip install -e .
python -m unittest discover -s tests -v
python -m reviewer.benchmark ./generated-benchmark
python -m reviewer.evaluate ./generated-benchmark/manifest.json --repositories ./generated-benchmark/repos --no-findings-control > single.json
python -m reviewer.evaluate ./generated-benchmark/manifest.json --repositories ./generated-benchmark/repos --panel --strategy context --include-callers --no-findings-control > panel.json
python -m reviewer.compare ./generated-benchmark/manifest.json single.json panel.json
```

## Remaining validation and scope

Live inference quality (including false positive rates, recall, cost and latency), independently curated held-out cases and actual authorized GitHub publication have not been verified. Python AST retrieval is heuristic; other languages have diff/chunk support but not language-specific semantic retrieval. Investigation uses a second opinion on bounded original evidence, not unrestricted retrieval or execution. Human review and explicit authorization remain necessary for publication. There is no automatic PR bot deployment.
