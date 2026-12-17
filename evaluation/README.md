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

## Caller retrieval checks

```sh
python scripts/check_callers.py --repositories repos
```

The direct caller check uses five first-parent changes in the [caller manifest](callers.json) from the same public projects. Each expected use was checked against the source in both Git revisions. The script reviews each distinct commit pair once, with the labels withheld. It then compares seven expected call sites with the returned metadata. It never runs the upstream code or contacts a model.

| Change | Changed definition | Expected caller | Location on both revisions |
| --- | --- | --- | --- |
| [Click short help](https://github.com/pallets/click/commit/f67c2bb6c2f055c1c7a57cd46c3697fc26a7742e) | `_make_default_short_help` | `Command.get_short_help_str` | [src/click/core.py, line 1254](https://github.com/pallets/click/blob/f67c2bb6c2f055c1c7a57cd46c3697fc26a7742e/src/click/core.py#L1254) |
| [ItsDangerous exception chaining](https://github.com/pallets/itsdangerous/commit/fd08baf4409ecd8b23a977235ee0a36cb75d5037) | `base64_decode` | `JSONWebSignatureSerializer.load_payload` | [src/itsdangerous/jws.py, line 85](https://github.com/pallets/itsdangerous/blob/fd08baf4409ecd8b23a977235ee0a36cb75d5037/src/itsdangerous/jws.py#L85) |
| [MarkupSafe string type check](https://github.com/pallets/markupsafe/commit/7add29c77b088299841e1017a7cd2f96133a6659) | `escape` | `test_escape` | [tests/test_escape.py, line 32](https://github.com/pallets/markupsafe/blob/7add29c77b088299841e1017a7cd2f96133a6659/tests/test_escape.py#L32) |

The method checks also verify the receiver evidence. The MarkupSafe check verifies both ends of the multiline call. The two ItsDangerous subclasses share one changed parent method. Both must appear in the context, with the correct starting class, file and method resolution index.

| Change | Changed method | Expected caller | Location on both revisions | Evidence |
| --- | --- | --- | --- | --- |
| [Click context settings](https://github.com/pallets/click/commit/90a2973f85fffc4d8a20effb2bcdff3f394c5e62) | `CliRunner.invoke` | `test_runner` | [tests/test_testing.py, line 29](https://github.com/pallets/click/blob/90a2973f85fffc4d8a20effb2bcdff3f394c5e62/tests/test_testing.py#L29) | `constructor` |
| [MarkupSafe tag stripping](https://github.com/pallets/markupsafe/commit/df5d58175f4bef854fb673bdb321aea3aba21993) | `Markup.striptags` | `test_escaping` | [tests/test_markupsafe.py, lines 80–87](https://github.com/pallets/markupsafe/blob/df5d58175f4bef854fb673bdb321aea3aba21993/tests/test_markupsafe.py#L80-L87) | `inline_constructor` |
| [ItsDangerous exception chaining](https://github.com/pallets/itsdangerous/commit/fd08baf4409ecd8b23a977235ee0a36cb75d5037) | `Serializer.load_payload` | `JSONWebSignatureSerializer.load_payload` | [src/itsdangerous/jws.py, line 101](https://github.com/pallets/itsdangerous/blob/fd08baf4409ecd8b23a977235ee0a36cb75d5037/src/itsdangerous/jws.py#L101) | `super`, index 1 |
| [ItsDangerous exception chaining](https://github.com/pallets/itsdangerous/commit/fd08baf4409ecd8b23a977235ee0a36cb75d5037) | `Serializer.load_payload` | `URLSafeSerializerMixin.load_payload` | [src/itsdangerous/url_safe.py, line 50](https://github.com/pallets/itsdangerous/blob/fd08baf4409ecd8b23a977235ee0a36cb75d5037/src/itsdangerous/url_safe.py#L50) | `super`, index 1 |

The local check retrieved all 14 expected side-specific examples. It inspected 20 of 91 eligible Click files on each side, all 18 ItsDangerous files and all 11 or 12 MarkupSafe files depending on the revision pair. Call counts and retained sites have their own limits. These are development checks on selected callers. They cannot estimate exhaustive caller recall, false positives or model quality.

For an offline report showing the caller metadata on the original five cases, run the following command.

```sh
python -m reviewer.evaluate evaluation/pilot.json --repositories repos \
  --strategy context --include-callers --syntax-aware \
  --no-findings-control > caller-control.json
```

## Related test retrieval checks

```sh
python scripts/check_callers.py --repositories repos --tests-only
```

This check uses the three direct examples in [the caller manifest](callers.json) with a labelled `test_span` and no `via` field. It runs the offline control with `--include-tests` and compares the resulting metadata to the labels afterward. A match requires the full test range, the call range, the file, symbol, target and receiver evidence on the correct revision.

| Historical example | Expected test | Full definition | Matching call |
| --- | --- | ---: | ---: |
| [MarkupSafe string type check](https://github.com/pallets/markupsafe/blob/7add29c77b088299841e1017a7cd2f96133a6659/tests/test_escape.py#L9-L32) | `test_escape` | 9–32 | 32 |
| [Click context settings](https://github.com/pallets/click/blob/90a2973f85fffc4d8a20effb2bcdff3f394c5e62/tests/test_testing.py#L16-L31) | `test_runner` | 16–31 | 29 |
| [MarkupSafe tag stripping](https://github.com/pallets/markupsafe/blob/df5d58175f4bef854fb673bdb321aea3aba21993/tests/test_markupsafe.py#L77-L89) | `test_escaping` | 77–89 | 80–87 |

All six expected ranges matched across the base and head revisions. The first example includes the parameter values from the decorator. The other two include assertions beyond the call itself. These are selected development examples. The check does not execute upstream tests or measure live defect detection.

### Tests that call a helper

```sh
python scripts/check_callers.py --repositories repos --tests-only --test-depth 2
```

This check runs the three direct examples and a fourth [Click change](https://github.com/pallets/click/commit/9dd12077eed3eb331ee23cb94ac6f70895f0329a) with a 500-character patch limit. The small limit puts the edits to `CliRunner.invoke` and `CliRunner.get_default_prog_name` in separate chunks. That separation lets the check distinguish a test retrieved through the helper from one retrieved for an edit to the helper itself.

On both revisions, [test_runner at line 25](https://github.com/pallets/click/blob/9dd12077eed3eb331ee23cb94ac6f70895f0329a/tests/test_testing.py#L12-L27) calls `CliRunner.invoke`. Its [call at line 405](https://github.com/pallets/click/blob/9dd12077eed3eb331ee23cb94ac6f70895f0329a/src/click/testing.py#L405) reaches `CliRunner.get_default_prog_name`. The check compares both call ranges, receiver hints, the full test and helper ranges, and the helper’s revision-specific Git blob ID. All eight expected examples matched. At depth one on the same small patches, the changed program-name method had no matching test. This check establishes a static link only.

## Source citation replay

```sh
python scripts/check_citations.py --repositories repos
```

This offline control reads the five pinned pilot changes with a 500-character patch budget, syntax-aware splitting, caller retrieval and test depth two. It builds synthetic response quotes from the base and head Git blobs at the changed coordinates. It also samples the first nonblank context line available per request. The control appends extra text to one anchor quote in each response with findings, checks for a rejection, then submits the original records on retry.

| Local check | Result |
| --- | ---: |
| Removed lines matched | 77 |
| Added lines matched | 248 |
| Supporting lines matched | 41 |
| Altered responses rejected and repaired | 66 |
| Inference requests | 0 |

The script emits aggregate counts and the manifest fingerprint. The synthetic records exercise validation only. They are excluded from defect scoring. The ordinary no-findings control can also run with `--verify-citations`, but its empty responses cannot exercise quote matching.

For live comparisons, record `verify_citations`, validation attempts, citation errors, coverage and request usage. A model that omits required quotes can lose coverage or consume extra requests. Inspect the reasoning separately during adjudication.


## Executable paired development fixtures

```sh
python -m reviewer.benchmark ./generated-benchmark
```

The generator creates eight small, authored Python repositories with a base, clean-change and regression-change commit. It executes only the fixed fixture oracles in newly created directories, never third-party reviewed code. The base and clean versions must pass; the buggy version must fail a regression assertion. Unexpected exit codes and missing changed-line anchors reject fixture generation. The manifest and oracle-result file are outside the reviewed Git histories.

| Scenario | Regression |
| --- | --- |
| Page boundary | Off-by-one pagination |
| Cache scope | Namespace omitted from key |
| Empty average | Deleted empty-input return contract (LEFT anchor) |
| Mutable default | State shared across calls |
| Cross-file units | Incorrect conversion at unchanged caller |
| Interval end | Exclusive bound becomes inclusive |
| Inheritance contract | Case change breaks subclass assumption |
| Copy isolation | Caller-owned record mutated |

The 16 cases are development data; their authored labels are visible in this repository. The fixture oracle is narrow and does not prove that a clean change is defect-free. Local generation recorded 24 successful oracle checks (8 base passes, 8 clean passes, 8 expected assertion failures on buggy commits). Manifest fingerprints bind all subsequent reports. Commit metadata is fixed to make the generated histories reproducible.

Use the existing evaluator to generate diff, chunked or context reports, with `--no-findings-control` for offline smoke comparisons. Live inference needs the existing explicit source-transmission consent and a configured model endpoint.

```sh
python -m reviewer.compare ./generated-benchmark/manifest.json diff.json context.json
```

Comparison validates manifest and revision bindings and recomputes exact-location metrics from findings rather than trusting stored scores. It reports all cases and the subset completed by every supplied run. For complete clean cases it reports the alert rate; for complete pairs it counts a success when all labelled locations are found in the buggy change and the clean change receives no alerts. These are proxy measures, not semantic defect adjudication. A clean alert may be a genuine unlabelled issue. Whole-run usage and elapsed case times are reported without attributing token usage to the common subset. The human adjudication workflow remains necessary for model-quality claims.


## Specialist-panel comparison

Use the same pinned manifest and model configuration for the single-pass and panel experiments. Add `--panel` to the evaluation command; citation verification is mandatory in this mode. `--roles` selects the perspectives and `--max-investigations` bounds critique batches per case. The HTTP adapter shares its attempt budget across the benchmark; each case also has a bounded logical-call counter. A no-findings control remains available without inference.

```sh
python -m reviewer.evaluate ./generated-benchmark/manifest.json \
  --repositories ./generated-benchmark/repos --panel --strategy context \
  --no-findings-control > panel-control.json
python -m reviewer.compare ./generated-benchmark/manifest.json context-control.json panel-control.json
```

Score supported panel suggestions with the same exact-location proxy; the full per-role reports and unsupported groups are available for human analysis. Compare complete and incomplete cases without conflating patch coverage and investigation completion. No synthetic control establishes live model performance.


## Multilingual and exploration controls (v0.3)

The optional multilingual benchmark adds two JavaScript and two C++ paired scenarios to the original eight Python scenarios. The generator runs only authored fixtures, with Node.js and g++, and keeps the oracles outside the committed histories. It checks all 36 base/clean/buggy outcomes and writes a 24-case immutable manifest.

```sh
python -m reviewer.benchmark ./generated-multilingual --multilingual
python -m reviewer.evaluate ./generated-multilingual/manifest.json \
  --repositories ./generated-multilingual/repos --no-findings-control > single.json
python -m reviewer.evaluate ./generated-multilingual/manifest.json \
  --repositories ./generated-multilingual/repos --panel --strategy context \
  --include-callers --lexical-context --explore-rounds 2 --no-findings-control > exploration.json
python -m reviewer.compare ./generated-multilingual/manifest.json single.json exploration.json
```

The negative comparator produces no candidates, so it does not exercise additional read rounds. Dedicated integration tests use deterministic model responses to exercise actual read requests, source-line verification, trace replay and loopback HTTP transport. For live experiments remove the control flag and explicitly authorize diff and context transmission, provide a configured endpoint/model and compare matched configurations. These authored development cases are not independent or held-out model-quality evidence.

## Historical challenge and quality gate

The v1.0 [challenge](challenge.json) has 11 cases from three repositories distinct from the original pilot: three historical introductions and four reverse-fix/forward-fix pairs. The [provenance](CHALLENGE_PROVENANCE.md) records source commits and rationale. This set was curated during development; it is not independently adjudicated or guaranteed held out from pretraining. Fix-direction controls have no designated defect, not a guarantee of bug-free code.

Fetch pinned Git objects without checkout (a new destination is required):

```sh
python scripts/fetch_challenge.py ./challenge-repos
python -m reviewer.evaluate evaluation/challenge.json --repositories ./challenge-repos --strategy chunked --syntax-aware --no-findings-control > single.json
python -m reviewer.evaluate evaluation/challenge.json --repositories ./challenge-repos --panel --strategy context --syntax-aware --structured-context --include-callers --include-tests --explore-rounds 2 --no-findings-control > panel.json
python -m reviewer.compare evaluation/challenge.json single.json panel.json
python -m reviewer.adjudicate evaluation/challenge.json panel.json --template > control-judgments.json
ai-review-gate evaluation/challenge.json panel.json control-judgments.json --development-manifest evaluation/pilot.json
```

The final command is expected to return 2. The control deliberately produces no findings and no inference requests. To assess a live model, first obtain approval to send repository data to the chosen endpoint; run the same evaluation with the endpoint/model and required source-consent options instead of the control flag. Create the report-bound judgment template, have independent humans assess every finding and known-defect match, and pass the reviewed judgment file to the quality gate with every development manifest and the independence attestation if justified. Keep provider identity, run flags, actual cost and latency with the artifacts. Never substitute simulated responses for a live model experiment.

The gate requires a minimum number of cases, repository aliases and designated defects, plus minimum completed-case coverage, known-defect recall and unique useful-finding rate. It is not a proof of generalization. For genuine held-out evaluation, freeze code/thresholds and use independently selected cases not consulted during development.
