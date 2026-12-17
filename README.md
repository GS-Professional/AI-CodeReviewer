# AI-CodeReviewer

**Repository-aware, evidence-grounded AI code review.**

AI-CodeReviewer is an experimental Python CLI for reviewing changes between two Git commits with an OpenAI-compatible language model. Instead of sending an entire repository to a model, it selects bounded diffs and relevant source context, validates findings against changed lines, and produces a structured report with explicit coverage and provenance.

The reviewer combines deterministic Git, Python AST and language-neutral source analysis with optional specialist model passes, a bounded tool-guided repository investigation, and human-controlled GitHub pull-request publishing. It preserves rejected and uncertain claims for inspection rather than treating model agreement as proof.

**Status:** v1.0.0 — locally validated engineering release spanning all four phases. Real-provider effectiveness, independent challenge adjudication and authorized remote publishing remain separate acceptance gates.

## Why this project?

A diff-only reviewer may miss a regression caused by a changed function's callers, an inherited method, or a test that documents an assumption. Conversely, sending indiscriminate context can increase cost and produce misleading findings. This project explores bounded, revision-aware retrieval and measurable review quality while preserving a simple diff-only baseline for comparison.

## Features

| Capability | Implementation |
| --- | --- |
| Git ingestion | Resolve immutable base/head commits; track added and removed lines |
| Review strategies | Whole-file diff, bounded chunks, repository-aware context |
| Python source analysis | AST-based definitions, imports, explicit re-exports and call resolution |
| Multilingual context | Opt-in bounded lexical evidence and structural function/call candidates for JS/TS and C-family source |
| Call graph heuristics | Constructors, annotations, self/cls, inherited methods and zero-argument super |
| Related tests | Direct call or one intermediate helper; never executes reviewed tests |
| Evidence validation | Strict finding schema, changed-line anchors, optional exact source citations |
| Source integrity audit | Recheck citation digests and supporting Git blobs offline |
| Resource limits | Patch, context, source scan, request, output and retry budgets |
| Privacy | Explicit permission for diff/context transmission; best-effort sensitive-content filtering |
| Evaluation | Pinned pilot and historical challenge cases, executable paired fixtures, comparison, human adjudication and a quality gate |
| Specialist review | Correctness, interface contracts, reliability and testing perspectives |
| Investigation | Bounded second opinion, optional model-directed read-only repository exploration, verified additional citations and conservative duplicate grouping |
| GitHub integration | Live PR snapshot review, audited hash-approved preview and explicit non-blocking inline PR review |
| Readable reports | Markdown review summaries and optional severity-based exit policy |
| Developer feedback | Report-bound human judgments and useful-finding rate |

## Architecture

```mermaid
flowchart TD
    A["CLI or evaluation runner"] --> B["Resolve base and head commits"]
    B --> C["Read bounded Git patches"]
    C --> D{"Eligible and within limits?"}
    D -->|No| K["Record skipped file"]
    D -->|Yes| E{"Review strategy"}
    E -->|Diff| F["Whole-file patch"]
    E -->|Chunked| G["Bounded patch planner"]
    E -->|Context| G
    G --> H{"Retrieve context?"}
    H -->|Yes| I["Pinned AST, structural or lexical context"]
    H -->|No| J["Build review prompt"]
    I --> J
    F --> J
    J --> L["OpenAI-compatible model adapter"]
    L --> M{"Validate findings"}
    M -->|Retry available| L
    M -->|Accepted or exhausted| N["Aggregate findings and coverage"]
    K --> N
    N --> O["JSON report"]
    O --> P["Offline citation audit"]
    O --> Q["Evaluation and human adjudication"]
```

### Specialist review and pull-request delivery

```mermaid
flowchart TD
    A["Pinned Git revisions"] --> B["Shared diff and source retrieval"]
    B --> C["Correctness specialist"]
    B --> D["Contract specialist"]
    B --> E["Reliability specialist"]
    B --> F["Testing specialist"]
    C --> G["Citation-validated candidates"]
    D --> G
    E --> G
    F --> G
    G --> H["Exact claim grouping"]
    H --> I["Bounded evidence investigation"]
    I --> J["Supported suggestions"]
    I --> K["Rejected, uncertain and duplicate claims"]
    J --> L["Offline replay and PR anchor validation"]
    L --> M["Inspect preview and approve hash"]
    M --> N["GitHub COMMENT review"]
    J --> O["Human feedback"]
```

