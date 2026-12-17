# AI-CodeReviewer

**Repository-aware, evidence-grounded AI code review for Git repositories and GitHub pull requests.**

AI-CodeReviewer is an agentic code review engine that analyzes code changes in the context of the repository they belong to. It combines deterministic source analysis with large language models (LLMs) to identify potential bugs, broken contracts, regressions and missing tests — then checks that its findings are grounded in the actual changed lines and supporting source.

Instead of giving an LLM an entire repository or an isolated diff, the engine retrieves a bounded set of relevant definitions, callers and tests from the exact revisions being reviewed. An optional panel of specialist reviewers investigates and consolidates findings before a human decides whether to publish them to GitHub.

**Version:** 1.0.0 · **Runtime:** Python 3.11+ · **Interface:** CLI · **Integration:** Git and GitHub

The engineering implementation spans all four planned phases and is locally tested. Real-model effectiveness and authorized live review publication are separate, outstanding acceptance tests.

## The problem

Code reviews are often limited to the lines visible in a pull request. A small change can break another part of a codebase without looking suspicious in the diff itself. For example, changing a function from milliseconds to seconds might violate the expectations of its callers or existing tests.

A conventional diff-only AI reviewer can miss those relationships. Sending every file to a model is also inefficient and can expose unnecessary source. AI-CodeReviewer addresses this by separating deterministic context selection, model reasoning, evidence checks and publication.

| Design goal | Approach |
| --- | --- |
| Understand changes in context | Retrieve relevant source from the exact base and head commits |
| Produce actionable feedback | Anchor findings to a file, side and changed line, with severity and evidence |
| Reduce unsupported claims | Verify exact source citations and investigate specialist findings |
| Keep review costs bounded | Limit patch size, extra context, tool rounds, requests and retries |
| Make results reproducible | Record revision identities, coverage, evidence fingerprints and review settings |
| Keep developers in control | Require explicit source consent and approval before posting PR comments |

## Features

- **Git-native reviewing:** Compare any two Git revisions or review a live pull-request snapshot from a trusted local clone.
- **Multiple review strategies:** Whole-file diffs, bounded patch chunks and repository-aware review.
- **Repository intelligence:** Python AST definitions, imports, method resolution, callers and related tests; lexical and structural context for supported non-Python files.
- **Specialist agents:** Correctness, interface contracts, reliability and testing roles with a shared inference budget.
- **Evidence investigation:** Optional read-only tool use to inspect more relevant code before retaining, rejecting or grouping candidate findings.
- **Verifiable reports:** Exact changed-line anchors, source citations, offline replay, explicit coverage and Markdown summaries.
- **GitHub integration:** Read-only PR review, audited comment preview and explicitly approved non-blocking inline comments.
- **Evaluation framework:** Authored regression fixtures, historical defect cases, baseline comparisons, human judgments and a configurable quality gate.

## Architecture

### 1. System overview

```mermaid
flowchart TD
    A["Git commits or GitHub PR"] --> B["Git ingestion and revision resolver"]
    B --> C["Patch planner and privacy filter"]
    C --> D["Repository context engine"]
    C --> E["Review orchestrator"]
    D --> E
    E --> F["OpenAI-compatible model adapter"]
    F --> G["Citation and finding validation"]
    G --> H["Investigation and consolidation"]
    H --> I["Structured JSON report"]
    I --> J["Markdown summary"]
    I --> K["Offline evidence audit"]
    I --> L["GitHub preview and approved publication"]
    I --> M["Evaluation and human feedback"]
```

The engine keeps repository access and source verification local. Only explicitly permitted, bounded review inputs are passed to the configured model endpoint. The model is responsible for reasoning about potential problems, not for establishing the identity of source or authorizing tool actions.

### 2. Building repository-aware context

```mermaid
flowchart TD
    A["Changed-line anchors"] --> B["Base commit source"]
    A --> C["Head commit source"]
    B --> D["Revision-pinned Git blobs"]
    C --> D
    D --> E{"Source language"}
    E -->|Python| F["AST and symbol index"]
    E -->|JS TS and C-family| G["Optional structural index"]
    E -->|Other supported text| H["Optional lexical index"]
    F --> I["Definitions, callees, callers and related tests"]
    G --> J["Named definition and call candidates"]
    H --> K["Source windows and identifier references"]
    I --> L["Bounded context with provenance"]
    J --> L
    K --> L
    L --> M["Review prompt with changed lines"]
```

