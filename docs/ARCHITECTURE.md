# Review architecture

The CLI and benchmark share Git ingestion, patch planning, optional context retrieval, and finding validation. The benchmark supplies only the two pinned commits to the reviewer. Expected locations and later fixes stay outside the prompt.

```mermaid
flowchart TD
    A["Resolve base and head commits"] --> B["Read bounded Git diffs"]
    B --> C{"Eligible patch?"}
    C -->|No| S["Record skipped file"]
    C -->|Yes| D{"Strategy"}
    D -->|diff| E["Check whole-file budget"]
    D -->|chunked or context| F["Partition hunks and verify anchors"]
    E -->|Too large| S
    F -->|Cannot fit| S
    F -->|context| G["Read Python definitions, callers and tests"]
    E -->|Fits| H["Request model review"]
    F -->|chunked| H
    G --> H
    H --> I{"Valid findings and requested citations?"}
    I -->|Retry available| H
    I -->|Valid or exhausted| J["Aggregate findings and coverage"]
    S --> J
```

## Patch planning

The baseline keeps its original prompt and skips oversized files. Both other strategies use the same deterministic plan. The sensitive-diff guard runs on the whole file patch first. If it fits, the patch stays intact. Otherwise the planner packs complete unified diff hunks in order, supplying the path separately. An oversized hunk is split between physical lines with recalculated Git ranges. No-newline markers stay with their lines. Context-only fragments may be omitted.

The union of LEFT and RIGHT anchors must match each original side exactly, with no duplicate anchors. A file that needs more than 64 chunks or has a line that cannot fit is skipped before the first request for that file. Ingestion limits still apply before planning, including 2,000 changed files, 1 MiB per patch, 16 MiB retained per review and 64 MiB across a prepared benchmark.

### Optional Python boundaries

`--syntax-aware` applies to `chunked` and `context`. Only patches with an oversized hunk need planning input. The reviewer reads eligible blobs before looking up any imported helpers. This keeps the planning inputs consistent across the two modes, even when the source cache fills up.

For a hunk that needs subdivision, the planner uses the latest fitting definition boundary, including decorators, then a statement boundary if available, then a physical line. It consults the base AST for deletions and the head AST for additions. Where the combined plan fails, it can also try hints from one side at a time.

The planner compares the number of chunks touching each indexed definition's changed lines with ordinary splitting. It rejects a candidate if any affected definition would span more requests on either side. An unavailable AST, excessive chunk count or invalid partition leaves the ordinary plan available. Total request count may still vary. In `chunked` mode, source used for planning stays local.

For files requiring subdivision, `syntax_sides` identifies available indexes and `syntax_applied` lists the hints that changed the final plan. `syntax_notes` captures missing indexes and fallback reasons. `definition_fallback` means a proposed plan fragmented a definition further. `line_fallback` indicates a rejected partition or exhausted chunk limit.

## Python context

1. Map LEFT to the base tree and RIGHT to the head tree. Read regular Python blobs by object ID. Ignore symlinks and submodules. The current checkout cannot supply snippets.
2. Scan each candidate source for sensitive content. Parse UTF-8 in a separate Python interpreter with a three-second timeout. The parser builds an AST index of classes, decorated and nested functions, async functions, imports and direct calls. It never imports the project.
3. Alternate candidates from both sides. Prefer the smallest enclosing definition, then direct callees and larger scopes. Resolve qualified names, method calls through `self` and `cls`, and explicit absolute or relative imports under the root or `src/`. Follow up to four import hops, including package re-exports. Stop on cycles, ambiguous modules or conflicting aliases. The index suppresses many calls shadowed by function parameters and assignments. Dynamic dispatch, wildcard imports, runtime rebinding and custom import hooks can defeat this heuristic.
4. Include whole definitions that fit. The default allowance is 6,000 compact JSON characters for the context array, adjustable to 1–24,000. Retrieval is bounded to eight snippets per request, 32 enclosing candidates and 32 call names per side, 64 distinct source blobs per case, 256 KiB per blob and 4 MiB of tree output per revision.
5. Record source coordinates and blob IDs in coverage. The context metadata omits snippet bodies. Findings may quote source, so treat reports as sensitive. Missing or blocked source leaves a diff-only request. Inspect `context_notes` and the actual snippet list when interpreting results.

