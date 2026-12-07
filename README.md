# AI-CodeReviewer

Evaluation-driven AI code review. Phase 1 is a diff-only baseline, not a production reviewer.

## Quick start

Requires Python 3.11+ and Git.

```sh
python -m pip install -e .
python -m unittest discover -s tests -v
ai-review BASE HEAD --repo /path/to/repo --endpoint http://localhost:11434/v1/chat/completions --model YOUR_MODEL --allow-send-code
```

For an approved remote OpenAI-compatible endpoint, set REVIEW_API_KEY in your environment. Do not send private code or secrets without authorization. A conservative sensitive-file/diff guard blocks common secret patterns but cannot guarantee confidentiality. Findings have LEFT (removed) or RIGHT (added) line anchors. The command emits JSON and returns exit code 2 when any file was skipped or failed. It never publishes comments or executes reviewed code.

See [architecture](docs/ARCHITECTURE.md) and [evaluation](evaluation/README.md). No live-model benchmark results yet.

## Resource limits

Use trusted local Git configuration and approved non-sensitive code. Oversized diffs are skipped and reported. Requests and requested output tokens are bounded, not hard monetary caps. See [Phase 1 status](docs/PHASE1_STATUS.md).