Git provides the authoritative base and head source. Python uses static AST analysis, including conservative handling of imports, class hierarchy, constructor calls, annotations and inherited methods. Related tests can be retrieved through direct calls or one intermediate helper.

For JavaScript, TypeScript and C-family files, the optional structural index recognizes common function, arrow-function and method shapes. Lexical context provides a fallback when structural analysis is unavailable. These are candidates rather than compiler-resolved call edges. Unsupported or ambiguous source can fall back to a diff-only review.

### 3. Specialist and investigation pipeline

```mermaid
flowchart TD
    A["Bounded patch and relevant context"] --> B["Correctness reviewer"]
    A --> C["Contracts reviewer"]
    A --> D["Reliability reviewer"]
    A --> E["Testing reviewer"]
    B --> F["Validate schema and exact citations"]
    C --> F
    D --> F
    E --> F
    F --> G["Group matching candidate claims"]
    G --> H["Investigator"]
    H --> I{"More evidence needed?"}
    I -->|Yes within budget| J["Read-only repository tools"]
    J --> H
    I -->|Final verdict| K["Validate investigation evidence"]
    K --> L["Supported findings"]
    K --> M["Rejected, uncertain and duplicate claims"]
    L --> N["Panel report"]
    M --> N
```

Each specialist uses the same configured model adapter with a different role prompt. Their outputs are validated independently, then matching claims are grouped. The investigator can request a bounded file listing, a source line range or an exact-identifier search from either pinned revision. It cannot invoke shell commands, edit files, fetch arbitrary URLs or execute reviewed code.

Only supported findings are promoted to the final panel findings; uncertain, rejected and duplicate claims remain inspectable. A second model pass is useful for checking evidence but is not independent proof that a defect exists.

## How the review engine is implemented

| Layer | Implementation | Main modules |
| --- | --- | --- |
| Input | Resolve immutable commit IDs, collect Git patches and map added/removed lines | `diff.py`, `pr.py` |
| Planning | Split oversized patches, preserve line anchors, prefer Python syntax boundaries when enabled | `chunks.py`, `baseline.py` |
| Retrieval | Select revision-pinned definitions, calls, tests and relevant source windows under a context budget | `context.py`, `_symbols.py`, `callers.py`, `inheritance.py`, `structural.py`, `repository.py` |
| Inference | OpenAI-compatible HTTP chat completions adapter, resource budgets and retry handling | `model.py`, `panel.py` |
| Investigation | Group candidates and optionally explore extra source with validated read-only tools | `panel.py`, `explore.py` |
| Verification | Validate schema, changed-line membership, exact evidence and source fingerprints; reconstruct review inputs offline | `schema.py`, `citations.py`, `audit.py`, `replay.py` |
| Delivery | Generate JSON and Markdown, bind feedback to the report, preview and explicitly publish GitHub comments | `report.py`, `feedback.py`, `github.py` |
| Evaluation | Generate paired regression fixtures, compare review methods, adjudicate findings and check quality targets | `benchmark.py`, `evaluate.py`, `compare.py`, `metrics.py`, `adjudicate.py`, `gate.py` |

All modules live in `src/reviewer/`. The runtime uses Python's standard library and Git; it has no third-party Python runtime dependencies. The full technical design, resource limits and fallback rules are documented in [Architecture](docs/ARCHITECTURE.md).

### Review strategies

| Strategy | Model input | Best use |
| --- | --- | --- |
| `diff` | Whole eligible file patch | Baseline and small changes |
| `chunked` | Bounded patch chunks | Large changes requiring predictable request sizes |
| `context` | Patch chunks plus relevant repository source | Cross-file regressions and contract changes |

The default patch budget is 24,000 characters per request, with up to 6,000 additional context characters in context mode. The default run budget is 100 HTTP requests and 2,048 requested output tokens per call. These limits are configurable. Skipped files, exhausted limits and failed responses are recorded rather than silently treated as successful review.

## Getting started

### Prerequisites

- Python 3.11 or later and Git.
- A running, approved OpenAI-compatible chat-completions endpoint for an actual AI review.
- A trusted local clone of the repository to review.

The unit tests, fixture benchmarks and offline audit do not need a model API key.

```sh
git clone https://github.com/GS-Professional/AI-CodeReviewer.git
cd AI-CodeReviewer
python -m pip install -e .
python -m unittest discover -s tests -v
```

### Run a review

Use a running local endpoint or an approved provider. Replace `YOUR_MODEL` and the endpoint with the values appropriate for your environment. For providers that require authentication, configure `REVIEW_API_KEY` in the environment; never commit an API key.

