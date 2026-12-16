"""Check historical caller retrieval without inference or upstream code execution."""
import argparse
import json
from pathlib import Path

from reviewer.evaluate import NoFindingsControl, evaluate
from reviewer.identity import fingerprint


def matches_label(item, case, tests):
    call = [case["line"], case.get("end", case["line"])]
    if tests:
        if item["role"] != "test" or [item["call_start"], item["call_end"]] != call:
            return False
    elif item["role"] != "caller":
        return False
    via = None
    if "via" in case:
        via = case["via"].copy()
        via["blob"] = via.pop("blobs")[item["side"]]
    return (item.get("via") == via
            and [item["start"], item["end"]] == (case["test_span"] if tests else call)
            and item["target"] == case["target"] and item["path"] == case["caller"]
            and item["symbol"] == case["symbol"]
            and item.get("receiver_hint") == case.get("receiver_hint")
            and item.get("dispatch") == case.get("dispatch"))


def check(cases, repositories, *, tests=False, test_depth=1):
    # Keep call-site labels entirely outside the review input.
    def pair(case):
        return case["repository"], case["base"], case["head"]

    if test_depth == 1:
        cases = [case for case in cases if "via" not in case]
    if tests:
        cases = [case for case in cases if "test_span" in case]
    if not cases:
        raise ValueError("No retrieval labels")
    pairs = dict.fromkeys(map(pair, cases))
    manifest = [dict(id=f"pair-{i}", repository=repo, base=base, head=head, expected=[])
                for i, (repo, base, head) in enumerate(pairs)]
    control = NoFindingsControl()
    # Separate changes to the helper and target into different diff chunks.
    max_chars = 500 if test_depth == 2 else 24000
    report = evaluate(manifest, repositories, control, max_chars=max_chars, strategy="context",
                      test_depth=test_depth,
                      include_callers=not tests, include_tests=tests, syntax_aware=True)
    rows = []
    results = dict(zip(pairs, report["cases"], strict=True))
    for case in cases:
        result = results[pair(case)]
        matches = set()
        for file in result["coverage"]:
            if file["path"] != case["path"] or file["status"] != "reviewed":
                continue
            for chunk in file["chunks"]:
                for item in chunk["context"]:
                    if matches_label(item, case, tests):
                        matches.add(item["side"])
        rows.append(dict(id=case["id"], matched_sides=sorted(matches), scan=result["caller_scan"]))
    return dict(role="test" if tests else "caller", manifest_sha256=fingerprint(cases),
                test_depth=test_depth if tests else None, max_chars=max_chars,
                inference_requests=0, control_calls=control.calls,
                cases=rows, matched=sum(len(row["matched_sides"]) for row in rows),
                expected=2 * len(cases))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repositories", type=Path, required=True)
    parser.add_argument("--tests-only", action="store_true", help="Check full test bodies and their calls")
    parser.add_argument("--test-depth", type=int, choices=(1, 2), default=1)
    args = parser.parse_args()
    if args.test_depth == 2 and not args.tests_only:
        parser.error("--test-depth 2 requires --tests-only")
    manifest = Path(__file__).resolve().parents[1] / "evaluation" / "callers.json"
    report = check(json.loads(manifest.read_text(encoding="utf-8")), args.repositories,
                   tests=args.tests_only, test_depth=args.test_depth)
    print(json.dumps(report, indent=2))
    if report["matched"] != report["expected"]:
        raise SystemExit("Missing expected retrieval context")


if __name__ == "__main__":
    main()
