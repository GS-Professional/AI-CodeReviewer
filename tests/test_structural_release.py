import copy
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from reviewer.audit import audit_report
from reviewer.baseline import review
from reviewer.context import RepositoryContext
from reviewer.diff import changes, revision
from reviewer.evaluate import NoFindingsControl
from reviewer.gate import assess
from reviewer.identity import fingerprint
from reviewer.report import markdown
from reviewer.structural import index


class StructuralTests(unittest.TestCase):
    def test_javascript_functions_arrow_and_comments(self):
        regions, calls = index("sample.js", """function price(x) {
    // pretend(x) { }
    const label = "fake(x) }";
    return adjust(x);
}
const total = (x) => {
    return price(x);
};
""")
        self.assertEqual([(r.name, r.start, r.end) for r in regions], [("price", 1, 5), ("total", 6, 8)])
        self.assertEqual(calls, (("adjust", 4), ("price", 7)))

    def test_cpp_functions_qualifiers_and_control_flow(self):
        regions, calls = index("sample.cpp", """inline bool allowed(int n) {
    if (n < 0) { return false; }
    return check(n);
}
bool Engine::ready() const { return allowed(2); }
""")
        self.assertEqual([r.name for r in regions], ["allowed", "ready"])
        self.assertEqual([c[0] for c in calls], ["check", "allowed"])

    def test_ts_return_type_and_unsupported_fallback(self):
        regions, _ = index("sample.ts", "function size(n: number): number { return n; }")
        self.assertEqual([r.name for r in regions], ["size"])
        self.assertEqual(index("bad.js", "function f() { return `x ${1}`; }"), ((), ()))
        self.assertEqual(index("bad.cpp", 'auto x = R"(brace{)";'), ((), ()))
        self.assertEqual(index("bad.js", "function f() {"), ((), ()))

    def test_pinned_structural_context_and_replay(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            def git(*args):
                subprocess.run(["git", "-C", str(repo), *args], check=True,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            git("init")
            git("config", "user.name", "Fixture")
            git("config", "user.email", "fixture@example.invalid")
            (repo / "limit.hpp").write_text("inline bool allowed(int n) {\n    return n <= 10;\n}\n")
            (repo / "caller.cpp").write_text("bool send(int n) { return allowed(n); }\n")
            git("add", ".")
            git("commit", "-m", "base")
            base = revision(repo, "HEAD")
            (repo / "limit.hpp").write_text("inline bool allowed(int n) {\n    return n < 10;\n}\n")
            git("add", ".")
            git("commit", "-m", "head")
            head = revision(repo, "HEAD")
            diff = changes(repo, base, head)
            context = RepositoryContext(repo, base, head, structured=True)
            snippets, notes = context.retrieve(diff[0])
            self.assertIn("structural_heuristic", notes)
            self.assertTrue(any(s["role"] == "structural_definition" for s in snippets))
            self.assertTrue(any(s["role"] == "structural_call_candidate" and s["path"] == "caller.cpp" for s in snippets))
            (repo / "caller.cpp").write_text("working tree not evidence")
            fresh = RepositoryContext(repo, base, head, structured=True)
            row = review(diff, NoFindingsControl(), strategy="context", context=fresh, verify_citations=True)
            report = dict(base=base, head=head, limits=dict(max_chars=24000, max_context_chars=6000), **row)
            self.assertTrue(report["structured_context"])
            self.assertTrue(audit_report(repo, report, replay_review=True)["complete_review"])


class ReleaseTests(unittest.TestCase):
    def fixture(self):
        c = dict(id="one", repository="challenge-repo", base="a"*40, head="b"*40,
                 expected=[dict(path="a.py", side="RIGHT", line=1, defect_id="bug")])
        finding = dict(path="a.py", side="RIGHT", line=1, category="correctness", severity="high",
                       message="Incorrect result @user [link](https://example.invalid)", evidence="Incorrect return")
        row = dict(id="one", base=c["base"], head=c["head"], complete=True,
                   findings=[finding], coverage=[dict(path="a.py", status="reviewed")], elapsed_seconds=1)
        report = dict(mode="live-model", model="fixture", usage=dict(requests=1),
                      manifest_sha256=fingerprint([c]), cases=[row])
        judgments = dict(report_sha256=fingerprint(report),
                         judgments=[dict(case_id="one", finding_index=0, status="known", defect_id="bug",
                                         rationale="Fixture")])
        dev = [dict(id="dev", repository="dev-repo", base="c"*40, head="d"*40, expected=[])]
        return [c], report, judgments, [dev]

    def gate(self, *, mutate=None, independent=True):
        m, r, j, d = self.fixture()
        if mutate:
            mutate(m, r, j, d)
            j["report_sha256"] = fingerprint(r)
        return assess(m, r, j, d, min_cases=1, min_repositories=1, min_known=1, independent=independent)

    def test_quality_gate_pass_and_blockers(self):
        self.assertTrue(self.gate()["passed"])
        self.assertIn("independent_adjudication_attestation_required", self.gate(independent=False)["blockers"])
        self.assertIn("live_model_required", self.gate(mutate=lambda m,r,j,d:r.update(mode="no-findings-control"))["blockers"])
        self.assertIn("development_overlap", self.gate(mutate=lambda m,r,j,d:d[0][0].update(repository=m[0]["repository"]))["blockers"])
        self.assertIn("recall_below_target", self.gate(mutate=lambda m,r,j,d:j["judgments"][0].update(status="false_positive",defect_id=None))["blockers"])

    def test_gate_rejects_forged_adjudication(self):
        m,r,j,d=self.fixture()
        j["report_sha256"]="forged"
        with self.assertRaises(ValueError):
            assess(m,r,j,d,independent=True)

    def test_markdown_and_policy(self):
        _, report, _, _ = self.fixture()
        row = report["cases"][0]
        output, result = markdown(row, "high")
        self.assertTrue(result["policy_blocked"])
        self.assertNotIn("@user", output)
        self.assertIn("\\[link\\]", output)
        self.assertIn("Coverage complete", output)
        row["complete"] = False
        self.assertFalse(markdown(row, "critical")[1]["complete"])
