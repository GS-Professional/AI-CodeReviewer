"""Prepare and explicitly publish audited, non-blocking GitHub PR reviews."""
import argparse
import hashlib
import html
import json
import os
import re
from pathlib import Path
from urllib.request import Request, build_opener

from .audit import audit_report
from .diff import git, iter_changed_lines
from .identity import fingerprint
from .model import NoRedirect
from .panel import validate_panel
from .privacy import sensitive_diff
from .schema import Finding

REPO = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\Z")
SHA = re.compile(r"[0-9a-f]{40}\Z")
MAX_COMMENTS = 50


class GitHub:
    """Fixed HTTPS origin; no automatic retry or redirect of a write."""
    def __init__(self, repository, number, token):
        if not REPO.fullmatch(repository) or any(s in (".", "..") for s in repository.split("/")):
            raise ValueError("Invalid repository")
        if type(number) is not int or number < 1:
            raise ValueError("Valid PR number required")
        self.url = f"https://api.github.com/repos/{repository}/pulls/{number}"
        self.token = token
        self.headers = {"Accept": "application/vnd.github+json",
                        "X-GitHub-Api-Version": "2022-11-28", "Content-Type": "application/json",
                        "User-Agent": "AI-CodeReviewer"}
        if token:
            self.headers["Authorization"] = "Bearer " + token
        self.opener = build_opener(NoRedirect())

    def request(self, suffix="", payload=None):
        if payload is not None and not self.token:
            raise ValueError("GITHUB_TOKEN required for publication")
        body = None if payload is None else json.dumps(payload).encode()
        with self.opener.open(Request(self.url + suffix, data=body, headers=self.headers), timeout=30) as response:
            data = response.read(16 * 1024 * 1024 + 1)
        if len(data) > 16 * 1024 * 1024:
            raise ValueError("GitHub response too large")
        return json.loads(data)

    def pr(self):
        return self.request()

    def pages(self, resource, limit):
        result = []
        for page in range(1, limit + 1):
            rows = self.request(f"/{resource}?per_page=100&page={page}")
            if not isinstance(rows, list) or len(rows) > 100:
                raise ValueError("Invalid GitHub pagination")
            result.extend(rows)
            if len(rows) < 100:
                return result
        raise ValueError("GitHub pagination limit reached")

    def files(self):
        return self.pages("files", 31)

    def reviews(self):
        return self.pages("reviews", 20)

    def publish(self, payload):
        return self.request("/reviews", payload)


def _findings(repo, report):
    if report.get("complete") is not True:
        raise ValueError("Publishing requires a complete report")
    if report.get("mode") != "specialist-panel":
        audit_report(repo, report, replay_review=True, require_chunk_replay=True)
        return report["findings"]
    selected = validate_panel(report)
    audit_report(repo, report, replay_review=True, require_chunk_replay=True)
    return selected


def _pr_refs(pr, repository, number, *, allow_draft=False):
    if (pr["number"] != number or pr["base"]["repo"]["full_name"].lower() != repository.lower()
            or pr["state"] != "open" or (pr.get("draft") is True and not allow_draft)):
        raise ValueError("PR must be the requested open pull request; publication requires non-draft")
    refs = pr["base"]["sha"], pr["head"]["sha"]
    if not all(isinstance(r, str) and SHA.fullmatch(r) for r in refs):
        raise ValueError("Invalid PR revision")
    return refs


def _plain(value):
    # Prevent active Markdown, raw HTML and notification mentions in model text.
    value = html.escape(value, quote=False).replace("@", "@\u200b")
    return re.sub(r"([\\`*_{}\[\]()#+!|~.\-])", r"\\\1", value)


