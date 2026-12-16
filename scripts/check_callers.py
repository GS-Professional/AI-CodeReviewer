"""Check historical caller retrieval without inference or upstream code execution."""
import argparse
import json
from pathlib import Path

from reviewer.evaluate import NoFindingsControl, evaluate
from reviewer.identity import fingerprint


def check(cases, repositories):
    # Keep call-site labels entirely outside the review input.
    def pair(case):
        return case["repository"], case["base"], case["head"]

    pairs = dict.fromkeys(map(pair, cases))
    manifest = [dict(id=f"pair-{i}", repository=repo, base=base, head=head, expected=[])
                for i, (repo, base, head) in enumerate(pairs)]
    control = NoFindingsControl()
    report = evaluate(manifest, repositories, control, strategy="context",
                      include_callers=True, syntax_aware=True)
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
                    if (item["role"] == "caller" and item["target"] == case["target"]
                            and item["path"] == case["caller"] and item["symbol"] == case["symbol"]
                            and item["start"] == case["line"] and item["end"] == case.get("end", case["line"])
                            and item.get("receiver_hint") == case.get("receiver_hint")
                            and item.get("dispatch") == case.get("dispatch")):
                        matches.add(item["side"])
        rows.append(dict(id=case["id"], matched_sides=sorted(matches), scan=result["caller_scan"]))
    return dict(manifest_sha256=fingerprint(cases), inference_requests=0, control_calls=control.calls,
                cases=rows, matched=sum(len(row["matched_sides"]) for row in rows),
                expected=2 * len(cases))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repositories", type=Path, required=True)
    args = parser.parse_args()
    manifest = Path(__file__).resolve().parents[1] / "evaluation" / "callers.json"
    report = check(json.loads(manifest.read_text(encoding="utf-8")), args.repositories)
    print(json.dumps(report, indent=2))
    if report["matched"] != report["expected"]:
        raise SystemExit("Missing expected caller context")


if __name__ == "__main__":
    main()
