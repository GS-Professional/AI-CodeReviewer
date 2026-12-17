"""Compare manifest-bound evaluation reports without mistaking locations for semantics."""
import argparse
import json
import math
from pathlib import Path

from .identity import fingerprint
from .panel import validate_panel


def _location(item):
    path, side, line = item["path"], item.get("side", "RIGHT"), item["line"]
    if not isinstance(path, str) or not path or side not in ("LEFT", "RIGHT") or type(line) is not int or line < 1:
        raise ValueError("Invalid finding or expected location")
    return path, side, line


def _ratio(a, b):
    return a / b if b else None


def _index(manifest, report):
    if report["manifest_sha256"] != fingerprint(manifest):
        raise ValueError("Manifest fingerprint mismatch")
    rows = {}
    for case in report["cases"]:
        ident = case["id"]
        if ident in rows:
            raise ValueError("Duplicate report case")
        rows[ident] = case
    if set(rows) != {c["id"] for c in manifest}:
        raise ValueError("Report case mismatch")
    indexed = {}
    for case in manifest:
        row = rows[case["id"]]
        if any(row[key] != case[key] for key in ("base", "head")):
            raise ValueError("Report revision mismatch")
        if row.get("mode") == "specialist-panel":
            validate_panel(row)
        elif type(row["complete"]) is not bool or row["complete"] != all(f["status"] == "reviewed" for f in row["coverage"]):
            raise ValueError("Inconsistent completion status")
        coverage = {f["path"]: f["status"] for f in row["coverage"]}
        if len(coverage) != len(row["coverage"]):
            raise ValueError("Duplicate coverage path")
        expected = {_location(e) for e in case["expected"]}
        predicted = {_location(f) for f in row["findings"]}
        if any(coverage.get(path) not in ("reviewed", "failed") for path, _, _ in predicted):
            raise ValueError("Finding lacks eligible coverage")
        elapsed = row["elapsed_seconds"]
        if type(elapsed) not in (int, float) or not math.isfinite(elapsed) or elapsed < 0:
            raise ValueError("Invalid elapsed time")
        indexed[case["id"]] = dict(expected=expected, predicted=predicted, complete=row["complete"],
                                   findings=len(row["findings"]), elapsed=elapsed, coverage=coverage)
    return indexed


def _summary(indexed, ids, pairs):
    rows = [indexed[i] for i in sorted(ids)]
    tp = sum(len(r["expected"] & r["predicted"]) for r in rows)
    fp = sum(len(r["predicted"] - r["expected"]) for r in rows)
    fn = sum(len(r["expected"] - r["predicted"]) for r in rows)
    clean = [r for r in rows if not r["expected"]]
    complete_clean = [r for r in clean if r["complete"]]
    complete_pairs = [p for p in pairs if all(i in ids and indexed[i]["complete"] for i in p)]
    successes = sum(indexed[b]["expected"] <= indexed[b]["predicted"] and not indexed[c]["predicted"]
                    for b, c in complete_pairs)
    statuses = [s for r in rows for s in r["coverage"].values()]
    return dict(cases=len(rows), complete_cases=sum(r["complete"] for r in rows),
                files=len(statuses), reviewed_files=statuses.count("reviewed"),
                exact_location=dict(tp=tp, fp=fp, fn=fn, precision=_ratio(tp, tp+fp),
                                    recall=_ratio(tp, tp+fn), f1=_ratio(2*tp, 2*tp+fp+fn)),
                findings=sum(r["findings"] for r in rows),
                complete_clean_cases=len(complete_clean),
                clean_alert_cases=sum(bool(r["predicted"]) for r in complete_clean),
                clean_alert_rate=_ratio(sum(bool(r["predicted"]) for r in complete_clean), len(complete_clean)),
                complete_pairs=len(complete_pairs), pair_successes=successes,
                pair_success_rate=_ratio(successes, len(complete_pairs)),
                elapsed_seconds=sum(r["elapsed"] for r in rows))


def compare(manifest, reports):
    """Recompute scores and compare on all cases and the common complete subset."""
    if not isinstance(manifest, list) or not manifest or len(reports) < 2:
        raise ValueError("Supply a nonempty manifest and at least two reports")
    ids = [c["id"] for c in manifest]
    if any(not isinstance(i, str) or not i for i in ids) or len(set(ids)) != len(ids):
        raise ValueError("Invalid or duplicate manifest case ID")
    grouped = {}
    for case in manifest:
        if "pair" not in case:
            continue
        kind = case["kind"]
        if kind not in ("buggy", "clean") or bool(case["expected"]) != (kind == "buggy"):
            raise ValueError("Invalid paired case")
        group = grouped.setdefault(case["pair"], {})
        if kind in group:
            raise ValueError("Duplicate paired case")
        group[kind] = case["id"]
    if any(set(g) != {"buggy", "clean"} for g in grouped.values()):
        raise ValueError("Incomplete manifest pair")
    pairs = [(g["buggy"], g["clean"]) for g in grouped.values()]
    indexes = {name: _index(manifest, report) for name, report in reports.items()}
    common = {i for i in ids if all(index[i]["complete"] for index in indexes.values())}
    results = {}
    for name, report in reports.items():
        usage = report.get("usage")
        results[name] = dict(mode=report.get("mode"), model=report.get("model"), strategy=report.get("strategy"),
                             report_sha256=fingerprint(report), all_cases=_summary(indexes[name], set(ids), pairs),
                             common_complete=_summary(indexes[name], common, pairs), usage=usage,
                             control_calls=report.get("control_calls"))
    return dict(manifest_sha256=fingerprint(manifest), common_complete_cases=[i for i in ids if i in common],
                runs=results, metric_note="Exact-location proxy only. Unmatched findings and clean-case alerts require adjudication; passing an oracle does not prove absence of defects. Usage is reported for whole runs, not the common subset.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("reports", type=Path, nargs="+")
    args = parser.parse_args()
    if len({p.stem for p in args.reports}) != len(args.reports):
        parser.error("Use distinct report filenames")
    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    reports = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in args.reports}
    print(json.dumps(compare(manifest, reports), indent=2, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