def prepare(repo, report, api, repository, number):
    """Read-only preview, tied to the live PR and audited local source."""
    pr = api.pr()
    base_tip, head = _pr_refs(pr, repository, number)
    binding = report.get("pull_request")
    if binding is not None and binding != dict(repository=repository.lower(), number=number, base_tip=base_tip, head=head):
        raise ValueError("Report is bound to a different PR snapshot")
    if head != report["head"]:
        raise ValueError("PR head changed")
    merge_bases = git(repo, "merge-base", "--all", base_tip, head).decode().splitlines()
    if merge_bases != [report["base"]]:
        raise ValueError("Report base must be the unique PR merge base")
    findings = _findings(repo, report)
    if len(findings) > MAX_COMMENTS:
        raise ValueError("Too many findings for a single review")
    files = {}
    for row in api.files():
        if row["filename"] in files:
            raise ValueError("Duplicate PR file")
        files[row["filename"]] = row
    count = pr.get("changed_files")
    if count is not None and (type(count) is not int or count != len(files)):
        raise ValueError("PR file list is incomplete")
    comments, seen = [], set()
    for item in findings:
        f = Finding.parse({k: v for k, v in item.items() if k != "citations"})
        if sensitive_diff(f.path, f.message + "\n" + f.evidence):
            raise ValueError("Potentially sensitive comment")
        row = files.get(f.path, {})
        if row.get("status") not in ("added", "modified", "removed", "changed") or not isinstance(row.get("patch"), str):
            raise ValueError("Unmapped, renamed or truncated PR file")
        anchors = {(side, line): quote for side, line, quote in iter_changed_lines(row["patch"])}
        quote = anchors.get((f.side, f.line))
        if quote is None or hashlib.sha256(quote.encode()).hexdigest() != item["citations"]["line_sha256"]:
            raise ValueError("PR patch anchor mismatch")
        key = f.path, f.side, f.line, f.category, " ".join(f.message.split())
        if key in seen:
            continue
        seen.add(key)
        comments.append(dict(path=f.path, side=f.side, line=f.line,
                             body=f"**AI review suggestion ({f.severity}, {f.category})**\n\n"
                                  + _plain(f.message) + "\n\nEvidence: " + _plain(f.evidence)))
    report_hash = fingerprint(report)
    comments.sort(key=lambda c: (c["path"], c["side"], c["line"], c["body"]))
    review_key = fingerprint(dict(head=head, comments=comments))
    payload = dict(commit_id=head, event="COMMENT",
                   body=f"AI-CodeReviewer: {len(comments)} evidence-linked suggestion(s). "
                        "Model-generated; human review required.\n\n"
                        f"<!-- ai-codereviewer:{report_hash} -->\n"
                        f"<!-- ai-codereviewer-content:{review_key} -->", comments=comments)
    plan = dict(repository=repository, number=number, base_tip=base_tip, head=head,
                report_sha256=report_hash, review_key=review_key, payload=payload)
    return dict(plan, plan_sha256=fingerprint(plan))


def publish(api, plan, approved_sha):
    """Require explicit plan approval; check current refs and prior review marker."""
    if approved_sha != plan["plan_sha256"] or fingerprint({k: v for k, v in plan.items() if k != "plan_sha256"}) != approved_sha:
        raise ValueError("Approved preview fingerprint does not match")
    if not plan["payload"]["comments"]:
        raise ValueError("No comments to publish")
    payload = plan["payload"]
    if payload.get("event") != "COMMENT" or payload.get("commit_id") != plan["head"]:
        raise ValueError("Invalid review payload")
    marker = f"<!-- ai-codereviewer:{plan['report_sha256']} -->"
    content = f"<!-- ai-codereviewer-content:{plan['review_key']} -->"
    if plan["review_key"] != fingerprint(dict(head=plan["head"], comments=payload["comments"])) or any(m not in payload["body"] for m in (marker, content)):
        raise ValueError("Invalid review fingerprint")
    if any(any(m in (r.get("body") or "") for m in (marker, content)) for r in api.reviews()):
        raise ValueError("Report already published; inspect existing reviews")
    if _pr_refs(api.pr(), plan["repository"], plan["number"]) != (plan["base_tip"], plan["head"]):
        raise ValueError("PR changed since preview")
    return api.publish(plan["payload"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("repository")
    parser.add_argument("number", type=int)
    parser.add_argument("--repo", type=Path, default=Path("."))
    parser.add_argument("--publish", action="store_true")
    parser.add_argument("--approve-plan", help="SHA-256 from a manually inspected preview")
    opts = parser.parse_args()
    if opts.publish != bool(opts.approve_plan):
        parser.error("Publishing requires both --publish and --approve-plan")
    try:
        with opts.report.open("rb") as stream:
            data = stream.read(64 * 1024 * 1024 + 1)
        if len(data) > 64 * 1024 * 1024:
            raise ValueError("Report exceeds 64 MiB")
        api = GitHub(opts.repository, opts.number, os.environ.get("GITHUB_TOKEN"))
        plan = prepare(opts.repo, json.loads(data), api, opts.repository, opts.number)
        result = publish(api, plan, opts.approve_plan) if opts.publish else plan
        print(json.dumps(result, indent=2))
    except Exception as exc:
        # Avoid leaking credentials, source or server response bodies.
        parser.exit(2, f"GitHub review failed: {type(exc).__name__}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