All specialists and the investigator use one model adapter and shared request budget. Each specialist gets its own revision-pinned retrieval index and independently validated report. The investigator challenges candidates against the actual initial request; it may reject claims, mark them uncertain or group same-anchor duplicates. Raw candidates, occurrences, decisions and budgets are retained. No reviewed code is executed.

### Repository context

```mermaid
flowchart LR
    A["Changed lines"] --> B["Base revision: LEFT"]
    A --> C["Head revision: RIGHT"]
    B --> D["Read pinned source blobs"]
    C --> D
    D --> E["AST or structural/lexical index"]
    E --> F["Enclosing definitions and callees"]
    E --> G["Reverse caller index"]
    G --> H["Direct and one-helper tests"]
    F --> I["Context budget and provenance"]
    G --> I
    H --> I
    I --> J["Review request"]
```

The planner preserves original line numbers. Optional syntax-aware splitting prefers Python definition and statement boundaries, falling back to ordinary splitting when a candidate worsens definition fragmentation or exceeds limits. Context retrieval uses the correct Git revision for each side, never the current working tree. Static inference is intentionally conservative: unresolved, ambiguous or unsupported constructs can fall back to diff-only review.

Each response must satisfy the finding schema and point to a changed line in its own patch. With citation verification enabled, the model must also quote the exact changed source line; up to three supporting lines may be cited from context supplied to that request. Reports retain hashes and coordinates rather than storing separate quote fields. Model reasoning itself still requires independent judgment.

See [detailed architecture](docs/ARCHITECTURE.md) for retrieval algorithms, dispatch, scan budgets and fallback behavior.

## Quick start

Requirements: Python 3.11+, Git, and access to an approved OpenAI-compatible chat-completions endpoint. No third-party Python runtime dependencies are required.

```sh
git clone https://github.com/GS-Professional/AI-CodeReviewer.git
cd AI-CodeReviewer
python -m pip install -e .
python -m unittest discover -s tests -v
ai-review --help
```

### Baseline review

```sh
ai-review HEAD~1 HEAD --repo /path/to/repo \
  --endpoint http://localhost:11434/v1/chat/completions \
  --model YOUR_MODEL --allow-send-code > review.json
```

The endpoint must already be running. For an approved HTTPS provider, set the environment variable `REVIEW_API_KEY` if required. Do not put API keys into the repository.

### Repository-aware review

```sh
ai-review HEAD~1 HEAD --repo /path/to/repo \
  --strategy context --syntax-aware --include-callers \
  --include-tests --test-depth 2 --verify-citations \
  --endpoint http://localhost:11434/v1/chat/completions \
  --model YOUR_MODEL --allow-send-code --allow-send-context > review.json
```

| Option | Purpose |
| --- | --- |
| `--strategy diff` | Default: one whole patch per eligible file |
| `--strategy chunked` | Split large patches into bounded requests |
| `--strategy context` | Add selected source context to patch chunks |
| `--lexical-context` | Add source windows and literal references for non-Python files |
| `--syntax-aware` | Prefer definition and statement boundaries |
| `--include-callers` | Retrieve resolved caller examples |
| `--include-tests` | Retrieve related full test definitions |
| `--test-depth 2` | Permit one helper between test and target; default is direct calls |
| `--verify-citations` | Require exact changed-line quotes and validate optional support |
| `--structured-context` | Add named definitions and call-shape candidates for JS/TS and C-family files |

Context retrieval requires separate consent because unchanged source can be transmitted. Syntax-aware planning in chunked mode keeps planning source local.

### Specialist review