These controls limit work and data exposure. The parser process is not a security sandbox. Review only approved repositories with trusted local Git configuration.

### Resolving methods on Python instances

Both lookup directions use the same static rules. The parser tracks simple bindings separately in each module and function body. It records a candidate class name and the evidence behind the match. The resolver then follows explicit imports and requires a unique class definition and a unique matching method in the lookup order on the requested revision. Each parsed blob has a lookup table keyed by qualified definition name.

| Example | `receiver_hint` | Evidence |
| --- | --- | --- |
| `client = Client()` followed by `client.send()` | `constructor` | Earlier direct assignment, optionally through a simple alias |
| `Client().send()` | `inline_constructor` | Constructor expression on the same call |
| `def run(client: Client)` with `client.send()` | `annotation` | A simple or dotted parameter type, including a quoted forward reference |
| `self.send()` or `cls.send()` | `self` or `cls` | First positional parameter of a method |
| `super().send()` | `super` | Unshadowed zero-argument call in a method with a recognized receiver |

An inferred method carries `receiver_hint` in both the prompt and the coverage metadata. Existing direct calls omit the field. Annotations are parsed as names and never evaluated. Multiple writes, assignments inside branches, conflicting typed assignments and unresolved classes suppress inference. The analysis skips inference inside lambdas and comprehensions. It does not follow object attributes, factory return types, union annotations or runtime changes to a class. An annotation or a constructor suggests a candidate whose runtime type may differ.

### Inherited methods and overrides

A local method wins immediately unless the call uses `super()`. For an inherited method the resolver computes the C3 method resolution order of the statically identified class. It resolves each named base in its own file on the same revision, following the usual import, privacy and blob limits. Each lookup allows 24 distinct project classes including the starting class, and eight direct parents per class. The built-in `object` terminates the search.

For example, suppose `Child(Left, Right)` inherits from two classes that share `Root`. If only `Right` and `Root` define `send`, the order is `Child, Left, Right, Root, object`. The reviewer selects `Right.send`. Both caller and callee metadata include `dispatch.path` and `dispatch.receiver` for the starting class and `dispatch.mro_index` for the selected position, here 2 with `Child` at 0.

The resolver skips inherited lookup for decorated or nested classes, class keywords such as `metaclass`, computed bases, missing parents, cycles, inconsistent orders and exceeded limits. It stops at ambiguous methods and shadowing bindings such as a property or class attribute. A runtime subclass can change the order, including the next implementation chosen by `super()`. The snippets are static evidence only.

### Optional caller lookup

With `--strategy context --include-callers`, the reviewer builds a reverse index lazily, once per revision. It reserves source needed by the chunk planner first, then changed files. Sensitive changes are excluded on both sides. The existing path, content, size, parser and consent checks apply to additional source as well.

Each call goes through the forward resolver. A reverse lookup matches the resolved definition by repository path, qualified name and definition start line. An identical name in another file cannot establish a match by itself. Recursive calls within the same definition and calls already on the current patch's changed lines are omitted. Method edits normally target that method alone. Changes to `__init__` can also retrieve constructor calls.

The scan prioritizes changed files and neighboring package files before other sources. It considers up to 20 files and 24 distinct blobs per revision, including blobs read during import resolution. It examines up to 256 call expressions per file and 2,048 per revision. The existing 64-blob case limit remains in force. The index retains up to eight sites per definition and favors examples from different files. Dynamic calls, conditional imports and runtime rebinding remain incomplete.

The context packer offers a caller from each revision before enclosing definitions, then a second caller after direct callees. It prioritizes cross-file uses and offers one example from each such file before repeating a file. This keeps a long method from crowding out all its uses. Each site must still fit the remaining budget. A caller snippet contains the physical lines of the call expression, including any surrounding text on those lines. It shares the existing snippet and character limits. Metadata records the caller's enclosing symbol, path, blob ID and line range, with `role` set to `caller` and `target` naming the changed definition. The JSON coverage section omits the snippet body.

