"""Exercise offline citation auditing against real, temporary Git commits."""
import copy
import hashlib
import subprocess
import tempfile
import unittest
from pathlib import Path

from reviewer.audit import audit_report
from reviewer.chunks import split_change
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
        patch = changes(self.repo, base, head)[0].patch
        patch_hash = fingerprint(patch)
        blob = git(self.repo, "rev-parse", base + ":test_a.py").decode().strip()
        context = dict(path="test_a.py", side="LEFT", blob=blob, role="test", symbol="test_a", start=1, end=1)
        support = dict(snippet=1, line=1, line_sha256=digest("assert old == 1"),
                       **{k: context[k] for k in ("path", "side", "blob", "role", "symbol")})
        finding = dict(path="a.py", side="RIGHT", line=1, citations=dict(
            patch_sha256=patch_hash, line_sha256=digest("new = 2"), support=[support]))
        self.report = dict(base=base, head=head, strategy="context", verify_citations=True, complete=True,
                           limits=dict(max_chars=24000), syntax_aware=False,
                           findings=[finding], coverage=[dict(path="a.py", status="reviewed", chunks=[
                               dict(patch_sha256=patch_hash, patch_chars=len(patch), added=1, deleted=1,
                                    error=None, context=[context])])])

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

    def split_report(self):
        # A small budget splits the deletion and addition into separate units.
        change = changes(self.repo, self.report["base"], self.report["head"])[0]
        units = split_change(change, 25)
        self.assertEqual(len(units), 2)
        report = copy.deepcopy(self.report)
        report.update(strategy="chunked", limits=dict(max_chars=25))
        report["coverage"][0]["chunks"] = [dict(patch_sha256=fingerprint(u.patch),
                                                patch_chars=len(u.patch), added=len(u.added_lines),
                                                deleted=len(u.deleted_lines), error=None) for u in units]
        finding = report["findings"][0]
        finding["citations"].update(patch_sha256=fingerprint(units[1].patch), support=[])
        return report

    def test_replay_real_split_and_wrong_chunk_anchor(self):
        report = self.split_report()
        result = audit_report(self.repo, report, require_chunk_replay=True)
        self.assertEqual(result["checked_chunk_anchors"], 1)
        self.assertEqual(result["unreplayed_chunk_anchors"], 0)
        # Both chunks exist and the RIGHT anchor exists globally, but not in chunk zero.
        report["findings"][0]["citations"]["patch_sha256"] = report["coverage"][0]["chunks"][0]["patch_sha256"]
        with self.assertRaisesRegex(ValueError, "outside reconstructed chunk"):
            audit_report(self.repo, report)

    def test_replay_rejects_forged_plan_metadata(self):
        for field, value in (("patch_sha256", "0" * 64), ("patch_chars", 999), ("added", 99), ("deleted", 99)):
            report = self.split_report()
            report["coverage"][0]["chunks"][0][field] = value
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "Chunk plan mismatch"):
                audit_report(self.repo, report)
        report = self.split_report()
        report["coverage"][0]["chunks"].pop(0)
        with self.assertRaisesRegex(ValueError, "Chunk count mismatch"):
            audit_report(self.repo, report)

    def test_replay_partial_review_preserves_successful_chunk(self):
        report = self.split_report()
        report["coverage"][0]["chunks"][0]["error"] = "CitationError"
        report["coverage"][0]["status"] = "failed"
        report["complete"] = False
        result = audit_report(self.repo, report)
        self.assertEqual(result["checked_chunk_anchors"], 1)
        self.assertFalse(result["complete_review"])

    def test_syntax_aware_replay_limit_is_explicit(self):
        report = self.split_report()
        report["syntax_aware"] = True
        self.assertEqual(audit_report(self.repo, report)["checked_chunk_anchors"], 1)
        report["coverage"][0]["syntax_applied"] = ["RIGHT"]
        result = audit_report(self.repo, report)
        self.assertEqual(result["checked_chunk_anchors"], 0)
        self.assertEqual(result["unreplayed_chunk_anchors"], 1)
        with self.assertRaisesRegex(ValueError, "replay unavailable"):
            audit_report(self.repo, report, require_chunk_replay=True)
        report["syntax_aware"] = False
        with self.assertRaisesRegex(ValueError, "Unexpected syntax-aware"):
            audit_report(self.repo, report)

    def test_rejects_invalid_replay_budget(self):
        for limit in (True, 0, -1, "25"):
            report = self.split_report()
            report["limits"]["max_chars"] = limit
            with self.subTest(limit=limit), self.assertRaisesRegex(ValueError, "Invalid patch budget"):
                audit_report(self.repo, report)
