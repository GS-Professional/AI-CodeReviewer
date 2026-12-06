"""Offline human adjudication, independent of exact-line proxy scores."""
import argparse
import json
from pathlib import Path
from .identity import fingerprint

def judgment_template(report):
    return {"report_sha256": fingerprint(report), "judgments": [
        {"case_id": row["id"], "finding_index": i, "status": "", "defect_id": None, "rationale": ""}
        for row in report["cases"] for i, _ in enumerate(row["findings"])
    ]}

def adjudicate(manifest, report, judgments):
    """Require a judgment for each emitted finding; count known defects once.

    Judgment status: known (defect_id required), novel_valid (defect_id required),
    false_positive, uncertain. Novel IDs identify independently confirmed new
    defects, not just comments. Duplicate valid reports are tracked separately.
    Known-defect recall counts only manifest defects, never novel discoveries.
    """
    if report.get("manifest_sha256") != fingerprint(manifest):
        raise ValueError("Manifest fingerprint mismatch")
    if judgments.get("report_sha256") != fingerprint(report):
        raise ValueError("Judgments are bound to a different report")
    expected = {}
    for case in manifest:
        ident = case["id"]
        if ident in expected:
            raise ValueError("Duplicate case")
        ids = {item["defect_id"] for item in case["expected"]}
        if any(not isinstance(i, str) or not i for i in ids):
            raise ValueError("Invalid defect ID")
        expected[ident] = ids
    rows = {case["id"]: case for case in report["cases"]}
    if len(rows) != len(report["cases"]) or set(rows) != set(expected):
        raise ValueError("Report case mismatch")
    for case in manifest:
        if any(rows[case["id"]].get(k) != case[k] for k in ("base", "head")):
            raise ValueError("Report revision mismatch")
    indexed = {}
    for j in judgments["judgments"]:
        key = (j["case_id"], j["finding_index"])
        if type(key[1]) is not int or key in indexed or not isinstance(j.get("rationale"), str) or not j["rationale"].strip():
            raise ValueError("Invalid or duplicate judgment")
        indexed[key] = j
    required = {(ident, i) for ident, row in rows.items() for i in range(len(row["findings"]))}
    if set(indexed) != required:
        raise ValueError("Judgments must cover every finding exactly once")
    known, novel = set(), set()
    false = uncertain = duplicate = 0
    for (ident, _), j in indexed.items():
        status, defect = j["status"], j.get("defect_id")
        if status in ("known", "novel_valid"):
            if not isinstance(defect, str) or not defect or ((defect in expected[ident]) != (status == "known")):
                raise ValueError("Invalid defect mapping")
            target = known if status == "known" else novel
            key = (ident, defect)
            if key in target:
                duplicate += 1
            target.add(key)
        elif status == "false_positive":
            false += 1
        elif status == "uncertain":
            uncertain += 1
        else:
            raise ValueError("Invalid judgment status")
    total_known = sum(len(v) for v in expected.values())
    useful = len(known) + len(novel)
    denominator = useful + false + uncertain + duplicate
    return {
        "known_detected": len(known), "known_missed": total_known - len(known),
        "novel_valid": len(novel), "false_positive": false, "uncertain": uncertain,
        "duplicate": duplicate, "complete_cases": sum(r["complete"] is True for r in rows.values()),
        "total_cases": len(rows),
        "known_recall": len(known)/total_known if total_known else None,
        "unique_useful_finding_rate": useful/denominator if denominator else None,
        "metric_note": "Uncertain and duplicate findings count against useful finding rate; novel defects do not inflate known recall."
    }

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("manifest", type=Path)
    p.add_argument("report", type=Path)
    p.add_argument("judgments", type=Path, nargs="?")
    p.add_argument("--template", action="store_true")
    a = p.parse_args()
    manifest, report = (json.loads(path.read_text()) for path in (a.manifest, a.report))
    if report.get("manifest_sha256") != fingerprint(manifest):
        p.error("Manifest fingerprint mismatch")
    if a.template:
        result = judgment_template(report)
    elif a.judgments:
        result = adjudicate(manifest, report, json.loads(a.judgments.read_text()))
    else:
        p.error("Supply judgments or --template")
    print(json.dumps(result, indent=2))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