Inspect `caller_scan.LEFT` and `caller_scan.RIGHT` for eligible and scanned files, calls examined, resolutions before deduplication, and notes on resource limits or unresolved inputs. `caller_scan_partial` in a chunk indicates scan limits or skipped inputs. A side can be absent if no indexed definition was reached. File completion measures patch review independently of caller coverage.

### Optional test retrieval

With `--strategy context --include-tests`, the reverse index scans Python files named `test_*.py`, `*_test.py` or `tests.py`. Files corresponding to a changed module come first. For example, `test_price.py` is a candidate for `price.py`. When caller retrieval is also enabled, the scan alternates test and other files, sharing the same per-revision file, blob and call limits. The additional scan priority can change which callers are found.

The AST parser links a call to a top-level `test_*` function or a `test_*` method of a top-level class. It excludes calls in decorators, default arguments, nested helpers, lambdas and comprehensions. At the default depth of one, the resolver must link the call directly to the changed definition in that revision. A matching filename or test name alone cannot establish this link. A test can still be skipped, parametrized, conditionally executed or undiscoverable by its runner. The reviewer never imports or runs the test suite.

The index retains up to eight distinct test definitions per target, with the first resolved call per test. Among resolved examples it favors `test_<method or function name>`. The packer tries up to eight candidates per side, offering tests before other snippets. It includes at most one test per side per chunk, with decorators and body intact. If one is too large it can try another. With both flags enabled, a compact caller remains eligible if the full test did not fit. Calls already shown in an included test are omitted from the additional caller examples.

A snippet with `role` set to `test` records the test symbol, path, Git blob ID, side, full range, target and matching `call_start` and `call_end`. The report omits the code. The shared `caller_scan` section counts eligible files for the selected scan, parsed test files in `test_files_scanned` and retained target-to-test links in `retained_test_links`. The `test_limit` note indicates that candidates were dropped. These counts describe static lookup and cannot establish test coverage or pass rates.

### Following one helper

`--include-tests --test-depth 2` permits one intermediate function or method. The parser assigns calls to the body of their immediate top-level function or method on a top-level class. The same exclusions for decorators, nested definitions and expression scopes apply to both steps. The reverse index alternates test files and ordinary Python files within the existing file, blob and call limits, even when `--include-callers` is off.

After scanning each revision, the index joins calls made by tests to calls inside a helper using the helper’s file, qualified name and first line. It uses only resolved calls from that revision and performs no additional reads during the join. Only direct test links can start a chain. The index keeps the first call from each helper to each target and discards a chain that returns to its originating test.

The eight-test limit per target covers direct and indirect examples together. The packer tries direct matches across the changed definitions first. A test reached through multiple paths is retained once per target. A shared scan may run out of space before it reaches the relevant helper or test. A conditional branch, fixture or runtime override may also alter which calls execute.

For an indirect test, `call_start` and `call_end` locate the call in the test. The nested `via` object records the helper’s path, Git blob ID, qualified symbol, definition range and the range of its call to the target. Each step carries its own receiver evidence when available. The helper body is not automatically included. Both the test and the metadata count toward the context budget. The report records `test_depth` and, at depth two, `caller_scan` includes `retained_indirect_links` as a subset of `retained_test_links`.

## Validation and reliability

Every model response must pass the schema and match the specific chunk's file and changed lines. Context alone cannot authorize a finding. Failed chunks make the file incomplete. Valid findings from other chunks survive. The adapter shares one HTTP request budget across chunks and retries, including all cases in a live evaluation. Usage can be missing and failed requests can incur charges.

### Source citation checks

`--verify-citations` works with all three strategies in the review CLI and the evaluation runner. It leaves the baseline response format unchanged when omitted. When enabled, each model finding must include an explicit `side` and a `quote` string alongside the usual fields. The explanation stays in `evidence`. An empty findings array remains valid.

For example, assume the changed line in `price.py` is `    return n - 1` and the first context snippet contains an assertion on line 21. A model could return the following response.

```json
[
  {
    "path": "price.py",
    "side": "RIGHT",
    "line": 2,
    "category": "correctness",
    "severity": "medium",
    "message": "The price adjustment subtracts one instead of adding it.",
    "evidence": "For input 2 the new expression returns 1, while the test expects 3.",
    "quote": "    return n - 1",
    "support": [
      {"snippet": 1, "line": 21, "quote": "    assert price(2) == 3"}
    ]
  }
]
```

