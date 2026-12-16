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
from reviewer.evaluate import NoFindingsControl


class CallerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)
        self.pkg = self.repo / "pkg"
        self.pkg.mkdir()
        self.target = self.pkg / "core.py"
        self.client = self.pkg / "client.py"
        self.target.write_text("def price(x):\n    return x + 1\n")
        self.client.write_text("from .core import price as quote\n"
                               "def total(n):\n    return quote(n)\n")
        self.git("init", "-q")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.invalid")

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.repo), *args], check=True, capture_output=True)

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-qm", "fixture")
        return revision(self.repo, "HEAD")

    def prepare(self, *, base=None, include=True, budget=6000):
        if base is None:
            base = self.commit()
            self.target.write_text("def price(x):\n    return x + 2\n")
        head = self.commit()
        self.diff = changes(self.repo, base, head)
        self.change = next(c for c in self.diff if c.path == "pkg/core.py")
        self.ctx = RepositoryContext(self.repo, base, head, budget, include_callers=include)

    def sites(self):
        snippets, _ = self.ctx.retrieve(self.change)
        return [s for s in snippets if s["role"] == "caller"]

    def test_alias_site_and_dirty_checkout(self):
        self.prepare()
        self.client.write_text("raise RuntimeError('working tree must remain unread')\n")
        sites = self.sites()
        self.assertEqual({s["side"] for s in sites}, {"LEFT", "RIGHT"})
        for s in sites:
            self.assertEqual((s["path"], s["symbol"], s["start"], s["end"], s["target"]),
                             ("pkg/client.py", "total", 3, 3, "price"))
            self.assertEqual(s["code"], "    return quote(n)")
        with patch("reviewer.context.CallerIndex", side_effect=AssertionError("rescan")):
            self.assertEqual(self.sites(), sites)

    def test_default_does_not_build_reverse_index(self):
        self.prepare(include=False)
        with patch("reviewer.context.CallerIndex", side_effect=AssertionError("unexpected scan")):
            self.assertFalse(self.sites())
        self.assertEqual(self.ctx.caller_stats(), {})

    def test_new_and_old_call_sites_cannot_mix(self):
        base = self.commit()
        self.target.write_text("def charge(x):\n    return x + 2\n")
        self.client.write_text("from pkg.core import charge\nvalue = charge(\n    8,\n)\n")
        self.prepare(base=base)
        sites = {s["side"]: s for s in self.sites()}
        self.assertEqual(sites["LEFT"]["target"], "price")
        right = sites["RIGHT"]
        self.assertEqual((right["target"], right["symbol"], right["start"], right["end"]),
                         ("charge", "<module>", 2, 4))
        self.assertEqual(right["code"], "value = charge(\n    8,\n)")
        self.assertNotEqual(sites["LEFT"]["blob"], right["blob"])

    def test_removed_api_uses_only_base_callers(self):
        base = self.commit()
        self.target.unlink()
        self.prepare(base=base)
        self.assertEqual([s["side"] for s in self.sites()], ["LEFT"])
        self.assertEqual(set(self.ctx.caller_stats()), {"LEFT"})

    def test_reexported_target_and_unrelated_homonym(self):
        (self.pkg / "__init__.py").write_text("from .core import price as cost\n")
        self.client.write_text("from pkg import cost as quote\nvalue = quote(5)\n")
        (self.pkg / "other.py").write_text("def price(n): return n\nvalue = price(9)\n")
        self.prepare()
        self.assertEqual([s["code"] for s in self.sites()], ["value = quote(5)"] * 2)

    def test_shadowing_and_recursion_do_not_count(self):
        self.client.write_text("from .core import price\ndef custom(price): return price(42)\n")
        self.target.write_text("def price(x):\n    return price(x - 1) if x else 1\n")
        base = self.commit()
        self.target.write_text("def price(x):\n    return price(x - 1) if x else 2\n")
        self.prepare(base=base)
        self.assertFalse(self.sites())

    def test_module_reassignment_suppresses_uncertain_caller(self):
        self.client.write_text("from .core import price\nprice = custom\nprice(1)\n")
        self.prepare()
        self.assertFalse(self.sites())

    def test_bounded_alias_resolution_stops_at_blob_limit(self):
        self.prepare()
        with patch("reviewer.callers.MAX_BLOBS", 1):
            self.assertFalse(self.sites())
        for stats in self.ctx.caller_stats().values():
            self.assertIn("caller_blob_limit", stats["notes"])

    def test_method_edit_ignores_unrelated_constructors(self):
        self.client.write_text("from .core import Cart\ncart = Cart()\n")
        code = "class Cart:\n    def price(self): return 1\n    def total(self): return self.price()\n"
        self.target.write_text(code)
        base = self.commit()
        self.target.write_text(code.replace("return 1", "return 2"))
        self.prepare(base=base)
        sites = self.sites()
        self.assertEqual([(s["target"], s["symbol"]) for s in sites], [("Cart.price", "Cart.total")] * 2)

    def test_initializer_edit_includes_constructor(self):
        self.client.write_text("from .core import Cart\ncart = Cart()\n")
        self.target.write_text("class Cart:\n    def __init__(self): self.count = 0\n")
        base = self.commit()
        self.target.write_text("class Cart:\n    def __init__(self): self.count = 1\n")
        self.prepare(base=base)
        self.assertEqual([s["target"] for s in self.sites()], ["Cart", "Cart"])

    def test_sensitive_blob_and_symlink_are_excluded(self):
        self.client.write_text('from .core import price\npassword = "fake-example"\nprice(4)\n')
        (self.pkg / "alias.py").symlink_to("client.py")
        self.prepare()
        self.assertFalse(self.sites())
        for stats in self.ctx.caller_stats().values():
            self.assertEqual(stats["eligible_files"], 2)
            self.assertIn("sensitive_source", stats["notes"])

    def test_sensitive_patch_excluded_on_both_sides(self):
        base = self.commit()
        self.target.write_text("def price(x):\n    return x + 2\n")
        self.client.write_text(self.client.read_text() + 'password = "fake-example"\n')
        self.prepare(base=base)
        model = Mock()
        model.complete.return_value = "[]"
        result = review(self.diff, model, strategy="context", context=self.ctx)
        self.assertFalse(result["complete"])
        self.assertEqual(model.complete.call_count, 1)
        self.assertNotIn("quote(n)", model.complete.call_args.args[0])
        self.assertNotIn("fake-example", model.complete.call_args.args[0])

    def test_caller_locations_remain_invalid_findings(self):
        self.prepare()
        model = Mock()
        model.complete.return_value = json.dumps([dict(path="pkg/client.py", line=3, side="RIGHT",
            category="correctness", severity="medium", message="bad", evidence="example")])
        report = review(self.diff, model, strategy="context", context=self.ctx)
        self.assertFalse(report["complete"])
        self.assertFalse(report["findings"])
        self.assertIn("quote(n)", model.complete.call_args.args[0])
        self.assertNotIn("quote(n)", json.dumps(report))
        self.assertIn("caller_scan", report)

    def test_limits_are_visible_and_preserve_diff_coverage(self):
        self.prepare()
        with patch("reviewer.callers.MAX_FILES", 1):
            report = review(self.diff, NoFindingsControl(), strategy="context", context=self.ctx)
        self.assertTrue(report["complete"])
        self.assertIn("caller_scan_partial", report["coverage"][0]["chunks"][0]["context_notes"])
        for stats in report["caller_scan"].values():
            self.assertEqual(stats["scanned_files"], 1)
            self.assertEqual(stats["notes"]["file_limit"], 1)

    def test_call_and_snippet_limits(self):
        self.client.write_text("from .core import price\n" + "price(1)\n" * 30)
        self.prepare(budget=650)
        with patch("reviewer.callers.MAX_CALLS", 5):
            snippets, notes = self.ctx.retrieve(self.change)
        self.assertLessEqual(len(json.dumps(snippets, separators=(",", ":"))), 650)
        self.assertIn("context_budget", notes)
        for stats in self.ctx.caller_stats().values():
            self.assertEqual(stats["calls_examined"], 5)
            self.assertIn("call_limit", stats["notes"])

    def test_non_python_files_do_not_trigger_index(self):
        (self.pkg / "notes.md").write_text("abc\n")
        self.prepare()
        from reviewer.diff import Change
        snippets, notes = self.ctx.retrieve(Change("notes.md", "+abc", frozenset({1}), True))
        self.assertFalse(snippets)
        self.assertEqual(notes, ["unsupported_language"])
        self.assertFalse(self.ctx.caller_stats())


class CallerOptionTests(unittest.TestCase):
    def test_callers_require_explicit_context_and_transmission_consent(self):
        for module, args in [(cli, ["BASE", "HEAD"]), (evaluate, ["cases.json", "--repositories", "."])]:
            for strategy, reason in [("diff", "requires context review"),
                                     ("chunked", "requires context review"),
                                     ("context", "Supply --allow-send-context")]:
                argv = ["test", *args, "--strategy", strategy, "--include-callers", "--allow-send-code",
                        "--endpoint", "http://localhost:1234", "--model", "test"]
                with patch.object(sys, "argv", argv), redirect_stderr(io.StringIO()) as err:
                    with self.assertRaises(SystemExit):
                        module.main()
                    self.assertIn(reason, err.getvalue())
