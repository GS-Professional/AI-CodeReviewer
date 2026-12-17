"""Render a standalone developer-readable Markdown report and optional severity gate."""
import argparse
import html
import json
import re
from pathlib import Path

from .identity import fingerprint
from .panel import SEVERITY, validate_panel
from .schema import Finding


def _plain(value):
    # Inline text only: no active Markdown, raw HTML, accidental issue mentions.
    escaped = html.escape(str(value), quote=False).replace("@", "@\u200b")
    escaped = re.sub(r"[\r\n\t]+", " ", escaped)
    return re.sub(r"([\\`*_{}\[\]()#+!|~.\-])", r"\\\1", escaped)


def summarize(report, threshold=None):
    if report.get("mode") == "specialist-panel":
        validate_panel(report)
    if not all(isinstance(report.get(k), str) and re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", report[k]) for k in ("base", "head")):
        raise ValueError("Report must contain immutable Git revisions")
    if type(report["complete"]) is not bool:
        raise ValueError("Invalid completion flag")
    if threshold is not None and threshold not in SEVERITY:
        raise ValueError("Invalid severity threshold")
    findings = [Finding.parse({k: v for k, v in item.items() if k != "citations"})
                for item in report["findings"]]
    counts = {s: sum(f.severity == s for f in findings) for s in reversed(SEVERITY)}
    coverage = {}
    for row in report["coverage"]:
        status = row["status"]
        coverage[status] = coverage.get(status, 0) + 1
    blocked = threshold is not None and any(SEVERITY[f.severity] >= SEVERITY[threshold] for f in findings)
    return dict(report_sha256=fingerprint(report), complete=report["complete"], severity=counts,
                coverage=coverage, policy_threshold=threshold, policy_blocked=blocked,
                findings=sorted(findings, key=lambda f: (-SEVERITY[f.severity], f.path, f.side, f.line)))


def markdown(report, threshold=None):
    result = summarize(report, threshold)
    parts = ["# AI-CodeReviewer report", "",
             f"- Base: `{_plain(report['base'])}`", f"- Head: `{_plain(report['head'])}`",
             f"- Report fingerprint: `{result['report_sha256']}`",
             f"- Coverage complete: **{'yes' if result['complete'] else 'no'}**", "",
             "## Findings", "", "| Severity | Count |", "| --- | ---: |"]
    parts.extend(f"| {s} | {n} |" for s, n in result["severity"].items())
    parts.extend(["", "## Coverage", "", "| Status | Files |", "| --- | ---: |"])
    parts.extend(f"| {_plain(s)} | {n} |" for s, n in sorted(result["coverage"].items()))
    if threshold:
        parts.extend(["", f"Policy threshold: **{threshold}**; result: **{'blocked' if result['policy_blocked'] else 'not blocked by severity'}**."])
    for f in result["findings"]:
        parts.extend(["", f"### {_plain(f.severity.upper())} — {_plain(f.path)}:{f.line} ({f.side})",
                      "", _plain(f.message), "", "**Evidence:** " + _plain(f.evidence)])
    if not result["findings"]:
        parts.extend(["", "No supported findings were emitted. This does not prove absence of defects."])
    if report.get("mode") == "specialist-panel":
        decisions = {}
        for group in report["groups"]:
            status = group["verdict"]["status"]
            decisions[status] = decisions.get(status, 0) + 1
        parts += ["", "## Investigation outcomes", ""]
        parts.extend(f"- {_plain(s)}: {n}" for s, n in sorted(decisions.items()))
    parts.extend(["", "Model-generated suggestions require human review. Incomplete coverage is not a clean result.", ""])
    return "\n".join(parts), result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("report", type=Path)
    p.add_argument("--fail-on", choices=tuple(SEVERITY), help="Return 1 if a supported finding meets this severity")
    a = p.parse_args()
    report = json.loads(a.report.read_text(encoding="utf-8"))
    output, result = markdown(report, a.fail_on)
    print(output, end="")
    if not result["complete"]:
        return 2
    return 1 if result["policy_blocked"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
