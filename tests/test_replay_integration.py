"""End-to-end offline replay with the actual planner and Python context index."""
import copy
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from reviewer.audit import audit_report
from reviewer.baseline import review
from reviewer.context import RepositoryContext
from reviewer.diff import changes, iter_changed_lines, revision


class QuoteModel:
    def complete(self, prompt):
        data = json.loads(prompt.rsplit("\n", 1)[-1])
        for side, line, quote in iter_changed_lines(data["diff"]):
            if quote.strip():
                return json.dumps([dict(path=data["path"], side=side, line=line, quote=quote,
                                        category="testing", severity="low", message="fixture", evidence="fixture")])
        return "[]"


class ReplayIntegrationTests(unittest.TestCase):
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
        (self.repo / "test_a.py").write_text("from a import price\n\ndef test_price():\n    assert price() == 2\n")
        (self.repo / "a.py").write_text("def price():\n    return 1\n")
        run("add", ".")
        run("commit", "-m", "base")
        self.base = revision(self.repo, "HEAD")
        (self.repo / "a.py").write_text("def price():\n    return 2\n\ndef total():\n    return price() + 1\n\ndef discount():\n    return price() - 1\n")
        run("add", ".")
        run("commit", "-m", "head")
        self.head = revision(self.repo, "HEAD")

    def report(self, strategy, limit, syntax):
        context = RepositoryContext(self.repo, self.base, self.head, include_callers=strategy == "context",
                                    include_tests=strategy == "context", test_depth=2 if strategy == "context" else 1)
        report = review(changes(self.repo, self.base, self.head), QuoteModel(), limit, strategy=strategy,
                        syntax_aware=syntax, context=context, verify_citations=True)
        return json.loads(json.dumps(dict(base=self.base, head=self.head,
                                          limits=dict(max_chars=limit, max_context_chars=6000), **report)))

    def test_context_and_syntax_replay_from_pinned_revisions(self):
        report = self.report("context", 75, True)
        self.assertTrue(report["complete"])
        self.assertTrue(report["findings"])
        (self.repo / "a.py").write_text("dirty\n")
        result = audit_report(self.repo, report, replay_review=True, require_chunk_replay=True)
        self.assertEqual(result["checked_chunk_anchors"], len(report["findings"]))
        self.assertGreater(result["replayed_context_snippets"], 0)
        self.assertEqual(result["inference_requests"], 0)
        modified = copy.deepcopy(report)
        modified["coverage"][0]["chunks"][0]["context_notes"].append("forged")
        with self.assertRaisesRegex(ValueError, "plan or context"):
            audit_report(self.repo, modified, replay_review=True)

    def test_ast_adjusted_partition_is_replayed(self):
        # Find an actual AST-adjusted partition rather than assuming a fixed
        # Git header size or a particular physical-line cut.
        for limit in range(40, 110):
            report = self.report("chunked", limit, True)
            if report["complete"] and report["coverage"][0].get("syntax_applied"):
                break
        else:
            self.fail("Fixture did not exercise an AST-adjusted partition")
        result = audit_report(self.repo, report, replay_review=True, require_chunk_replay=True)
        self.assertGreater(result["checked_chunk_anchors"], 0)
        self.assertEqual(result["unreplayed_chunk_anchors"], 0)