The changed-line parser supplies the coordinates and source text from the exact patch chunk. It removes one diff marker and the line ending. Quotes must match a whole nonblank line, including indentation and trailing whitespace. The verifier treats LF and CRLF as line endings. It never consults the working tree or loads additional code.

Each optional `support` entry uses a one-based snippet index and an absolute file line. The verifier checks the text and derives the path, side, symbol, role and blob ID from the supplied snippet. It accepts at most three distinct supporting locations. Overlapping snippets cannot count the same path, side and line twice. Context cannot substitute for the changed-line quote.

The verifier checks every finding before deduplication. It rejects duplicate JSON fields, missing quotes, invented text and out-of-range references. A failed response consumes a validation attempt. The retry prompt includes a fixed error code and excludes the rejected response. The report records citation error codes in `coverage[].citation_errors` for the whole-file strategy and `coverage[].chunks[].citation_errors` for split strategies. A response that exhausts validation attempts contributes no findings. Valid sibling chunks still contribute their results.

The reviewer replaces the quote fields with a `citations` object. Its `patch_sha256` uses the same canonical JSON fingerprint as chunk coverage. Each `line_sha256` hashes the UTF-8 source line without its terminator. Each supporting record carries the source coordinates above. The message and evidence may still contain quoted source, so reports remain sensitive. Citation checks cannot establish whether a branch runs, a test passes or a claimed defect exists.

## Remaining work

Large functions and edits in separate hunks may still span several requests. Open research and deployment work includes broader language support, independently verified held-out cases, live model comparisons, more flexible evidence retrieval and actual GitHub publication validation.

## Offline source-integrity audit

Run `python -m reviewer.audit review.json --repo /path/to/repo` for a citation-enabled CLI report. The audit re-resolves both immutable commits, reads their bounded diffs, and checks each anchor's exact line digest. For whole-file review it also recomputes the patch fingerprint; for chunked review it checks association with a recorded successful chunk. For cited files with ordinary splitting (including syntax-aware fallback), it replays the deterministic planner with the recorded patch limit, checks the ordered chunk digests, lengths and side counts, and requires each finding's anchor to belong to its reconstructed chunk. When syntax hints actually changed the partition, it checks only recorded chunk linkage and counts those findings separately as `unreplayed_chunk_anchors`. The optional `--require-chunk-replay` flag rejects those findings instead. Without full replay the audit does not independently reproduce the retrieval state or AST-aware partition in that case. Supporting citations must match recorded snippet metadata and a line in the correct pinned Git blob. It reads at most 64 distinct side/path sources of at most 256 KiB each, and accepts CLI reports up to 64 MiB. It returns counts and the report fingerprint without sending code or invoking a model. A successful audit is not proof of report authenticity, prompt reconstruction, complete coverage or defect correctness. The complete flag is reported as supplied, and an empty finding list checks zero citations.

### Full offline review replay

Run `python -m reviewer.audit review.json --repo /path/to/repo --replay-review --require-chunk-replay` to regenerate the entire review plan and repository context from the same pinned revisions and recorded CLI configuration. The replay calls the existing review engine with a local control returning an empty array, not a network model. The control checks every cited anchor against the regenerated initial request's patch. It compares ordered coverage, skip reasons, chunk digests and sizes, syntax decisions, context metadata and notes, and caller scan statistics, including files with no findings. Model response errors and retries are not replayed; the recorded completion flag must agree with recorded file statuses. The audit reports `replayed_units` and `replayed_context_snippets`; mismatched input metadata fails closed. With full replay enabled, AST-adjusted chunks can satisfy `--require-chunk-replay`. Use the same implementation, parser/runtime and Git configuration as the original review: parser timeouts and different versions can cause replay mismatches. This is a reproducibility check using the same code, not independent proof of the planner's correctness, provider receipt, prompt authenticity or finding accuracy.


## Specialist orchestration and investigation

