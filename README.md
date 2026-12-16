# AI-CodeReviewer

A Python CLI that reviews changes between two Git commits using an OpenAI-compatible model. Each finding must point to a line the patch added or removed. The JSON report records which files were reviewed, skipped, or failed, so a partial review is visible even when the model returns no findings.

**Phase 2 is in progress.** The reviewer can now split large patches and retrieve Python definitions from the exact commits under review. The project is experimental. Live defect-detection quality has yet to be measured.

## Run locally

Python 3.11+ and Git are required. The package has no third-party runtime dependencies.

```sh
python -m pip install -e .
python -m unittest discover -s tests -v
ai-review --help
```

With an approved chat-completions server running locally, replace the model name and repository path below.

```sh
ai-review HEAD~1 HEAD --repo /path/to/repo \
  --endpoint http://localhost:11434/v1/chat/completions \
  --model YOUR_MODEL --allow-send-code > review.json
```

For an approved HTTPS endpoint, set `REVIEW_API_KEY` in the environment if required. Only use trusted local Git configurations and code you are authorized to share. The sensitive-content check is best effort. The CLI does not import or run the reviewed code, post comments, or apply edits.

## Choose a review strategy

| `--strategy` | What the model receives | When to use it |
| --- | --- | --- |
| `diff` (default) | One complete patch per eligible file | Reproduce the Phase 1 baseline |
| `chunked` | Bounded patches with original line numbers | Cover larger changes without retrieving extra code |
| `context` | The same chunks plus selected Python definitions | Inspect enclosing functions and direct call targets |

Use `--strategy chunked --syntax-aware` to prefer Python definition and statement boundaries inside oversized hunks. The reviewer reads the pinned Python source locally and sends only the diff. This option also works with `--strategy context`.

To enable context, append `--strategy context --allow-send-context` to the example. This permits source from unchanged files as well as both versions of changed files. Unsupported languages and unavailable symbols fall back to the patch. Coverage records the retrieved paths, symbols, ranges, sides, and Git blob IDs.

Python lookup follows simple calls, `self` and `cls` methods, qualified imports and explicit package re-exports. It stops at cycles, ambiguity or four import hops. Dynamic dispatch and runtime changes can still make a suggested callee incorrect.

The default budgets are 24,000 patch characters, 6,000 additional context JSON characters per request, 100 HTTP requests across the run, and 2,048 requested output tokens per call. Splitting can increase request count. Provider billing and token limits vary.

Exit code 0 means every file completed review. Exit code 2 with a JSON report means at least one file was skipped or failed. A complete review can still miss defects.

## Reproduce the offline comparison

After [fetching the three public histories](evaluation/README.md#local-coverage-comparison), run the following without a model or API key.

```sh
python scripts/check_pilot.py --repositories ./repos --syntax-aware
```

On the five development cases, all strategies covered nine files at the default patch limit. At 1,500 characters, splitting covered nine files in 28 simulated calls. The whole-file baseline covered three files in three calls. This experiment measures coverage and request volume only.

See the [architecture](docs/ARCHITECTURE.md), [evaluation protocol](evaluation/README.md), and [Phase 1 evidence and open questions](docs/PHASE1_STATUS.md).
