"""Exercise offline citation auditing against real, temporary Git commits."""
import copy
import hashlib
import subprocess
import tempfile
import unittest
from pathlib import Path

from reviewer.audit import audit_report
from reviewer.diff import changes, git, revision
from reviewer.identity import fingerprint


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


class AuditTests(unittest.TestCase):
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
        (self.repo / "a.py").write_text("old = 1\n")
        (self.repo / "test_a.py").write_text("assert old == 1\n")
        run("add", ".")
        run("commit", "-m", "base")
        base = revision(self.repo, "HEAD")
        (self.repo / "a.py").write_text("new = 2\n")
        run("add", ".")
        run("commit", "-m", "head")
        head = revision(self.repo, "HEAD")
        patch_hash = fingerprint(changes(self.repo, base, head)[0].patch)
        blob = git(self.repo, "rev-parse", base + ":test_a.py").decode().strip()
        context = dict(path="test_a.py", side="LEFT", blob=blob, role="test", symbol="test_a", start=1, end=1)
        support = dict(snippet=1, line=1, line_sha256=digest("assert old == 1"),
                       **{k: context[k] for k in ("path", "side", "blob", "role", "symbol")})
        finding = dict(path="a.py", side="RIGHT", line=1, citations=dict(
            patch_sha256=patch_hash, line_sha256=digest("new = 2"), support=[support]))
        self.report = dict(base=base, head=head, strategy="context", verify_citations=True, complete=True,
                           findings=[finding], coverage=[dict(path="a.py", status="reviewed", chunks=[
                               dict(patch_sha256=patch_hash, error=None, context=[context])])])

    def test_pinned_source_even_after_worktree_changes(self):
        (self.repo / "a.py").write_text("dirty\n")
        (self.repo / "test_a.py").unlink()
        result = audit_report(self.repo, self.report)
        self.assertEqual((result["checked_anchors"], result["checked_support"], result["inference_requests"]), (1, 1, 0))
        self.assertEqual(result["report_sha256"], fingerprint(self.report))

    def test_tampered_anchor_and_support(self):
        for key in ("line_sha256", "patch_sha256"):
            report = copy.deepcopy(self.report)
            report["findings"][0]["citations"][key] = "0" * 64
            with self.subTest(key=key), self.assertRaises(ValueError):
                audit_report(self.repo, report)
        for key, value in (("line_sha256", "bad"), ("line", 2), ("snippet", True), ("blob", "bad"), ("side", "RIGHT")):
            report = copy.deepcopy(self.report)
            report["findings"][0]["citations"]["support"][0][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                audit_report(self.repo, report)

    def test_consistent_forged_blob_metadata_is_rejected(self):
        self.report["findings"][0]["citations"]["support"][0]["blob"] = "bad"
        self.report["coverage"][0]["chunks"][0]["context"][0]["blob"] = "bad"
        with self.assertRaisesRegex(ValueError, "blob or line mismatch"):
            audit_report(self.repo, self.report)

    def test_failed_chunk_and_duplicate_support(self):
        self.report["coverage"][0]["chunks"][0]["error"] = "CitationError"
        with self.assertRaisesRegex(ValueError, "successful chunk"):
            audit_report(self.repo, self.report)
        self.report["coverage"][0]["chunks"][0]["error"] = None
        support = self.report["findings"][0]["citations"]["support"]
        support.append(copy.deepcopy(support[0]))
        with self.assertRaisesRegex(ValueError, "Duplicate supporting"):
            audit_report(self.repo, self.report)

    def test_diff_left_and_empty_report(self):
        self.report["strategy"] = "diff"
        finding = self.report["findings"][0]
        finding["side"] = "LEFT"
        finding["citations"].update(line_sha256=digest("old = 1"), support=[])
        self.assertEqual(audit_report(self.repo, self.report)["checked_anchors"], 1)
        self.report["findings"] = []
        self.report["complete"] = False
        result = audit_report(self.repo, self.report)
        self.assertEqual(result["checked_anchors"], 0)
        self.assertFalse(result["complete_review"])

    def test_requires_pinned_revisions_and_verification(self):
        report = dict(self.report, head="HEAD")
        with self.assertRaisesRegex(ValueError, "immutable commits"):
            audit_report(self.repo, report)
        with self.assertRaisesRegex(ValueError, "citation verification"):
            audit_report(self.repo, dict(self.report, verify_citations=False))
