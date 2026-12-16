# AI-CodeReviewer

A Python CLI that reviews changes between two Git commits using an OpenAI-compatible model. Each finding must point to a line the patch added or removed. The JSON report records which files were reviewed, skipped, or failed, so a partial review is visible even when the model returns no findings.

**Phase 2 is in progress.** The reviewer can now split large patches and retrieve Python definitions, call sites and related tests from the exact commits under review. It can also check model-provided source quotes against the exact review input. The project is experimental. Live defect-detection quality has yet to be measured.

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

Add `--include-callers` to a context review to see how other code uses a changed function. For example, when a helper changes its return type, its callers can show whether another module expects a string or a tuple. This option can send call sites from unchanged files. It uses the same context allowance and requires both existing consent flags.

```sh
ai-review HEAD~1 HEAD --repo /path/to/repo \
  --strategy context --syntax-aware --include-callers \
  --endpoint http://localhost:11434/v1/chat/completions \
  --model YOUR_MODEL --allow-send-code --allow-send-context > review.json
```

Use `--include-tests` when the expected behavior matters. A caller snippet might show only `result = runner.invoke(...)`. The full test can show what the next lines assert about the result. The reviewer looks for Python tests that call the changed definition and includes up to one complete test per revision per chunk. It never executes the tests.

```sh
ai-review HEAD~1 HEAD --repo /path/to/repo \
  --strategy context --include-tests \
  --endpoint http://localhost:11434/v1/chat/completions \
  --model YOUR_MODEL --allow-send-code --allow-send-context > review.json
```

The option can send unchanged test code, including decorators and parameter values. Combine it with `--include-callers` to see other uses within the same scan and context limits. Look for `role` set to `test` in the chunk metadata. The fields `call_start` and `call_end` identify the matching call inside that test.

By default, `--include-tests` looks for direct calls. Add `--test-depth 2` to include tests that reach the change through one helper. For example, Click’s `test_runner` calls `CliRunner.invoke`, which calls `CliRunner.get_default_prog_name`. The reviewer can now retrieve that test when the last method changes. The `via` field records the helper and its call location. Direct examples take priority. The deeper search shares the existing scan limits, so it can visit fewer test files.

Check `caller_scan` for each revision's file count and limits. A missing caller can mean the index ran out of space, the language feature was unsupported, or the call did not fit in the prompt. Findings must still point to a changed line.

Python lookup follows direct calls, `self` and `cls` methods, qualified imports and explicit package re-exports. It stops at cycles, ambiguity or four import hops.

For a call such as `runner.invoke()`, the reviewer can use an earlier `runner = CliRunner()` assignment or a parameter annotation to find `CliRunner.invoke`. It also recognizes inline calls such as `Markup(text).striptags()`. The report records that evidence in `receiver_hint`. The class and method must both resolve in the same Git revision.

For inherited methods the reviewer follows Python’s method resolution order. If `Child` overrides `send`, a call to `self.send()` inside `Child` points to the override, while `super().send()` looks for the next implementation. The `dispatch` field identifies the starting class and the position of the inherited method. Lookup skips uncertain inheritance chains. Runtime subclasses and factory return types can still lead to missing or incorrect matches.

The default budgets are 24,000 patch characters, 6,000 additional context JSON characters per request, 100 HTTP requests across the run, and 2,048 requested output tokens per call. Splitting can increase request count. Provider billing and token limits vary.

Exit code 0 means every file completed review. Exit code 2 with a JSON report means at least one file was skipped or failed. A complete review can still miss defects.

## Verify source citations

Add `--verify-citations` to any review strategy to require a verbatim quote from the changed line for each finding. For example, if the patch replaces `return n + 1` with `return n - 1`, a finding on the added line must quote the new expression with its original indentation. A quote from the removed line fails even when the line numbers match.

```sh
ai-review HEAD~1 HEAD --repo /path/to/repo \
  --strategy context --include-tests --verify-citations \
  --endpoint http://localhost:11434/v1/chat/completions \
  --model YOUR_MODEL --allow-send-code --allow-send-context > review.json
```

The reviewer also checks up to three optional supporting quotes against the snippets supplied in the same request. An invalid quote triggers a bounded retry. If validation still fails, the file is marked incomplete. Look for `citation_errors` in coverage and `citations` on accepted findings. The [citation format](docs/ARCHITECTURE.md#source-citation-checks) records hashes and locations. A matching quote establishes that the cited text was present. The defect claim still needs review.

## Reproduce the offline comparison

After [fetching the three public histories](evaluation/README.md#local-coverage-comparison), run the following without a model or API key.

```sh
python scripts/check_pilot.py --repositories ./repos --syntax-aware
python scripts/check_callers.py --repositories ./repos
python scripts/check_callers.py --repositories ./repos --tests-only
python scripts/check_callers.py --repositories ./repos --tests-only --test-depth 2
python scripts/check_citations.py --repositories ./repos
```

On the five development cases, all strategies covered nine files at the default patch limit. At 1,500 characters, splitting covered nine files in 28 simulated calls. The whole-file baseline covered three files in three calls. This experiment measures coverage and request volume only.

The [caller retrieval checks](evaluation/README.md#caller-retrieval-checks) found seven expected cross-file calls on both revisions of five historical changes, including two subclasses that use `super()`. Direct test lookup retrieved all six expected examples. At depth two, all eight expected examples matched, including the additional Click call chain on both revisions. These fixtures measure retrieval only.

The [offline citation replay](evaluation/README.md#source-citation-replay) verified 325 changed-line quotes and 41 context quotes. It rejected all 66 deliberately altered responses.

See the [architecture](docs/ARCHITECTURE.md), [evaluation protocol](evaluation/README.md), and [Phase 1 evidence and open questions](docs/PHASE1_STATUS.md).
