"""Exercise replay controls and comparison against real Git diffs."""
import copy
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from reviewer.audit import audit_report
from reviewer.chunks import split_change
from reviewer.diff import changes, revision
from reviewer.identity import fingerprint
from reviewer.replay import replay_report


class ReplayTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.repo = Path(temp.name)

        def run(*args):
            subprocess.run(["git", "-C", str(self.repo), *args], check=True,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        run("init")
        run("config", "user.name", "Fixture")
        run("config", "user.email", "fixture@example.invalid")
        source = self.repo / "a.py"
        source.write_text("old = 1\n")
        run("add", ".")
        run("commit", "-m", "base")
        base = revision(self.repo, "HEAD")
        source.write_text("new = 2\n")
        run("add", ".")
        run("commit", "-m", "head")
        head = revision(self.repo, "HEAD")
        self.changes = changes(self.repo, base, head)
        self.units = split_change(self.changes[0], 25)
        self.assertEqual(len(self.units), 2)
        self.report = dict(base=base, head=head, strategy="context", verify_citations=True,
                           syntax_aware=True, include_callers=False, include_tests=False,
                           test_depth=None, limits=dict(max_chars=25, max_context_chars=6000),
                           caller_scan={}, complete=True, findings=[], coverage=[dict(
                               path="a.py", status="reviewed", attempts=2, error=None,
                               syntax_applied=["RIGHT"], chunks=[dict(
                                   patch_sha256=fingerprint(u.patch), patch_chars=len(u.patch),
                                   added=len(u.added_lines), deleted=len(u.deleted_lines),
                                   attempts=1, error=None, citation_errors=[], context=[], context_notes=[])
                                   for u in self.units])])
        self.original = copy.deepcopy(self.report)

    def run_replay(self, repo, report, changes, control):
        for u in self.units:
            self.assertEqual(control.complete("Instructions\n" + json.dumps(dict(path=u.path, diff=u.patch))), "[]")
        return copy.deepcopy(self.original)

    def check(self, report=None, *, audit=False):
        report = self.report if report is None else report
        with patch("reviewer.replay._run_replay", side_effect=self.run_replay):
            if audit:
                return audit_report(self.repo, report, replay_review=True, require_chunk_replay=True)
            return replay_report(self.repo, report, self.changes)

    def test_no_findings_still_replays_every_unit(self):
        result = self.check(audit=True)
        self.assertEqual(result["replayed_units"], 2)
        self.assertEqual(result["replayed_context_snippets"], 0)
        self.assertEqual(result["checked_anchors"], 0)
        self.report["coverage"] = []
        with self.assertRaisesRegex(ValueError, "plan or context"):
            self.check()

    def test_context_and_plan_metadata_are_compared(self):
        for key, value in (("context", [{"path": "forged.py"}]), ("context_notes", ["forged"]),
                           ("added", 99), ("patch_sha256", "0" * 64)):
            report = copy.deepcopy(self.report)
            report["coverage"][0]["chunks"][0][key] = value
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "plan or context"):
                self.check(report)

    def test_retry_bookkeeping_does_not_affect_planning(self):
        row = self.report["coverage"][0]
        row.update(status="failed", error="CitationError", attempts=3)
        row["chunks"][0].update(error="CitationError", attempts=2, citation_errors=["anchor_quote_mismatch"])
        self.report["complete"] = False
        self.assertEqual(self.check()["replayed_units"], 2)
        self.report["complete"] = True
        with self.assertRaisesRegex(ValueError, "completion"):
            self.check()

    def test_caller_scan_mismatch(self):
        self.report["caller_scan"] = {"LEFT": {"scanned_files": 999}}
        with self.assertRaisesRegex(ValueError, "Caller scan"):
            self.check()

    def test_anchor_must_belong_to_regenerated_chunk(self):
        import hashlib

        finding = dict(path="a.py", side="RIGHT", line=1, citations=dict(
            patch_sha256=fingerprint(self.units[1].patch),
            line_sha256=hashlib.sha256(b"new = 2").hexdigest(), support=[]))
        self.report["findings"] = [finding]
        self.assertEqual(self.check(audit=True)["checked_chunk_anchors"], 1)
        finding["citations"]["patch_sha256"] = fingerprint(self.units[0].patch)
        with self.assertRaisesRegex(ValueError, "outside regenerated request"):
            self.check(audit=True)
        finding["citations"]["patch_sha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "outside regenerated request"):
            self.check()