`reviewer.panel` resolves immutable revisions once and runs the existing citation-enabled review pipeline for each selected perspective. Each pass has independent coverage and retrieval state. A logical-request counter and the HTTP adapter's attempt limit are shared, rather than multiplied by role. The source-input cache retains at most 16 MiB of serialized evidence per role. Missing cached evidence or exhausted budgets produce unverified claims, not silently confirmed claims.

The aggregator groups only the same path, side, line, category and whitespace-normalized message. It retains role/index occurrences and selects a representative at the highest recorded severity without altering any original report. The investigator groups candidates by original input fingerprint and changed anchor, submits groups of at most eight, and requires one strict verdict per candidate. Supported, rejected, uncertain and duplicate are distinct states. A duplicate must reference a supported candidate in the same batch; it cannot reference itself or form a cycle. Invalid responses fail closed. Different anchors are never merged semantically. This is intentionally bounded; the opt-in model-directed source reader described below extends the two-stage workflow without executing code.

The panel report has three layers: original per-role reports, candidate groups with verdicts and supported findings. A panel can be incomplete because patch coverage failed or an investigation was not completed. A completed panel can still have uncertain findings. Neither citation checking nor an LLM second opinion establishes semantic truth. Offline audit validates representative provenance and all original citation-enabled passes and can replay their planning with no inference. It cannot authenticate the investigator's verdicts.

## Pull-request delivery and trust boundaries

```mermaid
flowchart LR
    A["Local report"] --> B["Offline audit and replay"]
    C["Live PR metadata"] --> D["Match merge base and head"]
    B --> D
    D --> E["Match changed anchors to PR patches"]
    E --> F["Fingerprint preview"]
    F --> G{"User approves exact hash?"}
    G -->|No| H["No write"]
    G -->|Yes| I["Check prior review and live refs"]
    I --> J["One pinned COMMENT review"]
```

The GitHub client uses the fixed HTTPS API origin, bounded responses and pagination, no redirect and no automatic write retry. The preview is read-only; publishing requires a matching SHA-256 from the exact preview and an explicit switch. Only an open, non-draft PR and a consistent complete citation-enabled report are accepted. Local merge-base resolution must yield exactly the report's base. Each proposed comment must map to the live PR path, side, line and verified source-line digest. Renamed and unmappable files fail closed when a comment targets them. Model text is escaped and mentions neutralized; best-effort sensitive-content checks supplement, but do not replace, manual review.

A report fingerprint is embedded in the submitted review summary to detect an earlier submission. There is no guarantee of exactly-once delivery across concurrent clients or races; after a network failure inspect the PR before retrying. The review uses COMMENT and a pinned commit ID, without modifying source, approving a PR or requesting changes. Credentials are read from the environment and never written to report files.

Developer feedback binds each judgment to the exact report hash, finding index and finding hash. It requires one nonblank rationale per emitted finding and distinguishes valid, false positive, uncertain and duplicate judgments. This is an offline human label workflow, not automated learning or a recall measurement.


## Tool-directed repository investigation (v0.3)

The model receives the original candidate batch and initially supplied source, then can return a structured request for exactly one of three operations:

| Operation | Inputs | Bound |
| --- | --- | --- |
| list_files | side, path substring | 32 eligible paths |
| read_lines | side, path, start, end | 60 physical lines |
| search_symbol | side, exact identifier, nearby path | 16 files scanned and up to six result snippets |

Every operation resolves LEFT or RIGHT to a pinned Git commit, looks up a regular tracked blob in a bounded tree listing, and reads by its immutable object ID. It cannot access symlinks, absolute paths, parent traversal, working-tree files, excluded directories, known-sensitive paths or blobs that fail the sensitive-text filter. The extension allowlist covers common source and configuration formats. This filter is best-effort; using context or exploration still requires explicit source transmission permission.

Each reader retains at most 64 blobs of at most 256 KiB; at most 128 symbol searches are permitted. Each response is bounded to about 12,000 serialized characters. The investigation permits at most four extra tool rounds per batch and 128 tool calls globally, additionally limited by the shared model request budget. No tool choice permits arbitrary commands, network access, execution, file writes or changes to the candidate anchors. Malformed verdicts, exhausted rounds and invalid citations cannot promote candidates.