```sh
ai-review-panel HEAD~1 HEAD --repo /path/to/repo \
  --roles correctness contracts reliability testing \
  --strategy context --syntax-aware --include-callers --include-tests \
  --endpoint http://localhost:11434/v1/chat/completions \
  --model YOUR_MODEL --allow-send-code --allow-send-context \
  --structured-context --explore-rounds 2 \
  --max-requests 100 --max-investigations 32 > panel.json
```

Citation verification is mandatory in panel mode. Use `--strategy diff` to avoid transmitting extra context. The logical call cap and HTTP attempt cap both apply across the run. A malformed verdict or exhausted budget leaves candidates unverified and returns exit code 2; uncertain or rejected verdicts remain visible but are not promoted to the final findings. With `--explore-rounds 1..4`, an investigator may request more evidence from either pinned commit using three read-only operations: list eligible paths, read up to 60 source lines, or search for an exact identifier. The same logical/HTTP budgets apply; at most 128 tool calls and 64 source blobs are allowed across an investigation run. The report records each operation and result digest, plus checked line citations, not raw tool result contents. Offline audit reproduces the operations and verifies citations. This is an agentic evidence-gathering loop, not shell access or independent proof. The default of zero extra rounds retains the original second-opinion mode. Additional source transmission always requires context consent.

