"""Offline source-integrity audit for a citation-enabled CLI report."""
import argparse
import hashlib
import json
import subprocess
from pathlib import Path

from .chunks import split_change
from .diff import changes, git, iter_changed_lines, revision
from .identity import fingerprint
from .replay import replay_report


def _digest(line):
    return hashlib.sha256(line.encode("utf-8")).hexdigest()


def _replay_chunks(change, row, limit):
    """Recompute ordinary partitions and reject inconsistent recorded plans."""
    units = split_change(change, limit)
    recorded = row["chunks"]
    if len(units) != len(recorded):
        raise ValueError("Chunk count mismatch")
    result = {}
    for unit, detail in zip(units, recorded):
        digest = fingerprint(unit.patch)
        if (detail["patch_sha256"] != digest or detail["patch_chars"] != len(unit.patch)
                or detail["added"] != len(unit.added_lines)
                or detail["deleted"] != len(unit.deleted_lines)):
            raise ValueError("Chunk plan mismatch")
        if digest in result:
            raise ValueError("Duplicate chunk digest")
        result[digest] = unit
    return result


def audit_report(repo, report, *, require_chunk_replay=False, replay_review=False):
    """Check cited source and recorded coverage; not model reasoning or authenticity."""
    if report.get("mode") == "specialist-panel":
        from .panel import validate_panel
        validate_panel(report)
        from .explore import replay_exploration
        exploration = replay_exploration(repo, report, changes(repo, report["base"], report["head"]))
        passes = [audit_report(repo, p["report"], require_chunk_replay=require_chunk_replay,
                               replay_review=replay_review) for p in report["passes"]]
        return dict(mode="panel-source-integrity", report_sha256=fingerprint(report),
                    base=report["base"], head=report["head"], complete_review=report["complete"],
                    checked_anchors=sum(p["checked_anchors"] for p in passes),
                    checked_support=sum(p["checked_support"] for p in passes),
                    inference_requests=0, passes=passes, **exploration)
    if report.get("verify_citations") is not True:
        raise ValueError("Report was not generated with citation verification")
    strategy = report.get("strategy")
    if strategy not in ("diff", "chunked", "context"):
        raise ValueError("Unknown review strategy")
    refs = {side: report[key] for side, key in (("LEFT", "base"), ("RIGHT", "head"))}
    if any(revision(repo, ref) != ref for ref in refs.values()):
        raise ValueError("Report must identify immutable commits")
    all_changes = changes(repo, refs["LEFT"], refs["RIGHT"])
    patches = {c.path: c for c in all_changes if c.reviewable}
    if strategy != "diff":
        limit = report["limits"]["max_chars"]
        if type(limit) is not int or limit < 1:
            raise ValueError("Invalid patch budget")
    coverage = {}
    for row in report["coverage"]:
        path = row["path"]
        if path in coverage:
            raise ValueError("Duplicate coverage path")
        coverage[path] = row
    replay = replay_report(repo, report, all_changes) if replay_review else {}
    anchors, sources, plans = {}, {}, {}
    checked_support = checked_chunk_anchors = unreplayed_chunk_anchors = 0
    for finding in report["findings"]:
        path, side, line = (finding[k] for k in ("path", "side", "line"))
        if path not in patches or side not in refs or type(line) is not int or line < 1:
            raise ValueError("Invalid finding location")
        row = coverage.get(path, {})
        if row.get("status") not in ("reviewed", "failed"):
            raise ValueError("Finding lacks eligible coverage")
        if path not in anchors:
            anchors[path] = {(s, n): t for s, n, t in iter_changed_lines(patches[path].patch)}
        anchor = anchors[path].get((side, line))
        citations = finding["citations"]
        if anchor is None or not anchor.strip() or _digest(anchor) != citations["line_sha256"]:
            raise ValueError("Changed-line digest mismatch")
        patch_hash = citations["patch_sha256"]
        if strategy == "diff":
            if row["status"] != "reviewed":
                raise ValueError("Finding in failed whole-file review")
            if fingerprint(patches[path].patch) != patch_hash:
                raise ValueError("Patch digest mismatch")
            contexts = []
        else:
            matching = [c for c in row["chunks"] if c["patch_sha256"] == patch_hash and c["error"] is None]
            if len(matching) != 1:
                raise ValueError("Missing or ambiguous successful chunk")
            if row.get("syntax_applied"):
                if report.get("syntax_aware") is not True:
                    raise ValueError("Unexpected syntax-aware plan")
                # Without full replay, recorded linkage alone is not independent verification.
                if replay_review:
                    checked_chunk_anchors += 1
                elif require_chunk_replay:
                    raise ValueError("Syntax-aware chunk replay unavailable")
                else:
                    unreplayed_chunk_anchors += 1
            else:
                if path not in plans:
                    plans[path] = _replay_chunks(patches[path], row, limit)
                unit = plans[path][patch_hash]
                lines = unit.deleted_lines if side == "LEFT" else unit.added_lines
                if line not in lines:
                    raise ValueError("Finding outside reconstructed chunk")
                checked_chunk_anchors += 1
            contexts = matching[0].get("context", []) if strategy == "context" else []
        support = citations["support"]
        if not isinstance(support, list) or len(support) > 3:
            raise ValueError("Invalid supporting citations")
        seen = set()
        for item in support:
            index, number = item["snippet"], item["line"]
            if type(index) is not int or not 1 <= index <= len(contexts) or type(number) is not int:
                raise ValueError("Invalid supporting location")
            context = contexts[index - 1]
            if any(item[k] != context[k] for k in ("path", "side", "blob", "role", "symbol")):
                raise ValueError("Supporting metadata mismatch")
            if not context["start"] <= number <= context["end"] or item["side"] not in refs:
                raise ValueError("Supporting line outside recorded range")
            key = item["side"], item["path"]
            if (*key, number) in seen:
                raise ValueError("Duplicate supporting line")
            seen.add((*key, number))
            if key not in sources:
                if len(sources) >= 64:
                    raise ValueError("Supporting source budget exceeded")
                spec = refs[key[0]] + ":" + key[1]
                blob = git(repo, "rev-parse", "--verify", "--end-of-options", spec).decode().strip()
                data = git(repo, "cat-file", "blob", blob, max_bytes=262144).decode("utf-8")
                sources[key] = blob, data.split("\n")
            blob, lines = sources[key]
            if blob != item["blob"] or not 1 <= number <= len(lines):
                raise ValueError("Supporting blob or line mismatch")
            source = lines[number - 1].removesuffix("\r")
            if not source.strip() or _digest(source) != item["line_sha256"]:
                raise ValueError("Supporting line digest mismatch")
            checked_support += 1
    return {"mode": "source-integrity", "report_sha256": fingerprint(report),
            "base": refs["LEFT"], "head": refs["RIGHT"],
            "checked_anchors": len(report["findings"]), "checked_support": checked_support,
            "checked_chunk_anchors": checked_chunk_anchors,
            "unreplayed_chunk_anchors": unreplayed_chunk_anchors,
            "complete_review": report["complete"], "inference_requests": 0, **replay}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("--repo", type=Path, default=Path("."))
    parser.add_argument("--require-chunk-replay", action="store_true",
                        help="Reject findings whose syntax-aware partition cannot be independently replayed")
    parser.add_argument("--replay-review", action="store_true",
                        help="Regenerate the complete review plan and context locally without inference")
    args = parser.parse_args()
    with args.report.open("rb") as stream:
        data = stream.read(64 * 1024 * 1024 + 1)
    if len(data) > 64 * 1024 * 1024:
        parser.error("Report exceeds 64 MiB")
    try:
        result = audit_report(args.repo, json.loads(data), require_chunk_replay=args.require_chunk_replay,
                              replay_review=args.replay_review)
    except (ValueError, KeyError, TypeError, AttributeError, OSError, RuntimeError, subprocess.SubprocessError) as exc:
        parser.exit(2, f"Audit failed: {type(exc).__name__}\n")
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
