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
    F -->|context| G["Read Python definitions from Git blobs"]
    E -->|Fits| H["Request model review"]
    F -->|chunked| H
    G --> H
    H --> I{"Valid findings for this patch?"}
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
3. Alternate candidates from both sides. Prefer the smallest enclosing definition, then direct callees and larger scopes. Resolve qualified names, same-class calls through `self` and `cls`, and explicit absolute or relative imports under the root or `src/`. Follow up to four import hops, including package re-exports. Stop on cycles, ambiguous modules or conflicting aliases. The index suppresses many calls shadowed by function parameters and assignments. Dynamic dispatch, wildcard imports, runtime rebinding, inheritance and custom import hooks can defeat this heuristic.
4. Include whole definitions that fit. The default allowance is 6,000 compact JSON characters for the context array, adjustable to 1–24,000. Retrieval is bounded to eight snippets per request, 32 enclosing candidates and 32 call names per side, 64 distinct source blobs per case, 256 KiB per blob and 4 MiB of tree output per revision.
5. Record source coordinates and blob IDs in coverage. The context metadata omits snippet bodies. Findings may quote source, so treat reports as sensitive. Missing or blocked source leaves a diff-only request. Inspect `context_notes` and the actual snippet list when interpreting results.

These controls limit work and data exposure. The parser process is not a security sandbox. Review only approved repositories with trusted local Git configuration.

## Validation and reliability

Every model response must pass the schema and match the specific chunk's file and changed lines. Context alone cannot authorize a finding. Failed chunks make the file incomplete. Valid findings from other chunks survive. The adapter shares one HTTP request budget across chunks and retries, including all cases in a live evaluation. Usage can be missing and failed requests can incur charges.

## Remaining work

Large functions and edits in separate hunks may still span several requests. Future work includes caller lookup, broader language support, independently verified held-out cases, model comparisons, specialized review agents, evidence verification, semantic deduplication and GitHub integration.