```sh
ai-review HEAD~1 HEAD --repo /path/to/repo \
  --strategy context --syntax-aware --include-callers --include-tests \
  --test-depth 2 --structured-context --verify-citations \
  --endpoint http://localhost:11434/v1/chat/completions \
  --model YOUR_MODEL --allow-send-code --allow-send-context > review.json
```

For a simple baseline, use `--strategy diff` and omit the context, syntax-aware and context-consent flags. For a specialist investigation, use `ai-review-panel` in place of `ai-review`, with the same context options and `--explore-rounds 2`. The panel uses all four specialist roles by default and always checks citations.

### Inspect the result

```sh
ai-review-report review.json > review.md
python -m reviewer.audit review.json --repo /path/to/repo \
  --replay-review --require-chunk-replay
```

A report records:

- Immutable base and head revisions, review settings and request usage.
- Findings with file, diff side, line number, category, severity, explanation and evidence.
- Citation fingerprints and supporting-source coordinates when citation checks are enabled.
- Per-file and per-chunk coverage, skipped or failed work, and completion status.
- Panel candidates, investigation decisions and tool traces when using specialist mode.

An optional local policy, `ai-review-report review.json --fail-on high`, returns 1 when a complete report contains a supported high or critical finding. It returns 2 when coverage is incomplete and 0 when a complete report satisfies the selected severity policy. An empty or complete report does not establish that code is defect-free. Offline audit checks source integrity, not the truth of an AI inference.

## GitHub pull-request workflow

```mermaid
flowchart TD
    A["Open pull request"] --> B["Resolve live base and head"]
    B --> C["Check trusted local Git objects and merge base"]
    C --> D["Run review and recheck snapshot"]
    D --> E["Inspect report"]
    E --> F["Audit citations and live PR anchors"]
    F --> G["Generate comment preview"]
    G --> H{"Human approves exact plan hash?"}
    H -->|No| I["No comments posted"]
    H -->|Yes| J["Recheck PR and duplicate markers"]
    J --> K["Submit pinned COMMENT review"]
```

The reviewer does not automatically check out, fetch, execute, approve or merge PR code. Public repositories support anonymous reads; private reads require appropriate credentials. Writes require a narrowly scoped authorized `GITHUB_TOKEN` with PR write access.

```sh
ai-review-pr OWNER/REPO 123 --repo /path/to/repo \
  --strategy context --syntax-aware --include-callers --include-tests \
  --structured-context --explore-rounds 2 \
  --endpoint http://localhost:11434/v1/chat/completions \
  --model YOUR_MODEL --allow-send-code --allow-send-context > panel.json

ai-review-github panel.json OWNER/REPO 123 --repo /path/to/repo > preview.json
```

Inspect the entire preview, including its source and model-generated text. To explicitly publish the approved comments, supply its `plan_sha256`:

```sh
ai-review-github panel.json OWNER/REPO 123 --repo /path/to/repo \
  --publish --approve-plan APPROVED_PLAN_SHA256
```

The publisher refuses incomplete or stale reports, draft PRs, unsupported anchors and potentially sensitive comments; it checks duplicate review markers and pins the non-blocking COMMENT review to the inspected head. A race between the final check and API write remains possible. No automatic PR approval or blocking review is issued.

## Evaluation and verification

The project evaluates the review pipeline separately from the quality of the language model. Tests exercise actual Git objects, chunking, context retrieval, citations, investigation, replay, local HTTP transport and mocked GitHub publishing.

### Local v1.0 validation

| Check | Result |
| --- | --- |
| Unit and integration suite | 209/209 passed |
| Authored multilingual regression oracles | 36/36 expected outcomes |
| Authored benchmark: single and panel controls | 24/24 cases completed in each |
| Historical challenge: single and panel controls | 11/11 cases completed in each |
| Benchmark comparisons and quality gate | Control comparisons succeeded; quality gate correctly rejected the offline control |
| Public PR read and replay smoke test | 30/31 files reviewed; one sensitive-looking fixture skipped, report correctly incomplete |
| Package installation, compilation and CLI checks | Passed |

All recorded tests were run locally, without reliance on GitHub Actions. The no-findings controls made zero inference requests; their completion rates demonstrate engineering coverage, not defect-detection accuracy.

### Reproduce the benchmark

