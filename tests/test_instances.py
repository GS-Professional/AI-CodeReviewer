"""Exercise both directions of static instance lookup on pinned Git revisions."""
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from reviewer.baseline import review
from reviewer.context import RepositoryContext
from reviewer.diff import changes, revision

SERVICE = """\
class Service:
    def send(self, value):
        return value + 10
"""


class InstanceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.repo = Path(temp.name)
        self.pkg = self.repo / "pkg"
        self.pkg.mkdir()
        self.service = self.pkg / "service.py"
        self.client = self.pkg / "client.py"
        self.service.write_text(SERVICE)
        self.git("init", "-q")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.invalid")

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.repo), *args], check=True, capture_output=True)

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-qm", "fixture")
        return revision(self.repo, "HEAD")

    def prepare(self, client, budget=6000):
        self.client.write_text(client)
        base = self.commit()
        self.service.write_text(self.service.read_text().replace("+ 10", "+ 20"))
        head = self.commit()
        self.context = RepositoryContext(self.repo, base, head, budget, include_callers=True)
        self.diff = changes(self.repo, base, head)
        self.assertEqual(len(self.diff), 1)
        return self.context.retrieve(self.diff[0])[0]

    def callers(self, client, budget=6000):
        return [s for s in self.prepare(client, budget) if s["role"] == "caller"]

    def assert_sites(self, sites, basis, symbol="run"):
        self.assertEqual([s["side"] for s in sites], ["RIGHT", "LEFT"])
        for s in sites:
            self.assertEqual(s["path"], "pkg/client.py")
            self.assertEqual(s["target"], "Service.send")
            self.assertEqual(s["symbol"], symbol)
            self.assertEqual(s["receiver_hint"], basis)

    def test_local_constructor_alias_and_import_reexport(self):
        (self.pkg / "__init__.py").write_text("from .service import Service as Backend\n")
        sites = self.callers("from pkg import Backend as Worker\n"
                             "def run():\n    worker = Worker()\n    other = worker\n    return other.send(1)\n")
        self.assert_sites(sites, "constructor")
        self.assertEqual(sites[0]["start"], 5)

    def test_inline_multiline_qualified_constructor(self):
        sites = self.callers("import pkg.service as lib\n"
                             "def run():\n    return lib.Service(\n    ).send(1)\n")
        self.assert_sites(sites, "inline_constructor")
        self.assertEqual((sites[0]["start"], sites[0]["end"]), (3, 4))

    def test_module_binding_and_same_line_call(self):
        sites = self.callers("from .service import Service\ns = Service(); s.send(1)\n")
        self.assert_sites(sites, "constructor", "<module>")

    def test_annotated_parameters_and_quoted_forward_reference(self):
        sites = self.callers("from .service import Service\n"
                             "def run(obj: Service, /): return obj.send(1)\n"
                             "async def other(*, client: 'Service'):\n    return client.send(2)\n")
        self.assertEqual(len(sites), 4)
        for name in ("run", "other"):
            self.assert_sites([s for s in sites if s["symbol"] == name], "annotation", name)

    def test_nontrivial_type_hints_are_not_evaluated(self):
        sites = self.callers("from .service import Service\n"
                             "def maybe(obj: Service | None): return obj.send(1)\n"
                             "def expression(obj: 'Service()'): return obj.send(1)\n"
                             "def many(obj: list[Service]): return obj.send(1)\n")
        self.assertFalse(sites)

    def test_reassigned_and_branch_local_receivers_are_ignored(self):
        sites = self.callers("from .service import Service\n"
                             "def run(obj: Service, replacement):\n"
                             "    obj = replacement\n    return obj.send(1)\n"
                             "def branch(enabled):\n    if enabled: obj = Service()\n    return obj.send(1)\n"
                             "def swapped():\n    obj = Service()\n    obj = other()\n    return obj.send(1)\n")
        self.assertFalse(sites)

    def test_shadowed_constructor_and_out_of_order_calls(self):
        sites = self.callers("from .service import Service\n"
                             "def run(Service):\n    obj = Service()\n    return obj.send(1)\n"
                             "def later():\n    obj.send(2)\n    obj = Service()\n")
        self.assertFalse(sites)

    def test_nested_expression_scopes_do_not_inherit_receiver(self):
        sites = self.callers("from .service import Service\n"
                             "def run(obj: Service):\n    return lambda obj: obj.send(1)\n"
                             "def other(obj: Service):\n    return [obj.send(2) for obj in values]\n")
        self.assertFalse(sites)

    def test_factory_with_same_named_nested_function_is_not_a_class(self):
        self.service.write_text("def Service():\n    def send(n): return n + 10\n    return send\n")
        self.assertFalse(self.callers("from .service import Service\nService().send(1)\n"))

    def test_duplicate_methods_and_ambiguous_classes(self):
        self.service.write_text(SERVICE + "    def send(self, value): return value\n")
        self.assertFalse(self.callers("from .service import Service\nService().send(1)\n"))

    def test_conflicting_typed_assignment_is_not_guessed(self):
        sites = self.callers("from .service import Service\n"
                             "def run():\n    obj: Other = Service()\n    return obj.send(1)\n")
        self.assertFalse(sites)

    def test_changed_call_reads_the_matching_implementation_on_each_side(self):
        self.client.write_text("from .service import Service\n"
                               "def run(obj: Service):\n    return obj.send(1)\n")
        base = self.commit()
        self.client.write_text(self.client.read_text().replace("send(1)", "send(2)"))
        self.service.write_text(SERVICE.replace("+ 10", "+ 20"))
        head = self.commit()
        self.service.write_text(SERVICE.replace("+ 10", "+ 999"))
        context = RepositoryContext(self.repo, base, head)
        diff = changes(self.repo, base, head)
        client = next(c for c in diff if c.path == "pkg/client.py")
        items, _ = context.retrieve(client)
        by_side = {s["side"]: s for s in items if s["role"] == "callee"}
        self.assertIn("+ 10", by_side["LEFT"]["code"])
        self.assertIn("+ 20", by_side["RIGHT"]["code"])
        for s in by_side.values():
            self.assertEqual(s["symbol"], "Service.send")
            self.assertEqual(s["receiver_hint"], "annotation")

    def test_two_sided_caller_priority_and_metadata_with_tight_budget(self):
        self.service.write_text(SERVICE.replace("return", "# " + "x" * 450 + "\n        return"))
        items = self.prepare("from .service import Service\ndef run(x: Service): return x.send(4)\n", 850)
        self.assert_sites([s for s in items if s["role"] == "caller"], "annotation")
        self.assertLessEqual(len(json.dumps(items, separators=(",", ":"))), 850)
        model = Mock()
        model.complete.return_value = "[]"
        result = review(self.diff, model, context=self.context, strategy="context")
        self.assertTrue(result["complete"])
        self.assertIn("x.send(4)", model.complete.call_args.args[0])
        self.assertNotIn("x.send(4)", json.dumps(result))
        self.assertIn("receiver_hint", json.dumps(result))

    def test_sensitive_implementation_cannot_be_retrieved_via_inference(self):
        self.service.write_text('password = "not-a-real-key"\n' + SERVICE)
        base = self.commit()
        self.client.write_text("from .service import Service\nService().send(1)\n")
        head = self.commit()
        items, notes = RepositoryContext(self.repo, base, head).retrieve(changes(self.repo, base, head)[0])
        self.assertFalse(items)
        self.assertIn("sensitive_source", notes)
