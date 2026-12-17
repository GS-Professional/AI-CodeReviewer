"""Re-execute review planning and retrieval without model inference."""
import json

from .diff import iter_changed_lines
from .identity import fingerprint


class ReplayControl:
    """Check finding anchors against actual regenerated requests, then return []."""

    def __init__(self, findings):
        self.pending = {}
        for finding in findings:
            key = finding["path"], finding["citations"]["patch_sha256"]
            self.pending.setdefault(key, set()).add((finding["side"], finding["line"]))
        self.units = 0
        self.snippets = 0
        self.mismatch = False

    def complete(self, prompt):
        data = json.loads(prompt.rsplit("\n", 1)[-1])
        patch = data["diff"]
        key = data["path"], fingerprint(patch)
        expected = self.pending.pop(key, set())
        if expected:
            for side, line, _ in iter_changed_lines(patch):
                expected.discard((side, line))
            if expected:
                self.mismatch = True
        self.units += 1
        self.snippets += len(data.get("context", []))
        return "[]"


def _planning_view(rows, *, original):
    """Keep deterministic inputs, ignore model-response and retry bookkeeping."""
    volatile = {"error", "attempts", "citation_errors"}
    result = []
    for row in rows:
        record = {k: v for k, v in row.items() if k not in volatile | {"chunks"}}
        if original and record["status"] == "failed":
            record["status"] = "reviewed"
        if "chunks" in row:
            record["chunks"] = [{k: v for k, v in c.items() if k not in volatile}
                                for c in row["chunks"]]
        result.append(record)
    return result


def _run_replay(repo, report, changes, control):
    # Import lazily so the lightweight source-integrity audit remains independent.
    from .baseline import review
    from .context import RepositoryContext

    strategy = report["strategy"]
    flags = {key: report[key] for key in ("syntax_aware", "include_callers", "include_tests")}
    if any(type(value) is not bool for value in flags.values()):
        raise ValueError("Invalid replay flags")
    if strategy != "context" and (flags["include_callers"] or flags["include_tests"]):
        raise ValueError("Invalid context flags")
    depth = report["test_depth"]
    if flags["include_tests"]:
        if type(depth) is not int or depth not in (1, 2):
            raise ValueError("Invalid test depth")
    elif depth is not None:
        raise ValueError("Unexpected test depth")
    limit = report["limits"]["max_chars"]
    context_limit = report["limits"]["max_context_chars"]
    if type(limit) is not int or limit < 1 or type(context_limit) is not int or not 1 <= context_limit <= 24000:
        raise ValueError("Invalid replay limits")
    lexical = report.get("lexical_context", False)
    if type(lexical) is not bool or (lexical and strategy != "context"):
        raise ValueError("Invalid lexical context flag")
    structured = report.get("structured_context", False)
    if type(structured) is not bool or (structured and strategy != "context"):
        raise ValueError("Invalid structured context flag")
    context = None
    if strategy == "context" or flags["syntax_aware"]:
        context = RepositoryContext(repo, report["base"], report["head"], context_limit,
                                    include_callers=flags["include_callers"], include_tests=flags["include_tests"],
                                    test_depth=depth or 1, lexical=lexical, structured=structured)
    return review(changes, control, limit, strategy=strategy, context=context,
                  syntax_aware=flags["syntax_aware"], verify_citations=True, validation_attempts=1)


def replay_report(repo, report, changes):
    """Fail closed if regenerated planning, retrieval or finding anchors disagree."""
    rows = report["coverage"]
    if type(report["complete"]) is not bool or report["complete"] != all(r["status"] == "reviewed" for r in rows):
        raise ValueError("Inconsistent recorded completion")
    control = ReplayControl(report["findings"])
    replayed = _run_replay(repo, report, changes, control)
    if any(r["status"] == "failed" for r in replayed["coverage"]):
        raise ValueError("Offline replay failed")
    if _planning_view(rows, original=True) != _planning_view(replayed["coverage"], original=False):
        raise ValueError("Review plan or context replay mismatch")
    if report["caller_scan"] != replayed["caller_scan"]:
        raise ValueError("Caller scan replay mismatch")
    if control.pending or control.mismatch:
        raise ValueError("Finding outside regenerated request")
    return {"replayed_units": control.units, "replayed_context_snippets": control.snippets}