The agent's final verdict may include exact references to additional tool output: step, snippet, absolute line and quote. Each quote must match what was returned; reports store the hash, not the separate quote. A verdict can use original evidence with no additional citations. The trace records batch IDs, each tool request, response fingerprints and checked additional citation digests. Offline audit replays those operations in order with the same bounded reader and compares exact results and citations; it does not rerun inference or authenticate the model's reasoning.

```mermaid
flowchart TD
    A["Validated candidate batch"] --> B["Investigator"]
    B --> C{"Structured response"}
    C -->|Source request| D["Validate tool and budget"]
    D --> E["Read pinned Git blob"]
    E --> F["Bounded result and trace digest"]
    F --> B
    C -->|Final verdicts| G["Validate citations and verdict IDs"]
    G --> H["Supported or unsupported claims"]
    C -->|Invalid or exhausted| I["Unverified claims"]
    F --> J["Offline evidence replay"]
```

## Additional language-neutral context

Opt-in lexical retrieval works with non-Python files: changed-line windows are selected on both revisions, then a few identifiers from changed lines are searched across nearby eligible source files. All snippets share the existing per-request context character and snippet limits. Role names are lexical_window and lexical_reference to avoid implying a semantic call edge. Python continues using its AST-based retrieval. The selected text and metadata are revision-pinned; full offline review replay reconstructs them. Identifier matching cannot determine dispatch, scope or whether a statement executes. The optional v1.0 structural index provides conservative declaration and call candidates, described below. Full compiler-grade semantic resolution remains outside scope.

## PR snapshot workflow

The read-only `ai-review-pr` command obtains the open PR base tip and head (including drafts for read-only review), requires their objects and a unique merge base in the trusted local clone, runs the panel and checks the same snapshot after inference. It never fetches, checks out or executes a PR. The report binds the repository, PR number and both tips, which the publisher rechecks. Public API reads may be anonymous; preview and publication reject draft PRs and all writes require an authorized token. The preview checks the reported GitHub file count, so an incomplete file listing cannot silently pass. A stable content fingerprint over the pinned head and sorted comments complements the report-specific marker, preventing sequential duplicate submissions from regenerated reports with identical proposed comments. Concurrent publication remains a race; no remote approval or merge is ever issued.

## v1.0 structured context and acceptance workflow

`--structured-context` extends non-Python context selection using a bounded balanced-token scanner. Comments and ordinary literals are excluded from declaration/call matching. Supported shapes include named JavaScript/TypeScript functions, arrow functions, simple methods and C-family function definitions. Unsupported nesting and lexical forms fall back to bounded lexical evidence. Definition and call candidates are named as such; they do not imply resolved dispatch, types, overloads or execution. Python still uses its existing AST index. Source access, candidate scan counts, snippet limits, immutable provenance, explicit source-transmission consent and full offline replay apply to both indexes.

```mermaid
flowchart TD
    A["Pinned source and diff"] --> B{"Language and context mode"}
    B -->|Python| C["AST context"]
    B -->|Supported structural mode| D["Balanced-token candidate index"]
    B -->|Lexical mode or fallback| E["Bounded lexical windows"]
    C --> F["Shared bounded evidence"]
    D --> F
    E --> F
    F --> G["Citation-verified review"]
    G --> H["JSON and offline replay"]
    H --> I["Markdown and severity policy"]
    H --> J["Evaluation + independent judgments"]
    J --> K["Empirical quality gate"]
```

The Markdown renderer validates panel grouping and immutable revisions before describing coverage and findings. It never calls an endpoint or writes to GitHub. Its optional severity exit policy applies only to complete reports and supported findings.

The release-quality gate recomputes known-defect recall and adjudicated unique useful-finding rate from report-bound judgment artifacts. It checks the provided manifest fingerprints, completion coverage, sample thresholds, repository alias/revision overlap against supplied development manifests, live-model metadata and positive request usage. An explicit independence attestation is required. It cannot authenticate provider receipts, repository identity behind arbitrary aliases or independent judgments; these remain external responsibilities. An offline control is deliberately rejected. The historical challenge adds pinned public changes without checking out or executing upstream code; the separate authored regression benchmark executes only fixed project-owned fixtures.
