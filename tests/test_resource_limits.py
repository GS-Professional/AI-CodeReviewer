import subprocess
import tempfile
import unittest
from pathlib import Path
from reviewer.diff import changes, git, revision, GitOutputLimit

class ResourceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = Path(self.tmp.name)
        self.run_git("init", "-q")
        self.run_git("config", "user.name", "Test")
        self.run_git("config", "user.email", "test@example.invalid")
        (self.repo / "a.py").write_text("x = 1\n")
        self.base = self.commit()
        (self.repo / "a.py").write_text("x = " + "1" * 10000 + "\n")
        (self.repo / "b.py").write_text("y = 1\n")
        self.head = self.commit()

    def run_git(self, *args):
        subprocess.run(["git", "-C", str(self.repo), *args], check=True, capture_output=True)

    def commit(self):
        self.run_git("add", "-A")
        self.run_git("commit", "-qm", "fixture")
        return revision(self.repo, "HEAD")

    def test_stdout_limit(self):
        with self.assertRaises(GitOutputLimit):
            git(self.repo, "show", self.head + ":a.py", max_bytes=100)

    def test_large_file_explicit_skip(self):
        by = {c.path: c for c in changes(self.repo, self.base, self.head, max_patch_bytes=500)}
        self.assertEqual(by["a.py"].skip_reason, "ingestion_patch_budget")
        self.assertTrue(by["b.py"].reviewable)

    def test_file_count_limit(self):
        with self.assertRaises(GitOutputLimit):
            changes(self.repo, self.base, self.head, max_files=1)

    def test_total_limit(self):
        by = {c.path: c for c in changes(self.repo, self.base, self.head, max_total_bytes=50)}
        self.assertFalse(by["a.py"].reviewable)
        self.assertFalse(by["b.py"].reviewable)