```sh
python -m reviewer.benchmark ./generated-benchmark --multilingual
python -m reviewer.evaluate ./generated-benchmark/manifest.json \
  --repositories ./generated-benchmark/repos --no-findings-control > diff-control.json
python -m reviewer.evaluate ./generated-benchmark/manifest.json \
  --repositories ./generated-benchmark/repos --panel --strategy context \
  --syntax-aware --structured-context --include-callers --include-tests \
  --no-findings-control > panel-control.json
python -m reviewer.compare ./generated-benchmark/manifest.json diff-control.json panel-control.json
```

The multilingual generator requires Node.js and g++ in addition to Python and Git. It executes only its own authored regression fixtures. The separate historical challenge uses pinned public Git objects from Jinja, Requests and Werkzeug, with seven designated defect anchors across 11 cases; it does not execute external project code.

The evaluation system measures exact-location matches, known-defect recall, clean-case alerts, pair success, coverage, usage and latency. Human adjudication distinguishes valid, novel, uncertain, false-positive and duplicate findings. The empirical quality gate requires live-model metadata, repository-disjoint supplied development manifests, independent adjudication attestation and configurable minimum coverage, recall and useful-finding rates.

See [Evaluation methodology](evaluation/README.md), [historical challenge provenance](evaluation/CHALLENGE_PROVENANCE.md) and [release validation](docs/RELEASE_VALIDATION.md) for reproducible procedures, thresholds and detailed results.

## Development status

| Phase | Engineering implementation | Validation |
| --- | --- | --- |
| 1. Baseline and evaluation foundation | Git ingestion, diff review, schema, budgets, pilot scoring | Implemented and locally tested |
| 2. Repository intelligence | Chunking, Python AST and multilingual context, callers, tests, citation checks and replay | Implemented and locally tested |
| 3. Agentic review | Specialist panel, investigation, duplicate grouping and evidence tools | Implemented and locally tested |
| 4. Developer workflow | PR snapshot review, preview and publication, Markdown, feedback and empirical gate | Implemented; locally tested, public read smoke tested |

### Outstanding acceptance criteria

- Measure recall, useful-finding rate, latency and cost with a real approved model endpoint.
- Evaluate on independently selected and adjudicated cases. The historical challenge is repository-disjoint from the original pilot but was curated during development and is not guaranteed to be outside any model's training data.
- Verify authorized remote PR comment publication on a suitable test PR.
- Improve multilingual semantic resolution beyond the existing structural and lexical heuristics as a future extension.

The first three are external quality or integration acceptance tests, not claims made by the v1.0 local validation.

## Repository structure

```text
AI-CodeReviewer/
├── src/reviewer/       # Review engine, CLI, Git and model adapters
├── tests/              # Unit, regression and integration tests
├── scripts/            # Pinned-history and offline retrieval checks
├── evaluation/         # Evaluation manifests, provenance and protocol
├── docs/               # Architecture and release validation
└── pyproject.toml      # Package metadata and CLI entry points
```

### CLI reference

| Command | Purpose |
| --- | --- |
| `ai-review` | Review a commit range |
| `ai-review-panel` | Run specialist review and investigation |
| `ai-review-pr` | Review an open GitHub PR snapshot |
| `ai-review-github` | Preview and explicitly publish a PR review |
| `ai-review-report` | Render Markdown and apply local severity policy |
| `ai-review-feedback` | Create or score report-bound developer judgments |
| `ai-review-gate` | Evaluate empirical release-quality targets |

Run any command with `--help` for its full option reference. Additional offline modules can be invoked with `python -m reviewer.audit`, `python -m reviewer.benchmark`, `python -m reviewer.evaluate`, `python -m reviewer.compare` and `python -m reviewer.adjudicate`.

## Privacy and limitations

Review only repositories you are authorized to analyze. Diff transmission requires `--allow-send-code`; retrieval of unchanged context and agent exploration also require `--allow-send-context`. Sensitive-content filtering and untrusted-source prompt handling are defensive measures, not a complete security sandbox or a guarantee against secrets leakage or prompt injection. Reports and previews may contain sensitive source or explanations.

AI-CodeReviewer is a developer-assistance tool, not a replacement for human code review, static analysis, regression testing or security review.

## Documentation

- [Architecture and implementation details](docs/ARCHITECTURE.md)
- [Evaluation methodology and reproduction](evaluation/README.md)
- [Historical challenge provenance](evaluation/CHALLENGE_PROVENANCE.md)
- [Local release validation](docs/RELEASE_VALIDATION.md)
- [Phase 1 development record](docs/PHASE1_STATUS.md)
