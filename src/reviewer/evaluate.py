"""Offline exact-location scoring runner for pinned local repository snapshots."""
import argparse
import json
import re
from pathlib import Path
from .diff import revision, changes
from .baseline import review
from .context import RepositoryContext
from .options import add_review_options, validate_strategy
from .model import HTTPModel
from .metrics import score
from .identity import fingerprint
from .panel import run_panel, DEFAULT_ROLES
from .explore import MAX_ROUNDS

class NoFindingsControl:
    """Deterministic negative comparator, never an inference model."""
    def __init__(self):
        self.calls = 0

    def complete(self, prompt: str) -> str:
        self.calls += 1
        return "[]"

def prepare(cases, repositories: Path):
    if not isinstance(cases, list) or not cases:
        raise ValueError("Expected nonempty case list")
    prepared = []
    retained_bytes = 0
    ids = set()
    for case in cases:
        ident = case["id"]
        if not isinstance(ident, str) or not ident or ident in ids:
            raise ValueError("Missing or duplicate case ID")
        ids.add(ident)
        name = case["repository"]
        if not re.fullmatch(r"[A-Za-z0-9_-]+", name):
            raise ValueError("Repository must be a local directory alias")
        repo = (repositories / name).resolve()
        if not repo.is_relative_to(repositories.resolve()):
            raise ValueError("Repository outside root")
        base, head = case["base"], case["head"]
        if not all(re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", ref) for ref in (base, head)):
            raise ValueError("Use immutable commit SHAs")
        if revision(repo, base) != base or revision(repo, head) != head:
            raise ValueError("Commit mismatch")
        expected = {(item["path"], item.get("side", "RIGHT"), item["line"]) for item in case["expected"]}
        if any(not isinstance(path, str) or type(line) is not int or line < 1 or side not in ("LEFT", "RIGHT") for path, side, line in expected):
            raise ValueError("Invalid expected location")
        diff = changes(repo, base, head)
        retained_bytes += sum(len(c.patch.encode("utf-8")) for c in diff)
        if retained_bytes > 64 * 1024 * 1024:
            raise ValueError("Benchmark exceeds retained diff budget; split into batches")
        anchors = {(c.path, side, line) for c in diff for side, lines in (("RIGHT", c.added_lines), ("LEFT", c.deleted_lines)) for line in lines}
        if not expected <= anchors:
            raise ValueError("Ground truth outside changed lines: " + ident)
        prepared.append((case, expected, diff))
    return prepared

def evaluate(cases, repositories: Path, model, max_chars=24000, *,
             strategy="diff", max_context_chars=6000, syntax_aware=False, include_callers=False,
             include_tests=False, test_depth=1, verify_citations=False,
             panel=False, roles=DEFAULT_ROLES, max_requests=100, max_investigations=32, max_output_tokens=2048,
             lexical_context=False, explore_rounds=0, structured_context=False):
    if test_depth != 1 and not include_tests:
        raise ValueError("Test depth requires test retrieval")
    if include_tests and strategy != "context":
        raise ValueError("Test retrieval requires context review")
    if include_callers and strategy != "context":
        raise ValueError("Caller retrieval requires context review")
    if structured_context and strategy != "context":
        raise ValueError("Structured context requires context strategy")
    if lexical_context and strategy != "context":
        raise ValueError("Lexical context requires context strategy")
    if explore_rounds and (not panel or strategy != "context"):
        raise ValueError("Exploration requires panel with context strategy")
    if panel and not verify_citations:
        raise ValueError("Panel evaluation requires citation verification")
    rows = []
    for case, expected, diff in prepare(cases, repositories):
        ident, base, head = case["id"], case["base"], case["head"]
        if panel:
            report = run_panel(repositories / case["repository"], base, head, model, roles=roles,
                               strategy=strategy, max_chars=max_chars, max_context_chars=max_context_chars,
                               syntax_aware=syntax_aware, include_callers=include_callers,
                               include_tests=include_tests, test_depth=test_depth, max_requests=max_requests,
                               max_investigations=max_investigations, max_output_tokens=max_output_tokens,
                               lexical_context=lexical_context, explore_rounds=explore_rounds, structured_context=structured_context)
            predicted = {(item["path"], item["side"], item["line"]) for item in report["findings"]}
            rows.append({"id": ident, "score": score(expected, predicted), **report})
            continue
        context = None
        if strategy == "context" or syntax_aware:
            context = RepositoryContext(repositories / case["repository"], base, head, max_context_chars,
                                        include_callers=include_callers, include_tests=include_tests,
                                        test_depth=test_depth, lexical=lexical_context, structured=structured_context)
        report = review(diff, model, max_chars, strategy=strategy, context=context, syntax_aware=syntax_aware,
                        verify_citations=verify_citations)
        predicted = {(item["path"], item["side"], item["line"]) for item in report["findings"]}
        rows.append({"id": ident, "base": base, "head": head, "score": score(expected, predicted), **report})
    if not rows:
        raise ValueError("Empty benchmark")
    tp, fp, fn = (sum(row["score"][k] for row in rows) for k in ("tp", "fp", "fn"))
    return {"review_mode": "panel" if panel else "single", "strategy": strategy, "verify_citations": verify_citations,
            "syntax_aware": syntax_aware, "include_callers": include_callers,
            "include_tests": include_tests, "test_depth": test_depth if include_tests else None,
            "max_chars": max_chars, "max_context_chars": max_context_chars,
            "lexical_context": lexical_context, "structured_context": structured_context, "explore_rounds": explore_rounds,
            "manifest_sha256": fingerprint(cases), "cases": rows, "complete_cases": sum(row["complete"] for row in rows),
            "micro": {"tp": tp, "fp": fp, "fn": fn,
                      "precision": tp/(tp+fp) if tp+fp else None,
                      "recall": tp/(tp+fn) if tp+fn else None,
                      "f1": 2*tp/(2*tp+fp+fn) if 2*tp+fp+fn else None},
            "metric": "exact-location proxy; unmatched findings require manual adjudication"}

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("manifest", type=Path)
    p.add_argument("--repositories", type=Path, required=True)
    p.add_argument("--endpoint")
    p.add_argument("--model")
    modes = p.add_mutually_exclusive_group()
    modes.add_argument("--preflight", action="store_true")
    modes.add_argument("--no-findings-control", action="store_true")
    p.add_argument("--max-requests", type=int, default=100)
    p.add_argument("--max-output-tokens", type=int, default=2048)
    p.add_argument("--panel", action="store_true")
    p.add_argument("--roles", nargs="+", choices=DEFAULT_ROLES, default=DEFAULT_ROLES)
    p.add_argument("--max-investigations", type=int, default=32)
    p.add_argument("--explore-rounds", type=int, choices=range(MAX_ROUNDS+1), default=0)
    add_review_options(p)
    p.add_argument("--allow-send-code", action="store_true")
    a = p.parse_args()
    if a.panel:
        if a.preflight:
            p.error("--panel is a review mode, not preflight")
        a.verify_citations = True
    if a.explore_rounds and (not a.panel or a.strategy != "context"):
        p.error("--explore-rounds requires --panel --strategy context")
    validate_strategy(p, a, offline=a.preflight or a.no_findings_control)
    options = dict(strategy=a.strategy, max_context_chars=a.max_context_chars, syntax_aware=a.syntax_aware,
                   include_callers=a.include_callers, include_tests=a.include_tests, test_depth=a.test_depth or 1,
                   verify_citations=a.verify_citations, panel=a.panel, roles=a.roles,
                   max_requests=a.max_requests, max_investigations=a.max_investigations, max_output_tokens=a.max_output_tokens,
                   lexical_context=a.lexical_context, explore_rounds=a.explore_rounds, structured_context=a.structured_context)
    cases = json.loads(a.manifest.read_text())
    if a.preflight:
        prepared = prepare(cases, a.repositories)
        print(json.dumps({"manifest_sha256": fingerprint(cases), "validated_cases": [case["id"] for case, _, _ in prepared]}, indent=2))
        return 0
    if a.no_findings_control:
        if a.endpoint or a.model or a.allow_send_code:
            p.error("Offline control does not accept inference options")
        control = NoFindingsControl()
        result = evaluate(cases, a.repositories, control, a.max_chars, **options)
        print(json.dumps({"mode": "no-findings-control", "inference_requests": 0,
                          "control_calls": control.calls, **result}, indent=2))
        return 0 if result["complete_cases"] == len(result["cases"]) else 2
    if not (a.endpoint and a.model and a.allow_send_code):
        p.error("Live evaluation requires --endpoint, --model and --allow-send-code")
    model = HTTPModel(a.endpoint, a.model, max_requests=a.max_requests, max_output_tokens=a.max_output_tokens)
    result = evaluate(cases, a.repositories, model, a.max_chars, **options)
    print(json.dumps({"mode": "live-model", "model": a.model, "limits": {"max_requests": a.max_requests, "max_output_tokens": a.max_output_tokens, "max_chars": a.max_chars}, "usage": model.stats(), **result}, indent=2))
    return 0 if result["complete_cases"] == len(result["cases"]) else 2

if __name__ == "__main__":
    raise SystemExit(main())
