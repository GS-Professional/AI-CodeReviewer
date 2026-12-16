import io
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

from reviewer import cli, evaluate
from reviewer.baseline import review
from reviewer.context import RepositoryContext
from reviewer.diff import changes, revision


class ContextTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name) / "fixture"
        self.pkg = self.repo / "src" / "pkg"
        self.pkg.mkdir(parents=True)
        self.main = self.pkg / "main.py"
        self.helper = self.pkg / "helper.py"
        self.git("init", "-q")
        self.git("config", "user.email", "test@example.invalid")
        self.git("config", "user.name", "Test")
        self.helper.write_text("raise RuntimeError('never import')\n"
                               "def adjust(n):\n    return n + 100\n")
        self.main.write_text("from .helper import adjust as calculate\n"
                             "class A:\n    @staticmethod\n    async def run(n):\n"
                             "        return calculate(n)\n")
        self.base = self.commit()

    def git(self, *args):
        return subprocess.check_output(["git", "-C", str(self.repo), *args])

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-qm", "fixture")
        return revision(self.repo, "HEAD")

    def prepare(self, budget=6000):
        self.head = self.commit()
        diff = changes(self.repo, self.base, self.head)
        self.change = next(c for c in diff if c.path.endswith("main.py"))
        self.context = RepositoryContext(self.repo, self.base, self.head, budget)

    def edit(self):
        self.main.write_text(self.main.read_text().replace("calculate(n)", "calculate(n + 1)"))

    def test_base_head_alias_decorator_and_dirty_tree(self):
        self.edit()
        self.helper.write_text("def adjust(n):\n    return n + 200\n")
        self.prepare()
        self.helper.write_text("def adjust(n):\n    return n + 300\n")
        self.main.unlink()
        snippets, notes = self.context.retrieve(self.change)
        self.assertEqual(notes, [])
        by = {(s["side"], s["symbol"]): s for s in snippets}
        self.assertEqual(by["RIGHT", "A.run"]["start"], 3)
        self.assertEqual(by["LEFT", "A.run"]["end"], 5)
        self.assertIn("n + 100", by["LEFT", "adjust"]["code"])
        self.assertIn("n + 200", by["RIGHT", "adjust"]["code"])
        self.assertNotIn("n + 300", json.dumps(snippets))
        self.assertEqual(by["RIGHT", "adjust"]["path"], "src/pkg/helper.py")
        self.assertEqual(self.context.retrieve(self.change), (snippets, notes))

    def test_unchanged_import_and_local_callee(self):
        self.main.write_text("import pkg.helper as lib\n"
                             "def inc(n):\n    return n+1\n"
                             "def run(n):\n    return inc(lib.adjust(n))\n")
        self.prepare()
        items, _ = self.context.retrieve(self.change)
        self.assertIn("adjust", {s["symbol"] for s in items if s["side"] == "RIGHT"})
        self.assertIn("inc", {s["symbol"] for s in items})

    def right_callees(self):
        self.prepare()
        items, notes = self.context.retrieve(self.change)
        return {(s["path"], s["symbol"]) for s in items
                if s["side"] == "RIGHT" and s["role"] == "callee"}, notes

    def test_dotted_import_and_qualified_method(self):
        self.helper.write_text("class Tools:\n    @staticmethod\n    def adjust(x):\n        return x+1\n")
        self.main.write_text("import pkg.helper\nvalue = pkg.helper.Tools.adjust(3)\n")
        targets, _ = self.right_callees()
        self.assertEqual(targets, {("src/pkg/helper.py", "Tools.adjust")})

    def test_package_reexport_and_alias(self):
        (self.pkg / "__init__.py").write_text("from .api import scale as normalise\n")
        (self.pkg / "api.py").write_text("from .helper import adjust as scale\n")
        self.main.write_text("from pkg import normalise as run\nvalue = run(1)\n")
        targets, _ = self.right_callees()
        self.assertEqual(targets, {("src/pkg/helper.py", "adjust")})

    def test_relative_module_import_with_init(self):
        (self.pkg / "__init__.py").write_text("")
        self.main.write_text("from . import helper as tools\nvalue = tools.adjust(3)\n")
        targets, _ = self.right_callees()
        self.assertEqual(targets, {("src/pkg/helper.py", "adjust")})

    def test_reexported_class_method(self):
        (self.pkg / "__init__.py").write_text("from .helper import Tools\n")
        self.helper.write_text("class Tools:\n    @classmethod\n    def make(cls):\n        return cls()\n")
        self.main.write_text("from pkg import Tools as Factory\nvalue = Factory.make()\n")
        targets, _ = self.right_callees()
        self.assertEqual(targets, {("src/pkg/helper.py", "Tools.make")})

    def test_cycle_and_depth_guard(self):
        (self.pkg / "a.py").write_text("from .b import cycle\n")
        (self.pkg / "b.py").write_text("from .a import cycle\n")
        for i in range(5):
            (self.pkg / f"m{i}.py").write_text(f"from .m{i+1} import distant\n")
        self.main.write_text("from .a import cycle\nfrom .m0 import distant\ncycle()\ndistant()\n")
        targets, notes = self.right_callees()
        self.assertFalse(targets)
        self.assertIn("import_cycle", notes)
        self.assertIn("import_depth", notes)

    def test_method_calls_use_enclosing_class(self):
        self.main.write_text("class A:\n"
                             "    def adjust(self): return 1\n"
                             "    def run(self): return self.adjust()\n"
                             "    @classmethod\n"
                             "    def make(cls): return cls.build()\n"
                             "    @classmethod\n"
                             "    def build(cls): return cls()\n"
                             "class B:\n    def adjust(self): return 2\n")
        self.prepare()
        from reviewer.diff import Change
        # Review just the two changed call sites, like a small fragment.
        unit = Change(self.change.path, "", frozenset({3, 5}), True)
        items, _ = self.context.retrieve(unit)
        targets = {s["symbol"] for s in items if s["role"] == "callee"}
        self.assertEqual(targets, {"A.adjust", "A.build"})

    def test_function_parameter_and_local_assignment_shadow_import(self):
        self.main.write_text("from .helper import adjust\n"
                             "def one(adjust): return adjust(1)\n"
                             "def two(callback):\n    adjust = callback\n    return adjust(2)\n")
        targets, _ = self.right_callees()
        self.assertFalse(targets)

    def test_conflicting_imports_are_not_guessed(self):
        self.main.write_text("from .helper import adjust\nfrom .other import adjust\nadjust(1)\n")
        targets, notes = self.right_callees()
        self.assertFalse(targets)
        self.assertIn("ambiguous_symbol", notes)

    def test_syntax_aware_chunked_mode_never_attaches_other_code(self):
        self.main.write_text("from .helper import adjust\n" +
                             "".join(f"@decorator\ndef run{i}():\n    return adjust({i})\n" for i in range(5)))
        self.prepare()
        model = Mock()
        model.complete.return_value = "[]"
        result = review([self.change], model, 90, strategy="chunked",
                        context=self.context, syntax_aware=True)
        self.assertTrue(result["complete"])
        self.assertEqual(result["coverage"][0]["syntax_sides"], ["LEFT", "RIGHT"])
        self.assertGreater(model.complete.call_count, 2)
        patches = []
        for call in model.complete.call_args_list:
            data = json.loads(call.args[0].splitlines()[-1])
            self.assertEqual(set(data), {"path", "diff"})
            patches.append(data["diff"])
        for i in range(5):
            block = f"+@decorator\n+def run{i}():\n+    return adjust({i})"
            self.assertEqual(sum(block in patch for patch in patches), 1)

    def test_syntax_planning_skips_sensitive_patch_before_reading(self):
        self.main.write_text('password = "fake-secret-example"\n')
        self.prepare()
        model = Mock()
        with patch.object(self.context, "boundaries") as access:
            report = review([self.change], model, 35, strategy="chunked",
                            context=self.context, syntax_aware=True)
        access.assert_not_called()
        model.complete.assert_not_called()
        self.assertEqual(report["coverage"][0]["status"], "skipped_sensitive")

    def test_deleted_file_reads_base_only(self):
        self.main.unlink()
        self.prepare()
        items, _ = self.context.retrieve(self.change)
        self.assertEqual({s["side"] for s in items}, {"LEFT"})
        self.assertIn("adjust", {s["symbol"] for s in items})

    def test_sensitive_import_omitted_and_report_has_no_snippets(self):
        self.helper.write_text('password = "fake-not-real"\ndef adjust(n):\n    return n + 999\n')
        self.edit()
        self.prepare()
        model = Mock()
        model.complete.return_value = "[]"
        result = review([self.change], model, strategy="context", context=self.context)
        prompt = model.complete.call_args.args[0]
        self.assertNotIn("999", json.dumps([s["code"] for s in json.loads(prompt.splitlines()[-1])["context"]]))
        self.assertNotIn("fake-not-real", prompt)
        self.assertIn("sensitive_source", result["coverage"][0]["chunks"][0]["context_notes"])
        self.assertNotIn("return n", json.dumps(result))
        self.assertTrue(result["complete"])

    def test_no_findings_on_context_only_lines(self):
        self.edit()
        self.prepare()
        model = Mock()
        model.complete.return_value = json.dumps([dict(path=self.change.path, line=4,
            category="correctness", severity="medium", message="bad", evidence="e")])
        result = review([self.change], model, strategy="context", context=self.context)
        self.assertFalse(result["complete"])
        self.assertFalse(result["findings"])

    def test_invalid_python_and_budget_fall_back_to_patch(self):
        self.main.write_text("def broken(:\n")
        self.prepare(budget=30)
        snippets, notes = self.context.retrieve(self.change)
        self.assertFalse(snippets)
        self.assertEqual(notes, ["context_budget", "source_unavailable"])
        model = Mock()
        model.complete.return_value = "[]"
        self.assertTrue(review([self.change], model, strategy="context", context=self.context)["complete"])
        self.assertNotIn('"context":', model.complete.call_args.args[0])

    def test_serialized_budget_with_unicode(self):
        self.main.write_text("def run():\n    return '雪' * 5\n", encoding="utf-8")
        self.prepare(256)
        snippets, notes = self.context.retrieve(self.change)
        self.assertTrue(snippets)
        self.assertLessEqual(len(json.dumps(snippets, separators=(",", ":"))), 256)
        self.assertIn("context_budget", notes)

    def test_symlinks_never_supply_context(self):
        self.main.unlink()
        self.main.symlink_to(self.helper.name)
        self.prepare()
        items, notes = self.context.retrieve(self.change)
        self.assertIn("not_regular_python", notes)
        self.assertFalse(any(s["side"] == "RIGHT" for s in items))

    def test_ambiguous_absolute_module_does_not_guess(self):
        (self.repo / "pkg").mkdir()
        (self.repo / "pkg/helper.py").write_text("def adjust(x):\n    return x-10000\n")
        self.main.write_text("from pkg.helper import adjust\nvalue = adjust(10)\n")
        self.prepare()
        items, notes = self.context.retrieve(self.change)
        self.assertIn("ambiguous_module", notes)
        self.assertFalse(any(s["side"] == "RIGHT" and s["symbol"] == "adjust" for s in items))

    def test_oversize_dependency_keeps_enclosing_definition(self):
        self.helper.write_text("def adjust(n):\n    return n\n#" + "z" * 262144)
        self.edit()
        self.prepare()
        items, notes = self.context.retrieve(self.change)
        self.assertIn("source_budget", notes)
        self.assertIn("A.run", {s["symbol"] for s in items})
        self.assertFalse(any(s["side"] == "RIGHT" and s["symbol"] == "adjust" for s in items))

    def test_blob_limit_bounds_reads_and_reports_fallback(self):
        self.edit()
        self.prepare()
        with patch("reviewer.context.MAX_BLOBS", 1):
            items, notes = self.context.retrieve(self.change)
        self.assertEqual(len(self.context.cache), 1)
        self.assertIn("blob_budget", notes)
        self.assertEqual({s["side"] for s in items}, {"RIGHT"})

    def test_offline_evaluation_with_context(self):
        self.edit()
        self.prepare()
        manifest = self.repo.parent / "cases.json"
        manifest.write_text(json.dumps([dict(id="sample", repository="fixture", base=self.base,
                                             head=self.head, expected=[])]))
        args = ["evaluate", str(manifest), "--repositories", str(self.repo.parent),
                "--strategy", "context", "--no-findings-control"]
        with patch.object(sys, "argv", args), redirect_stdout(io.StringIO()) as output:
            self.assertEqual(evaluate.main(), 0)
        report = json.loads(output.getvalue())
        self.assertEqual(report["inference_requests"], 0)
        self.assertEqual(report["strategy"], "context")
        self.assertTrue(report["cases"][0]["coverage"][0]["chunks"][0]["context"])


class ConsentTests(unittest.TestCase):
    def test_explicit_consent_before_access(self):
        for module, args in [(cli, ["BASE", "HEAD"]), (evaluate, ["cases.json", "--repositories", "."])]:
            argv = ["test", *args, "--allow-send-code", "--strategy", "context",
                    "--endpoint", "http://localhost:1234", "--model", "test"]
            with patch.object(sys, "argv", argv), redirect_stderr(io.StringIO()) as err:
                with self.assertRaises(SystemExit):
                    module.main()
                self.assertIn("Supply --allow-send-context", err.getvalue())