For non-Python files, lexical context finds bounded source windows and literal references. Structured context adds balanced-token definition regions and named call candidates for JavaScript, TypeScript and C-family files (including Java and C#), with lexical fallback. These are conservative heuristics, not compiler-level symbol binding or guaranteed call graphs. Python retains its AST analysis.

### GitHub pull-request review

Use a trusted local clone containing the current PR base tip and head commits with their history. The local checkout need not be switched to the PR branch. For a public repository, anonymous API reads are supported. For private repositories, use a narrowly scoped GitHub token in the `GITHUB_TOKEN` environment variable. The read-only workflow resolves the live PR, computes the unique merge base and runs the reviewer directly:

```sh
ai-review-pr OWNER/REPO 123 --repo /path/to/repo \
  --strategy context --syntax-aware --include-callers --include-tests \
  --structured-context --explore-rounds 2 \
  --endpoint http://localhost:11434/v1/chat/completions \
  --model YOUR_MODEL --allow-send-code --allow-send-context > panel.json
```

The command never fetches or checks out code itself. If the required objects are missing, obtain them from your trusted remote and rerun; the command rechecks PR revisions after inference and returns a report bound to the reviewed PR snapshot. Alternatively, generate a citation-enabled report from the exact merge base and head with the ordinary review CLI.

Prepare a read-only preview:

```sh
ai-review-github panel.json OWNER/REPO 123 --repo /path/to/repo > preview.json
```

Read the entire preview before approving it: both source snippets and model-generated explanations can disclose sensitive information. Only after reviewing the exact comments, copy the `plan_sha256` from the preview and run:

```sh
ai-review-github panel.json OWNER/REPO 123 --repo /path/to/repo \
  --publish --approve-plan APPROVED_PLAN_SHA256
```

The publisher re-audits the report, checks the live PR merge base and head, and verifies each comment against GitHub's patch text. It will not publish incomplete reports, stale revisions, unsupported anchors or potentially sensitive comments. It sends one non-blocking COMMENT review (not an approval or request for changes), checks prior report and content review markers (including repeated identical comments from a new report), and does not retry an ambiguous write. Draft PRs can be reviewed locally but cannot be previewed for publication or published. Preview requires read access; publication requires an authorized token with pull-request write access. There is an unavoidable race between the final live PR check and the API write; the review is explicitly pinned to the inspected head commit. Concurrent independent publishers can also race. No GitHub Actions or automatic checkout of untrusted PR code is required.

### Human-readable review and local policy

```sh
ai-review-report panel.json > review.md
ai-review-report panel.json --fail-on high
```

The renderer summarizes findings, immutable revisions, coverage and uncertainty without another model request. Exit codes are 0 for a complete report meeting the requested policy, 1 for a complete report with a supported finding at or above the threshold, and 2 for an incomplete report. These are local policy signals, not automatic PR blocking or a guarantee that code is correct.

### Developer feedback

```sh
ai-review-feedback panel.json > feedback.json
# Fill each judgment's status (valid, false_positive, uncertain, duplicate) and rationale.
ai-review-feedback panel.json feedback.json
```

Feedback is local, bound to the exact report and findings, and measures only emitted suggestions, not recall.

### Offline source audit

```sh
python -m reviewer.audit review.json --repo /path/to/repo
```

For citation-enabled CLI reports, this checks anchor digests against the actual diff between the pinned commits and supporting lines against the revision-specific Git blobs. It also reconstructs ordinary chunk plans from pinned diffs and checks that each anchor belongs to the cited chunk, comparing recorded patch digests, lengths and line counts. For syntax-aware partitions actually changed by AST hints, the audit checks recorded linkage only and reports `unreplayed_chunk_anchors` separately. Add `--require-chunk-replay` to reject such findings. Add `--replay-review --require-chunk-replay` to rerun the original planner and context index on the pinned commits, including AST-adjusted chunks, and fail on any recorded plan, snippet metadata, caller-scan or anchor mismatch. Replay regenerates initial request inputs using the same review code and compares recorded metadata, not a stored prompt hash or provider receipt. It does not call a model, execute repository code, authenticate the report, or establish that a finding is correct. An empty report checks zero citations.

## Review output and limits

| Report field | Meaning |
| --- | --- |
| `base`, `head` | Immutable Git commit identifiers |
| `strategy` and feature flags | Selected review configuration |
| `findings` | Validated path, side, line, category, severity, message and evidence |
| `citations` (optional per finding) | Patch and line hashes plus supporting source provenance |
| `coverage` | Reviewed, skipped or failed files and optional chunk-level metadata |
| `caller_scan` | Scan counts and limits for caller/test retrieval |
| `usage`, `limits` | Provider usage and configured resource limits |
| `complete` | Whether every file completed review |

Exit code 0 indicates every file completed review; 2 with a JSON report indicates at least one skipped or failed file. Completion does not imply that all defects were detected.

Default limits are 24,000 patch characters, 6,000 extra context JSON characters, 100 HTTP requests per run and 2,048 requested output tokens per call. Splitting and retries can increase model calls. Provider usage can be unavailable.

Only review approved repositories with trusted local Git configuration. Diffs, snippets and even report explanations can contain sensitive source. Filtering is best effort; prompts treat code as untrusted data, but this is not a security sandbox or a guarantee against prompt injection. The review engine never edits files, imports reviewed code or executes reviewed tests. Only the explicit GitHub publishing command posts comments after preview approval.

## Project structure

```text
AI-CodeReviewer/
├── src/reviewer/
│   ├── cli.py              # Command-line entry point
│   ├── options.py          # Shared strategy and consent options
│   ├── diff.py             # Bounded Git ingestion and line mapping
│   ├── chunks.py           # Patch partitioning
│   ├── context.py          # Source retrieval and context packing
│   ├── _symbols.py         # Python AST symbol analysis
│   ├── callers.py          # Reverse call and test index
│   ├── inheritance.py      # Static method resolution
│   ├── baseline.py         # Review orchestration and retries
│   ├── panel.py            # Specialist routing, investigation and grouping
│   ├── repository.py       # Read-only repository tools and multilingual context
│   ├── explore.py          # Tool-guided evidence loop and offline replay
│   ├── pr.py               # Live PR snapshot review orchestration
│   ├── github.py           # Audited PR preview and explicit publication
│   ├── feedback.py         # Report-bound developer feedback
│   ├── model.py            # HTTP model adapter and usage tracking
│   ├── privacy.py          # Sensitive-content checks
│   ├── schema.py           # Finding contract
│   ├── citations.py        # Exact quote verification
│   ├── audit.py            # Offline source integrity audit
│   ├── replay.py           # Offline review-plan and context replay
│   ├── benchmark.py        # Executable paired development fixtures
│   ├── compare.py          # Manifest-bound report comparison
│   ├── identity.py         # Reproducible fingerprints
│   ├── evaluate.py         # Benchmark runner
│   ├── metrics.py          # Exact-location metrics
│   ├── adjudicate.py       # Human judgment and scoring
│   ├── structural.py       # Bounded multilingual definition/call candidates
│   ├── gate.py             # Manifest-bound empirical acceptance gate
│   └── report.py           # Markdown review and severity policy
├── tests/                  # Unit and integration regressions
├── scripts/                # Offline pilot and retrieval checks
├── evaluation/             # Pinned fixtures and protocol
├── docs/                   # Architecture and status
└── pyproject.toml
```

## Implementation tracker

Status reflects engineering implementation, not validated model quality.

| Phase / milestone | Status | Scope |
| --- | --- | --- |
| 1. Git ingestion and diff baseline | Implemented | CLI, adapter, validation, coverage, budgets |
| 1. Evaluation foundation | Implemented | Pilot manifests, exact-location metrics, adjudication, offline control |
| 1. Empirical research gate | Implemented; acceptance not yet met | Historical challenge, explicit thresholds; independent judgments and live evaluation required |
| 2. Bounded diff and syntax-aware chunking | Implemented | Preserve changed-line anchors and fallback |
| 2. Repository context | Implemented | Python definitions and direct callees, revision-pinned provenance |
| 2. Caller and inheritance lookup | Implemented | Static reverse index, instances, C3 method resolution |
| 2. Related test retrieval | Implemented | Direct and one-helper static links |
| 2. Evidence verification | Implemented, opt-in | Exact quotes, optional support, bounded retry |
| 2. Offline citation audit | Implemented | Anchor and supporting source integrity checks; ordinary chunk reconstruction |
| 2. Full planning and context replay | Implemented; local integration tested | Opt-in offline replay of AST-adjusted partitions, retrieval metadata and all file coverage |
| 2. Executable development benchmark | Implemented, locally tested | 12 paired scenarios; 24 cases with optional JavaScript/C++ fixtures; oracles outside reviewed histories |
| 2. Report comparison | Implemented, locally tested | Recomputed exact-location metrics, common completed subset, clean alerts and pair success |
| 2. Multilingual context | Implemented; locally tested | Bounded source windows and literal cross-file references for supported text formats |
| 2. Structural multilingual retrieval | Implemented; locally tested | Balanced-token named definitions and call candidates; lexical fallback, not full semantic resolution |
| 2. Repository-disjoint historical challenge | Implemented; locally preflighted | 11 pinned cases, seven designated defects, three repositories; independent adjudication and live evaluation pending |
| 3. Specialist review | Implemented; local integration tested | Four roles, shared budgets, original reports and exact groups |
| 3. Investigation and deduplication | Implemented; local integration tested | Bounded second opinion and same-anchor semantic duplicate decisions; optional read-only exploration |
| 3. Tool-directed exploration and evidence replay | Implemented; locally tested | Pinned file listing, line reads, symbol search, verified evidence and replayable trace |
| 3. Panel evaluation | Implemented; local integration tested | Panel-compatible scoring, comparison, provenance and audit |
| 4. GitHub PR workflow | Implemented; local integration and public read smoke tested | Direct PR snapshot review, stale revision and patch validation, dry-run preview, explicitly approved COMMENT review, repeat-content guard |
| 4. Developer feedback and reporting | Implemented; locally tested | Report-bound judgments, Markdown summaries, severity policy |
| 4. Live deployment validation | Open | Real PR publication with an authorized token and provider; no automatic Actions deployment |

No completion percentage is assigned because the research and future integration milestones do not yet have comparable effort estimates.

## Evaluation and reproducibility

Local v1.0 validation passed all 209 regression/integration tests, all 36 authored oracle checks and offline controls for all 24 authored and 11 historical cases. A public PR snapshot/replay smoke test also succeeded with one intentionally skipped sensitive-looking test fixture (30/31 files reviewed, incomplete report). Detailed results and limitations are in [release validation](docs/RELEASE_VALIDATION.md#v10-local-validation). No GitHub Actions or live inference were used.

The current pilot comprises five development cases from three public Python repositories. Historical offline checks recorded:

| Check | Recorded result |
| --- | --- |
| Default-budget patch coverage | 9 files across all three strategies |
| 1,500-character patch limit | Chunked: 9 files / 28 simulated calls; diff: 3 files / 3 calls |
| Caller retrieval | 14 of 14 selected revision-specific examples |
| Related tests | 6 of 6 direct; 8 of 8 at depth two |
| Synthetic citation replay | 77 removed and 248 added lines; 41 supporting lines; 66 altered responses rejected and repaired |
| Live defect-detection accuracy | Not measured |

These are previous development/control results, not independent held-out performance claims. Synthetic citation checks are excluded from defect scoring.

After [fetching pinned public histories](evaluation/README.md#local-coverage-comparison), reproduce the offline checks:

```sh
python scripts/check_pilot.py --repositories ./repos --syntax-aware
python scripts/check_callers.py --repositories ./repos
python scripts/check_callers.py --repositories ./repos --tests-only
python scripts/check_callers.py --repositories ./repos --tests-only --test-depth 2
python scripts/check_citations.py --repositories ./repos
```

### Executable paired development benchmark

Generate eight Python scenarios (16 buggy/clean cases), or add four JavaScript/C++ scenarios with `--multilingual` (24 cases total; requires Node.js and g++), verify the three versions of each scenario against its regression oracle, and create immutable Git histories:

```sh
python -m reviewer.benchmark ./generated-benchmark --multilingual
python -m reviewer.evaluate ./generated-benchmark/manifest.json \
  --repositories ./generated-benchmark/repos --no-findings-control > diff-control.json
python -m reviewer.evaluate ./generated-benchmark/manifest.json \
  --repositories ./generated-benchmark/repos --strategy context \
  --syntax-aware --include-callers --no-findings-control > context-control.json
python -m reviewer.compare ./generated-benchmark/manifest.json diff-control.json context-control.json
```

The output directory must not already exist. The generator only executes its own fixed, authored regression code in fresh repositories. Oracles and labels are not committed into the reviewed histories. The expanded local generation run verified all 36 oracle executions: 12 base and 12 clean variants passed, and 12 defective variants failed their designated regression assertion or check. These are development fixtures, not independent test data, and offline controls do not demonstrate model accuracy. Comparison recomputes location scores, reports all cases and the common completed subset separately, and preserves usage and timing information.

Panel evaluation uses the same manifest with `--panel --verify-citations` (plus `--no-findings-control` for the offline negative comparator). Reports can be compared to single-review reports through the same comparison command.

### Historical challenge and release-quality gate

The [challenge manifest](evaluation/challenge.json) contains 11 pinned cases from Jinja, Requests and Werkzeug, distinct from the original pilot repositories. The [provenance table](evaluation/CHALLENGE_PROVENANCE.md) explains designated defect anchors and four paired fix-direction controls. It is not independently curated or certified free of training-data overlap.

```sh
python scripts/fetch_challenge.py ./challenge-repos
python -m reviewer.evaluate evaluation/challenge.json --repositories ./challenge-repos \
  --panel --strategy context --syntax-aware --structured-context --include-callers \
  --include-tests --explore-rounds 2 --no-findings-control > challenge-control.json
```

For a separately authorized live experiment, review the [evaluation procedure](evaluation/README.md#historical-challenge-and-quality-gate) and prepare human adjudications. Then use the gate:

```sh
ai-review-gate evaluation/challenge.json live.json judgments.json \
  --development-manifest evaluation/pilot.json \
  --development-manifest ./generated-benchmark/manifest.json \
  --attest-independent-adjudication
```

Default targets: at least 10 cases, three disjoint repository aliases, seven known defects, 90% complete-case coverage, 70% known-defect recall and 70% unique useful-finding rate. The gate refuses offline controls, absent provider usage, overlapping development manifests and absent independence attestation. These thresholds are configurable engineering acceptance targets, not statistical guarantees. Only attest independence when it is true.

## Further documentation

- [Architecture and implementation details](docs/ARCHITECTURE.md)
- [Evaluation protocol and historical results](evaluation/README.md)
- [Phase 1 status and research gate](docs/PHASE1_STATUS.md)
- [Local release validation](docs/RELEASE_VALIDATION.md)
