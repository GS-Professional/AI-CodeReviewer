# AI-CodeReviewer

**Repository-aware, evidence-grounded AI code review.**

AI-CodeReviewer is an experimental Python CLI for reviewing changes between two Git commits with an OpenAI-compatible language model. Instead of sending an entire repository to a model, it selects bounded diffs and relevant source context, validates findings against changed lines, and produces a structured report with explicit coverage and provenance.

The long-term goal is an agentic reviewer that can investigate code across files, ground its conclusions in reproducible evidence, and eventually integrate with pull-request workflows. The current implementation is a deterministic review pipeline with optional repository retrieval and citation checking, not yet a fully autonomous multi-agent system.

**Status:** Phase 1 engineering foundation implemented; Phase 2 repository-aware review and evidence verification in progress. Live defect-detection quality is not yet established.

## Why this project?

A diff-only reviewer may miss a regression caused by a changed function's callers, an inherited method, or a test that documents an assumption. Conversely, sending indiscriminate context can increase cost and produce misleading findings. This project explores bounded, revision-aware retrieval and measurable review quality while preserving a simple diff-only baseline for comparison.

## Features

| Capability | Implementation |
| --- | --- |
| Git ingestion | Resolve immutable base/head commits; track added and removed lines |
| Review strategies | Whole-file diff, bounded chunks, repository-aware context |
| Python source analysis | AST-based definitions, imports, explicit re-exports and call resolution |
| Call graph heuristics | Constructors, annotations, self/cls, inherited methods and zero-argument super |
| Related tests | Direct call or one intermediate helper; never executes reviewed tests |
| Evidence validation | Strict finding schema, changed-line anchors, optional exact source citations |
| Source integrity audit | Recheck citation digests and supporting Git blobs offline |
| Resource limits | Patch, context, source scan, request, output and retry budgets |
| Privacy | Explicit permission for diff/context transmission; best-effort sensitive-content filtering |
| Evaluation | Pinned pilot cases, offline controls, location metrics and human adjudication |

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
    H -->|Yes| I["Revision-pinned Python AST and call index"]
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

### Repository context

```mermaid
flowchart LR
    A["Changed lines"] --> B["Base revision: LEFT"]
    A --> C["Head revision: RIGHT"]
    B --> D["Read pinned source blobs"]
    C --> D
    D --> E["Bounded Python AST index"]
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
| `--strategy context` | Add selected Python source to patch chunks |
| `--syntax-aware` | Prefer definition and statement boundaries |
| `--include-callers` | Retrieve resolved caller examples |
| `--include-tests` | Retrieve related full test definitions |
| `--test-depth 2` | Permit one helper between test and target; default is direct calls |
| `--verify-citations` | Require exact changed-line quotes and validate optional support |

Context retrieval requires separate consent because unchanged source can be transmitted. Syntax-aware planning in chunked mode keeps planning source local.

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

Only review approved repositories with trusted local Git configuration. Diffs, snippets and even report explanations can contain sensitive source. Filtering is best effort; prompts treat code as untrusted data, but this is not a security sandbox or a guarantee against prompt injection. The reviewer does not post comments, edit files, import reviewed code or execute reviewed tests.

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
│   └── adjudicate.py       # Human judgment and scoring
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
| 1. Empirical research gate | Open | Larger held-out dataset, independent judgments and live evaluation |
| 2. Bounded diff and syntax-aware chunking | Implemented | Preserve changed-line anchors and fallback |
| 2. Repository context | Implemented | Python definitions and direct callees, revision-pinned provenance |
| 2. Caller and inheritance lookup | Implemented | Static reverse index, instances, C3 method resolution |
| 2. Related test retrieval | Implemented | Direct and one-helper static links |
| 2. Evidence verification | Implemented, opt-in | Exact quotes, optional support, bounded retry |
| 2. Offline citation audit | Implemented | Anchor and supporting source integrity checks; ordinary chunk reconstruction |
| 2. Full planning and context replay | Implemented; integration validation pending | Opt-in offline replay of AST-adjusted partitions, retrieval metadata and all file coverage |
| 2. Executable development benchmark | Implemented, locally tested | Eight paired scenarios; 16 cases; regression oracles outside reviewed Git histories |
| 2. Report comparison | Implemented, locally tested | Recomputed exact-location metrics, common completed subset, clean alerts and pair success |
| 2. Broader retrieval and held-out evaluation | Pending | More languages, deeper/uncertain call resolution, independent held-out cases and live experiments |
| 3. Agentic review | Planned | Specialized reviewers, investigation and verification loops, semantic deduplication |
| 4. GitHub integration | Planned | PR review workflow, safe comment publishing and developer feedback |

No completion percentage is assigned because the research and future integration milestones do not yet have comparable effort estimates.

## Evaluation and reproducibility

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

Generate eight deliberately authored regression scenarios (16 buggy/clean cases), verify the three versions of each scenario against its regression oracle, and create immutable Git histories:

```sh
python -m reviewer.benchmark ./generated-benchmark
python -m reviewer.evaluate ./generated-benchmark/manifest.json \
  --repositories ./generated-benchmark/repos --no-findings-control > diff-control.json
python -m reviewer.evaluate ./generated-benchmark/manifest.json \
  --repositories ./generated-benchmark/repos --strategy context \
  --syntax-aware --include-callers --no-findings-control > context-control.json
python -m reviewer.compare ./generated-benchmark/manifest.json diff-control.json context-control.json
```

The output directory must not already exist. The generator only executes its own fixed, authored regression code in fresh repositories. Oracles and labels are not committed into the reviewed histories. A local generation run verified all 24 oracle executions; all eight clean changes passed and all eight defective changes triggered an assertion failure. These are development fixtures, not independent test data, and offline controls do not demonstrate model accuracy. Comparison recomputes location scores, reports all cases and the common completed subset separately, and preserves usage and timing information.

The next research milestone is a repository-disjoint held-out benchmark with executable regression controls, live inference under explicit authorization, independent adjudication, and measured useful-finding rate, recall, coverage, cost and latency.

## Further documentation

- [Architecture and implementation details](docs/ARCHITECTURE.md)
- [Evaluation protocol and historical results](evaluation/README.md)
- [Phase 1 status and research gate](docs/PHASE1_STATUS.md)
