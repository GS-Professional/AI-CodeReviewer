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

# v0.3 local validation

Baseline: phase-2-citation-verification at 57c2a5c. All 59 tracked files matched their Git blob hashes before modification.

## Results

| Check | Result |
| --- | --- |
| Original v0.2 suite | 189/189 passed |
| Updated unit and integration suite | 201/201 passed |
| Added tests | 12/12 passed |
| Expanded authored fixtures | 12 paired scenarios, across Python, JavaScript and C++ |
| Regression oracles | 36/36 expected outcomes (12 base, 12 clean, 12 buggy) |
| Single-pass offline benchmark control | 24/24 complete; 24 calls |
| Four-role context/lexical/exploration-enabled offline control | 24/24 complete; 96 calls |
| Control report comparison | Passed |
| Editable installation and CLI help | Passed |

The new tests exercise actual Git objects, both-side path blocking, source and tool budgets, multilingual evidence retrieval, invalid requests, forged quotes, trace mutation, PR snapshot movement, incomplete GitHub file lists, duplicate comment fingerprints and a real local HTTP model transport with scripted responses. The benchmark executes only its own bundled regression fixtures and no external project code. The negative controls produce no findings, so the exploration loop is validated through the separate scripted integration tests rather than those controls.

Environment: Python 3.12.16, Git 2.56.1, Node.js 24.24.0 and g++ 14.2.0. No GitHub Actions were manually invoked; all validation was local.

## Reproduce

```sh
python -m pip install -e .
python -m unittest discover -s tests -v
python -m reviewer.benchmark ./generated-multilingual --multilingual
python -m reviewer.evaluate ./generated-multilingual/manifest.json --repositories ./generated-multilingual/repos --no-findings-control > single.json
python -m reviewer.evaluate ./generated-multilingual/manifest.json --repositories ./generated-multilingual/repos --panel --strategy context --include-callers --lexical-context --explore-rounds 2 --no-findings-control > panel.json
python -m reviewer.compare ./generated-multilingual/manifest.json single.json panel.json
```

## Scope and remaining validation

v0.3 closes the earlier engineering gaps for bounded model-directed exploration, non-Python lexical evidence and PR snapshot orchestration, with offline source replay. It intentionally does not execute reviewed code or offer arbitrary shell or network tools. Dedicated non-Python semantic analysis remains a possible extension. No real provider evaluation or authorized live GitHub review was performed; the deterministic loopback tests and mocked GitHub API do not demonstrate actual provider quality or remote publishing behavior. Independently curated held-out cases and live experiments remain research and deployment gates.

# v1.0 local validation

Baseline: phase-2-citation-verification at 15bd31f9df079b1a65f4867e0dcae011bff1ad89. This release consolidates the four engineering phases, adding structural context, a public historical challenge, explicit empirical gate, readable reports and read-only draft PR support.

| Check | Observed result |
| --- | --- |
| Full local regression and integration suite | 209/209 passed (8 new tests) |
| Authored multilingual regression oracles | 36/36 expected outcomes across 12 pairs |
| Authored single / panel offline controls | 24/24 and 24/24 complete; 24 and 96 control calls |
| Public historical challenge preflight | 11/11 cases, seven known-defect anchors on immutable Git diffs |
| Historical single / panel offline controls | 11/11 and 11/11 complete; 34 and 136 control calls |
| Manifest-bound comparisons | Both authored and historical comparisons completed |
| Empirical gate on historical negative control | Correctly refused: no live model, usage or independent attestation; recall and usefulness below targets |
| Live public PR #3 snapshot read | All 31 GitHub changed-file entries obtained; base/head binding verified before/after |
| Local review and replay of that snapshot | 30/31 files reviewed; 31 reconstructed units; sensitive-looking test fixture skipped, report correctly incomplete |
| Draft publication protection | Correctly refused; no remote review comments submitted |
| Compilation, editable installation, CLI help | Passed |

The historical challenge manifest fingerprint is `32e920812b7a4962eb061b845e20f192edce90239557f61f1958f387e1c63b3f`. Its three repositories are disjoint from the original pilot; the four reverse/forward pairs are controls based on actual existing Git object pairs. No upstream source was executed. The historical and authored evaluations used only the no-findings comparator, with zero inference requests; seven and twelve designated defects respectively remain intentionally undetected. These numbers are not actual AI recall.

The public PR smoke test used anonymous HTTPS API reads and previously fetched Git objects, without a model endpoint or GitHub write token. At the tested PR head, a test containing a deliberately sensitive-looking credential fixture was correctly omitted by the existing privacy filter. The gate and report renderer are also tested with deterministic synthetic artifacts and loopback transport. No GitHub Actions were used to validate the release.

Environment: Python 3.12.16, Git 2.56.1. Reproduce with the commands in [README](../README.md) and [evaluation protocol](../evaluation/README.md). An actual provider quality assessment, independent adjudication and authorized remote PR review publication remain external acceptance tests, not claims of this engineering release. Structural retrieval is heuristic rather than compiler-grade resolution; privacy filtering is best-effort and explicit approval remains necessary for transmitting source.
