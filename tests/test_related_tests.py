"""Exercise optional test retrieval against synthetic, immutable Git revisions."""
import io
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import Mock, patch

from reviewer import cli, evaluate
from reviewer.baseline import review
from reviewer.context import RepositoryContext
from reviewer.diff import changes, revision


class TestContextTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.repo = Path(temp.name)
        self.git("init", "-q")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.invalid")
        self.core = self.repo / "price.py"
        self.core.write_text("def total(n): return n + 1\n")
        self.tests = self.repo / "tests"
        self.tests.mkdir()
        self.example = self.tests / "test_price.py"
        self.example.write_text("from price import total as cost\n"
                                "def test_total():\n    value = cost(3)\n    assert value == 4\n")

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.repo), *args], check=True, capture_output=True)

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-qm", "fixture")
        return revision(self.repo, "HEAD")

    def prepare(self, base=None):
        self.base = base or self.commit()
        self.core.write_text(self.core.read_text().replace("+ 1", "+ 2"))
        self.head = self.commit()
        self.diff = changes(self.repo, self.base, self.head)
        self.change = next(c for c in self.diff if c.path == "price.py")

    def get(self, *, tests=True, callers=False, budget=6000):
        self.ctx = RepositoryContext(self.repo, self.base, self.head, budget,
                                     include_callers=callers, include_tests=tests)
        self.items, self.notes = self.ctx.retrieve(self.change)
        return [s for s in self.items if s["role"] == "test"]

    def test_opt_in_includes_assertion_and_links_call(self):
        self.prepare()
        self.assertFalse(self.get(tests=False))
        self.assertEqual(self.ctx.caller_stats(), {})
        self.assertFalse(self.get(tests=False, callers=True))
        self.assertTrue(all("assert value" not in s["code"] for s in self.items))
        examples = self.get()
        self.assertEqual([s["side"] for s in examples], ["RIGHT", "LEFT"])
        for s in examples:
            self.assertEqual((s["symbol"], s["target"]), ("test_total", "total"))
            self.assertEqual((s["start"], s["end"], s["call_start"], s["call_end"]), (2, 4, 3, 3))
            self.assertIn("assert value == 4", s["code"])
        self.assertFalse(any(s["role"] == "caller" for s in self.items))

    def test_revision_specific_decorated_test_and_dirty_checkout(self):
        base = self.commit()
        self.example.write_text("from price import total\n@cases(1, 2)\nasync def test_total():\n"
                                "    assert total(\n        3\n    ) == 5\n")
        self.prepare(base)
        self.example.write_text("raise AssertionError('dirty checkout')\n")
        examples = {s["side"]: s for s in self.get()}
        self.assertIn("assert value == 4", examples["LEFT"]["code"])
        right = examples["RIGHT"]
        self.assertTrue(right["code"].startswith("@cases"))
        self.assertEqual((right["call_start"], right["call_end"]), (4, 6))
        self.assertNotEqual(right["blob"], examples["LEFT"]["blob"])

    def test_removed_test_only_visible_on_left(self):
        base = self.commit()
        self.example.unlink()
        self.prepare(base)
        self.assertEqual([s["side"] for s in self.get()], ["LEFT"])

    def test_method_inheritance_and_receiver_evidence(self):
        self.core.write_text("class Cart:\n    def total(self, n): return n + 1\n")
        self.example.rename(self.tests / "cart_test.py")
        (self.tests / "cart_test.py").write_text(
            "from price import Cart\nclass Local(Cart): pass\nclass TestCart:\n"
            "    def test_amount(self):\n        assert Local().total(2) == 3\n")
        self.prepare()
        item = self.get()[0]
        self.assertEqual(item["symbol"], "TestCart.test_amount")
        self.assertEqual(item["target"], "Cart.total")
        self.assertEqual(item["receiver_hint"], "inline_constructor")
        self.assertEqual(item["dispatch"]["receiver"], "Local")

    def test_names_decorators_defaults_helpers_and_shadowed_calls_do_not_match(self):
        self.example.write_text("from price import total\n"
                                "@register(total(1))\ndef test_total(x=total(2)): pass\n"
                                "def test_other(total): return total(1)\n"
                                "def test_nested():\n    def test_helper(): return total(2)\n"
                                "def test_deferred(): return lambda: total(3)\n"
                                "def helper(): return total(4)\n")
        (self.repo / "utility.py").write_text("from price import total\ndef test_total(): total(1)\n")
        self.prepare()
        self.assertFalse(self.get())

    def test_exact_name_can_displace_earlier_generic_use(self):
        (self.repo / "tests.py").write_text("from price import total\ndef test_total(): total(9)\n")
        self.example.write_text("from price import total\ndef test_general(): total(3)\n")
        self.prepare()
        with patch("reviewer.callers.MAX_SITES", 1):
            self.assertEqual([s["path"] for s in self.get()], ["tests.py"] * 2)
        self.assertIn("test_limit", self.ctx.caller_stats()["RIGHT"]["notes"])

    def test_combined_scan_deduplicates_and_retains_other_callers(self):
        (self.repo / "checkout.py").write_text("from price import total\namount = total(10)\n")
        self.prepare()
        examples = self.get(callers=True)
        self.assertEqual(len(examples), 2)
        self.assertEqual([s["path"] for s in self.items if s["role"] == "caller"], ["checkout.py"] * 2)
        for stats in self.ctx.caller_stats().values():
            self.assertEqual(stats["retained_test_links"], 1)
            self.assertEqual(stats["test_files_scanned"], 1)
            self.assertEqual(stats["scanned_files"], 3)

    def test_oversize_test_falls_back_to_smaller_test(self):
        self.example.write_text("from price import total\ndef test_total():\n    # " + "x" * 2500 +
                                "\n    total(1)\ndef test_short(): assert total(2) == 3\n")
        self.prepare()
        self.assertEqual([s["symbol"] for s in self.get(budget=950)], ["test_short"] * 2)
        self.assertIn("context_budget", self.notes)
        self.assertLessEqual(len(json.dumps(self.items, separators=(",", ":"))), 950)

    def test_oversize_test_still_allows_compact_caller(self):
        self.example.write_text("from price import total\ndef test_total():\n    # " + "x" * 2500 +
                                "\n    total(3)\n")
        self.prepare()
        self.assertFalse(self.get(callers=True, budget=950))
        self.assertEqual([s["code"] for s in self.items if s["role"] == "caller"], ["    total(3)"] * 2)
        self.assertIn("context_budget", self.notes)

    def test_multiple_calls_in_one_test_keep_one_link(self):
        self.example.write_text("from price import total\ndef test_total():\n    total(1)\n    total(2)\n")
        self.prepare()
        self.assertEqual(len(self.get(callers=True)), 2)
        self.assertFalse(any(s["role"] == "caller" for s in self.items))
        self.assertEqual(self.ctx.caller_stats()["RIGHT"]["retained_test_links"], 1)

    def test_module_priority_and_scan_limit(self):
        (self.tests / "test_a.py").write_text("from price import total\ndef test_other(): total(1)\n")
        self.prepare()
        with patch("reviewer.callers.MAX_FILES", 1):
            self.assertEqual([s["symbol"] for s in self.get()], ["test_total"] * 2)
        self.assertIn("caller_scan_partial", self.notes)
        self.assertEqual(self.ctx.caller_stats()["LEFT"]["notes"]["file_limit"], 1)

    def test_sensitive_test_removed_on_both_sides_before_scan(self):
        base = self.commit()
        self.example.write_text(self.example.read_text() + 'password = "not-a-real-key"\n')
        self.prepare(base)
        self.get()
        report = review(self.diff, evaluate.NoFindingsControl(), strategy="context", context=self.ctx)
        self.assertFalse(report["complete"])
        self.assertIn("skipped_sensitive", json.dumps(report))
        self.assertNotIn('"role": "test"', json.dumps(report))
        self.assertTrue(all(stats["test_files_scanned"] == 0 for stats in report["caller_scan"].values()))

    def test_unchanged_sensitive_test_excluded(self):
        self.example.write_text(self.example.read_text() + 'password = "not-a-real-key"\n')
        self.prepare()
        self.assertFalse(self.get())
        self.assertIn("sensitive_source", self.ctx.caller_stats()["LEFT"]["notes"])

    def test_test_lines_cannot_authorize_findings_and_code_is_omitted(self):
        self.prepare()
        self.get()
        model = Mock()
        model.complete.return_value = json.dumps([dict(path="tests/test_price.py", line=4, side="RIGHT",
            category="testing", severity="medium", message="wrong assertion", evidence="example")])
        report = review(self.diff, model, context=self.ctx, strategy="context")
        self.assertTrue(report["include_tests"])
        self.assertFalse(report["complete"])
        self.assertFalse(report["findings"])
        self.assertIn("assert value == 4", model.complete.call_args.args[0])
        self.assertIn("No tests were executed", model.complete.call_args.args[0])
        self.assertNotIn("assert value == 4", json.dumps(report))

    def test_options_require_context_and_consent_in_both_commands(self):
        for module, args in [(cli, ["BASE", "HEAD"]), (evaluate, ["cases.json", "--repositories", "."])]:
            for strategy, reason in [("diff", "requires context review"),
                                     ("chunked", "requires context review"),
                                     ("context", "Supply --allow-send-context")]:
                argv = ["test", *args, "--strategy", strategy, "--include-tests", "--allow-send-code",
                        "--endpoint", "http://localhost:1234", "--model", "test"]
                with patch.object(sys, "argv", argv), redirect_stderr(io.StringIO()) as err:
                    with self.assertRaises(SystemExit):
                        module.main()
                    self.assertIn(reason, err.getvalue())
        with self.assertRaisesRegex(ValueError, "requires context"):
            evaluate.evaluate([], self.repo, Mock(), include_tests=True)
