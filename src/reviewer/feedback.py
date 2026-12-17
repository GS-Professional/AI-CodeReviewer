"""Record explicit human judgments bound to a review report, without sending data."""
import argparse
import json
from pathlib import Path

from .identity import fingerprint

STATUSES = {"valid", "false_positive", "uncertain", "duplicate"}


def template(report):
    return dict(report_sha256=fingerprint(report),
                judgments=[dict(index=i, finding_sha256=fingerprint(f), status="", rationale="")
                           for i, f in enumerate(report["findings"])])


def summarize(report, feedback):
    expected = template(report)
    if feedback["report_sha256"] != expected["report_sha256"]:
        raise ValueError("Feedback belongs to another report")
    rows = feedback["judgments"]
    if not isinstance(rows, list) or len(rows) != len(expected["judgments"]):
        raise ValueError("Feedback must cover every finding")
    counts = dict.fromkeys(sorted(STATUSES), 0)
    seen = set()
    for row in rows:
        index = row["index"]
        if (type(index) is not int or not 0 <= index < len(rows) or index in seen
                or row["finding_sha256"] != expected["judgments"][index]["finding_sha256"]
                or row["status"] not in STATUSES or not isinstance(row["rationale"], str)
                or not row["rationale"].strip()):
            raise ValueError("Invalid judgment")
        seen.add(index)
        counts[row["status"]] += 1
    return dict(report_sha256=expected["report_sha256"], counts=counts, total=len(rows),
                useful_rate=counts["valid"] / len(rows) if rows else None,
                note="Human judgment of emitted findings only; missing defects and recall are not measured.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("feedback", type=Path, nargs="?")
    args = parser.parse_args()
    report = json.loads(args.report.read_text())
    result = summarize(report, json.loads(args.feedback.read_text())) if args.feedback else template(report)
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
