"""Run the historical offline coverage comparison without GitHub Actions or a model."""
import argparse
import json
from collections import Counter
from pathlib import Path

from reviewer.baseline import STRATEGIES
from reviewer.evaluate import NoFindingsControl, evaluate
from reviewer.identity import fingerprint


def compare(cases, repositories, budgets, *, syntax_aware=False):
    missed = sum(len({(e["path"], e.get("side", "RIGHT"), e["line"]) for e in c["expected"]})
                 for c in cases)
    runs = []
    for limit in budgets:
        chunk_plan = None
        reference = {}
        variants = [(s, False) for s in STRATEGIES]
        if syntax_aware:
            variants.extend([("chunked", True), ("context", True)])
        for strategy, use_syntax in variants:
            control = NoFindingsControl()
            result = evaluate(cases, repositories, control, limit, strategy=strategy,
                              syntax_aware=use_syntax)
            scores = result["micro"]
            if (scores["tp"], scores["fp"], scores["fn"]) != (0, 0, missed):
                raise RuntimeError("Negative control does not match the manifest")
            files = [f for case in result["cases"] for f in case["coverage"]]
            chunks = [c for f in files for c in f.get("chunks", [])]
            if any(c["patch_chars"] > limit for c in chunks):
                raise RuntimeError("Chunk exceeded patch budget")
            plan = [(f["path"], f["status"], [c["patch_sha256"] for c in f.get("chunks", [])])
                    for f in files]
            if not use_syntax:
                reference[strategy] = plan
            elif any(a[1] == "reviewed" and b[1] != "reviewed"
                     for a, b in zip(reference[strategy], plan, strict=True)):
                raise RuntimeError("Syntax-aware planning lost coverage")
            if strategy == "chunked":
                chunk_plan = plan
            if strategy == "context" and plan != chunk_plan:
                raise RuntimeError("Context changed the chunk plan")
            if any(f["status"] == "failed" for f in files):
                raise RuntimeError("Offline review failed")
            changed = sum(a != b for a, b in zip(reference[strategy], plan, strict=True))
            runs.append(dict(strategy=strategy, syntax_aware=use_syntax, max_chars=limit,
                             changed_file_plans=changed, complete_cases=result["complete_cases"],
                             files=dict(Counter(f["status"] for f in files)), control_calls=control.calls,
                             calls_with_context=sum(bool(c.get("context")) for c in chunks),
                             snippets=sum(len(c.get("context", [])) for c in chunks)))
    return dict(mode="no-findings-control", inference_requests=0, manifest_sha256=fingerprint(cases),
                total_cases=len(cases), expected_missed_locations=missed, runs=runs)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repositories", type=Path, required=True)
    parser.add_argument("--syntax-aware", action="store_true",
                        help="Also compare AST boundaries and include a 500-character stress run")
    args = parser.parse_args()
    manifest = Path(__file__).resolve().parents[1] / "evaluation" / "pilot.json"
    budgets = (24000, 1500, 500) if args.syntax_aware else (24000, 1500)
    result = compare(json.loads(manifest.read_text(encoding="utf-8")), args.repositories, budgets,
                     syntax_aware=args.syntax_aware)
    print(json.dumps(result, indent=2))
    if args.syntax_aware and not any(r["changed_file_plans"] for r in result["runs"]):
        raise SystemExit("Syntax-aware planning did not exercise different boundaries")
    for run in result["runs"]:
        if run["strategy"] != "diff" and run["complete_cases"] != result["total_cases"]:
            raise SystemExit("Incomplete chunked pilot coverage")
        if run["strategy"] == "context" and not run["calls_with_context"]:
            raise SystemExit("Context retrieval provided no snippets")


if __name__ == "__main__":
    main()
