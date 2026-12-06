import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock
from urllib.error import HTTPError
from reviewer.diff import changes, revision, added_lines
from reviewer.model import HTTPModel
from reviewer.baseline import review
from reviewer.evaluate import evaluate

class RepositoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.repo = self.root / "fixture"
        self.repo.mkdir()
        self.git("init", "-q")
        self.git("config", "user.email", "test@example.invalid")
        self.git("config", "user.name", "Test")
        (self.repo / "a[1].py").write_text("x = 1\n")
        (self.repo / "deleted.txt").write_text("old\n")
        self.base = self.commit()
        (self.repo / "a[1].py").write_text("x = 2\n")
        (self.repo / "deleted.txt").unlink()
        (self.repo / "binary.dat").write_bytes(b"\0\xff")
        self.head = self.commit()

    def git(self, *args):
        return subprocess.check_output(["git", "-C", str(self.repo), *args])

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-qm", "fixture")
        return revision(self.repo, "HEAD")

    def test_real_git(self):
        by = {c.path: c for c in changes(self.repo, self.base, self.head)}
        self.assertEqual(by["a[1].py"].added_lines, {1})
        self.assertTrue(by["deleted.txt"].reviewable)
        self.assertEqual(by["deleted.txt"].deleted_lines, {1})
        self.assertEqual(by["binary.dat"].skip_reason, "binary")
        self.assertEqual(changes(self.repo, self.head, self.head), [])

    def test_eval(self):
        model = Mock()
        model.complete.return_value = json.dumps([dict(path="a[1].py", line=1, category="correctness", severity="high", message="fixture", evidence="fixture")])
        result = evaluate([dict(id="case", repository="fixture", base=self.base, head=self.head,
                                expected=[dict(path="a[1].py", line=1)])], self.root, model)
        self.assertEqual(result["micro"]["tp"], 1)
        self.assertEqual(result["complete_cases"], 0)
        with self.assertRaises(ValueError):
            evaluate([], self.root, model)

    def test_hunk_unicode_separator(self):
        self.assertEqual(added_lines("@@ -0,0 +1,2 @@\n+a\u2028b\n+c\n"), {1, 2})

class ModelTests(unittest.TestCase):
    def test_retry_and_usage(self):
        model = HTTPModel("https://example.invalid/api", "test", sleep=lambda _: None)
        response = Mock()
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        response.read.return_value = json.dumps({"choices":[{"message":{"content":"[]"}}],
                                                "usage":{"prompt_tokens":7,"completion_tokens":2}}).encode()
        model.opener = Mock()
        model.opener.open.side_effect = [HTTPError("url", 429, "rate", {}, None), response]
        self.assertEqual(model.complete("test"), "[]")
        self.assertEqual(model.stats()["requests"], 2)
        self.assertEqual(model.stats()["prompt_tokens"], 7)

    def test_nonretryable(self):
        model = HTTPModel("https://example.invalid/api", "test", sleep=lambda _: None)
        model.opener = Mock()
        model.opener.open.side_effect = HTTPError("url", 401, "auth", {}, None)
        with self.assertRaises(HTTPError):
            model.complete("test")
        self.assertEqual(model.requests, 1)

    def test_validation_retry(self):
        from reviewer.diff import Change
        model = Mock()
        model.complete.side_effect = ["not json", "[]"]
        result = review([Change("a", "+x", frozenset({1}), True)], model)
        self.assertTrue(result["complete"])
        self.assertEqual(result["coverage"][0]["attempts"], 2)

    def test_budget(self):
        model = HTTPModel("https://example.invalid/api", "test", max_requests=1, sleep=lambda _: None)
        model.opener = Mock()
        model.opener.open.side_effect = HTTPError("url", 429, "rate", {}, None)
        with self.assertRaises(RuntimeError):
            model.complete("test")
        self.assertEqual(model.requests, 1)
