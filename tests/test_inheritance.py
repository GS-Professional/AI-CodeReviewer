"""Static method dispatch and the context actually delivered for two Git revisions."""
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from reviewer._symbols import index
from reviewer.baseline import review
from reviewer.context import RepositoryContext, Source
from reviewer.diff import changes, revision
from reviewer.inheritance import MAX_CLASSES, MAX_PARENTS


ROOT = "class Root(object):\n    def send(self, value): return value + 1\n"


class MethodTests(unittest.TestCase):
    def resolve(self, code, method="send"):
        path = "example.py"
        source = Source(code.splitlines(), **index(code))
        context = RepositoryContext(Path("."), "base", "head")
        self.notes = set()
        targets = []
        for name, _, _, basis in source.calls:
            if name.endswith("." + method):
                found = context._callee({}, path, source, name, self.notes, basis=basis)
                if found:
                    targets.append((found.symbol[0], found.evidence))
        return targets

    def test_diamond_prefers_sibling_override_to_shared_ancestor(self):
        result = self.resolve(ROOT + """
class Left(Root): pass
class Right(Root):
    def send(self, value): return value + 2
class Child(Left, Right):
    def run(self): return self.send(1)
    @classmethod
    def other(cls): return cls.send(cls(), 1)
Child().send(1)
Child.send(Child(), 1)
def typed(obj: Child): return obj.send(1)
""")
        self.assertEqual([e.get("receiver_hint") for _, e in result],
                         ["self", "cls", "inline_constructor", None, "annotation"])
        for name, evidence in result:
            self.assertEqual(name, "Right.send")
            self.assertEqual(evidence["dispatch"], dict(path="example.py", receiver="Child", mro_index=2))

    def test_override_and_super_have_distinct_targets(self):
        result = self.resolve(ROOT + """
class Child(Root):
    def send(self, value): return super().send(value)
    def run(self): return self.send(2)
""")
        self.assertEqual([name for name, _ in result], ["Root.send", "Child.send"])
        self.assertEqual(result[0][1]["receiver_hint"], "super")
        self.assertNotIn("dispatch", result[1][1])

    def test_shadowed_or_unsupported_super(self):
        for prelude, method in [
            ("super = factory()\n", "def run(self): return super().send(1)"),
            ("", "def run(self, super): return super().send(1)"),
            ("", "def run(self): return super(Child, self).send(1)"),
            ("", "@staticmethod\n    def run(self): return super().send(1)"),
            ("", "def run(self): return lambda: super().send(1)"),
            ("", "def run(self): return [self.send(1) for self in values]"),
        ]:
            with self.subTest(method=method):
                self.assertFalse(self.resolve(prelude + ROOT + "class Child(Root):\n    " + method))

    def test_do_not_look_past_shadowing_attributes(self):
        for member in ("send = None", "@property\n    def send(self): return 1",
                       "def send(self): return 1\n    send = other", "class send: pass"):
            with self.subTest(member=member):
                self.assertFalse(self.resolve(ROOT + "class Mid(Root):\n    " + member +
                                              "\nclass Child(Mid): pass\nChild().send(1)"))
                self.assertIn("shadowed_method", self.notes)

    def test_mangled_method_cannot_be_inherited_by_spelling(self):
        self.assertFalse(self.resolve(ROOT.replace("send", "__send") +
                                      "class Child(Root):\n    def run(self): self.__send(1)", "__send"))

    def test_invalid_or_unknown_orders_do_not_guess(self):
        for code, reason in [
            ("class C(Root, Other): pass", "unresolved_base"),
            ("class C(Root, create()): pass", "dynamic_base"),
            ("class C(Root, metaclass=Meta): pass", "dynamic_base"),
            ("@decorate\nclass C(Root): pass", "dynamic_base"),
            ("class C(Root, Root): pass", "duplicate_base"),
            ("class A(C): pass\nclass C(A): pass", "inheritance_cycle"),
            ("class A(Root): pass\nclass C(Root, A): pass", "inconsistent_mro"),
            ("class Root: pass\nclass C(Root): pass", "ambiguous_symbol"),
        ]:
            with self.subTest(code=code):
                self.assertFalse(self.resolve(ROOT + code + "\nC().send(1)"))
                self.assertIn(reason, self.notes)

    def test_direct_override_needs_no_external_base(self):
        result = self.resolve(ROOT.replace("object", "External") + "Root().send(1)")
        self.assertEqual(result, [("Root.send", {"receiver_hint": "inline_constructor"})])

    def test_graph_limits(self):
        code = ROOT
        parent = "Root"
        for i in range(MAX_CLASSES):
            code += f"class C{i}({parent}): pass\n"
            parent = f"C{i}"
        self.assertEqual(self.resolve(code + f"C{MAX_CLASSES - 2}().send(1)")[0][0], "Root.send")
        self.assertFalse(self.resolve(code + f"{parent}().send(1)"))
        self.assertIn("inheritance_budget", self.notes)
        names = [f"B{i}" for i in range(MAX_PARENTS)]
        wide = ROOT + "".join(f"class {name}: pass\n" for name in names)
        self.assertFalse(self.resolve(wide + f"class C(Root,{','.join(names)}): pass\nC().send(1)"))
        self.assertIn("inheritance_budget", self.notes)


class RevisionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.repo = Path(temp.name)
        self.pkg = self.repo / "pkg"
        self.pkg.mkdir()
        self.git("init", "-q")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.invalid")
        (self.pkg / "__init__.py").write_text("from .base import Root as Parent\n")
        self.base_file = self.pkg / "base.py"
        self.base_file.write_text(ROOT)
        self.client = self.pkg / "client.py"

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.repo), *args], check=True, capture_output=True)

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-qm", "fixture")
        return revision(self.repo, "HEAD")

    def test_base_order_is_revision_specific(self):
        self.client.write_text("from pkg import Parent as P\n" + ROOT.replace("Root", "Other") +
                               "class Child(P, Other):\n    def send(self, x): return super().send(x)")
        base = self.commit()
        self.client.write_text(self.client.read_text().replace("P, Other", "Other, P").replace("send(x)", "send(x+1)"))
        head = self.commit()
        self.client.write_text("raise RuntimeError('dirty tree')\n")
        ctx = RepositoryContext(self.repo, base, head)
        items, _ = ctx.retrieve(changes(self.repo, base, head)[0])
        targets = {s["side"]: (s["symbol"], s["path"]) for s in items if s["role"] == "callee"}
        self.assertEqual(targets, {"LEFT": ("Root.send", "pkg/base.py"), "RIGHT": ("Other.send", "pkg/client.py")})

    def test_caller_evidence_and_diversity_with_reexport(self):
        self.client.write_text("from pkg import Parent as P\nclass Child(P):\n"
                               "    def send(self, x):\n        super().send(x)\n        super().send(x+1)\n")
        (self.pkg / "second.py").write_text("from .base import Root\nclass B(Root): pass\nB().send(3)\n")
        base = self.commit()
        self.base_file.write_text(ROOT.replace("+ 1", "+ 2"))
        head = self.commit()
        ctx = RepositoryContext(self.repo, base, head, include_callers=True)
        model = Mock()
        model.complete.return_value = "[]"
        report = review(changes(self.repo, base, head), model, context=ctx, strategy="context")
        self.assertTrue(report["complete"])
        snippets = report["coverage"][0]["chunks"][0]["context"]
        callers = [s for s in snippets if s["role"] == "caller"]
        self.assertEqual(len(callers), 4)
        self.assertEqual({(s["side"], s["dispatch"]["receiver"]) for s in callers},
                         {(side, cls) for side in ("LEFT", "RIGHT") for cls in ("Child", "B")})
        self.assertTrue(all(s["target"] == "Root.send" and s["dispatch"]["mro_index"] == 1 for s in callers))
        self.assertIn("super().send(x)", model.complete.call_args.args[0])
        self.assertNotIn("super().send(x)", json.dumps(report))

    def test_sensitive_base_stops_lookup(self):
        self.base_file.write_text('password = "not-a-real-key"\n' + ROOT)
        base = self.commit()
        self.client.write_text("from .base import Root\nclass C(Root): pass\nC().send(1)\n")
        head = self.commit()
        items, notes = RepositoryContext(self.repo, base, head).retrieve(changes(self.repo, base, head)[0])
        self.assertIn("sensitive_source", notes)
        self.assertFalse(any(s["path"] == "pkg/base.py" for s in items))
