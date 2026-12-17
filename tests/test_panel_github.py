import copy
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from reviewer.audit import audit_report
from reviewer.diff import changes, iter_changed_lines, revision
from reviewer.evaluate import evaluate, NoFindingsControl
from reviewer.compare import compare
from reviewer.feedback import summarize, template
from reviewer.github import prepare, publish
from reviewer.panel import run_panel, _verdicts


class FixtureModel:
    def __init__(self, *, distinct=False, fail=False, reject=False):
        self.prompts = []
        self.distinct, self.fail, self.reject = distinct, fail, reject

    def stats(self):
        return {"requests": len(self.prompts)}

    def complete(self, prompt):
        self.prompts.append(prompt)
        data = json.loads(prompt.rsplit("\n", 1)[-1])
        if "candidates" in data:
            if self.fail:
                return "not JSON"
            rows = []
            for index, c in enumerate(data["candidates"]):
                status = "rejected" if self.reject else "duplicate" if index else "supported"
                rows.append(dict(id=c["id"], status=status, rationale="fixture verdict",
                                 duplicate_of=data["candidates"][0]["id"] if status == "duplicate" else None))
            return json.dumps(rows)
        side, line, quote = next(t for t in iter_changed_lines(data["diff"]) if t[0] == "RIGHT")
        message = "Wrong result @user [link](https://example.invalid)"
        if self.distinct and "Investigate changed interfaces" in prompt:
            message += " alternate wording"
        return json.dumps([dict(path=data["path"], side=side, line=line, quote=quote, category="correctness",
                                severity="medium", message=message, evidence="Incorrect calculation")])


class FakeGitHub:
    def __init__(self, base, head, patch):
        self.data = dict(number=1, state="open", draft=False,
                         base=dict(sha=base, repo=dict(full_name="owner/repo")), head=dict(sha=head))
        self.patch = patch
        self.posts = []

    def pr(self):
        return copy.deepcopy(self.data)

    def files(self):
        return [dict(filename="a.py", status="modified", patch=self.patch)]

    def reviews(self):
        return self.posts

    def publish(self, payload):
        self.posts.append(copy.deepcopy(payload))
        return {"id": 123, **payload}


class PanelGitHubTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()

        def git(*args):
            subprocess.run(["git", "-C", str(self.repo), *args], check=True,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        git("init")
        git("config", "user.name", "Fixture")
        git("config", "user.email", "fixture@example.invalid")
        (self.repo / "a.py").write_text("def cost(n):\n    return n + 1\n")
        (self.repo / "test_a.py").write_text("from a import cost\ndef test_cost():\n    assert cost(1) == 2\n")
        git("add", ".")
        git("commit", "-m", "base")
        self.base = revision(self.repo, "HEAD")
        (self.repo / "a.py").write_text("def cost(n):\n    return n - 1\n")
        git("add", ".")
        git("commit", "-m", "head")
        self.head = revision(self.repo, "HEAD")
        self.api = FakeGitHub(self.base, self.head, changes(self.repo, self.base, self.head)[0].patch)

    def panel(self, model=None, **kwargs):
        return run_panel(self.repo, self.base, self.head, model or FixtureModel(),
                         roles=("correctness", "contracts"), **kwargs)

    def test_real_context_passes_replay_and_group(self):
        model = FixtureModel()
        report = self.panel(model, include_tests=True, include_callers=True, syntax_aware=True)
        self.assertTrue(report["complete"])
        self.assertEqual(len(report["findings"]), 1)
        self.assertEqual(len(report["groups"][0]["occurrences"]), 2)
        self.assertEqual(report["logical_calls"], 3)
        self.assertIn("context", json.loads(model.prompts[-1].rsplit("\n", 1)[-1])["source"])
        for p in report["passes"]:
            self.assertEqual(audit_report(self.repo, p["report"], replay_review=True,
                                         require_chunk_replay=True)["checked_anchors"], 1)

    def test_semantic_duplicate_and_rejected_claim(self):
        report = self.panel(FixtureModel(distinct=True), strategy="diff")
        self.assertEqual(len(report["groups"]), 2)
        self.assertEqual({g["verdict"]["status"] for g in report["groups"]}, {"supported", "duplicate"})
        self.assertEqual(len(report["findings"]), 1)
        report = self.panel(FixtureModel(reject=True), strategy="diff")
        self.assertTrue(report["complete"])
        self.assertEqual(report["findings"], [])

    def test_failure_and_budget_fail_closed(self):
        for model, options in [(FixtureModel(fail=True), {}), (FixtureModel(), {"max_requests": 2}),
                               (FixtureModel(), {"max_investigations": 0}), (FixtureModel(), {"max_requests": 1})]:
            with self.subTest(options=options):
                result = self.panel(model, strategy="diff", **options)
                self.assertFalse(result["complete"])
                self.assertEqual(result["findings"], [])
                self.assertLessEqual(result["logical_calls"], options.get("max_requests", 100))

    def test_verdict_constraint(self):
        invalid = [dict(id="a", status="duplicate", rationale="same", duplicate_of="b"),
                   dict(id="b", status="duplicate", rationale="same", duplicate_of="a")]
        with self.assertRaises(ValueError):
            _verdicts(json.dumps(invalid), {"a", "b"})

    def test_preview_publish_and_duplicate_guard(self):
        report = self.panel(strategy="diff")
        plan = prepare(self.repo, report, self.api, "owner/repo", 1)
        self.assertEqual(self.api.posts, [])
        comment = plan["payload"]["comments"][0]
        self.assertEqual(comment["side"], "RIGHT")
        self.assertNotIn("@user", comment["body"])
        self.assertIn("\\[link\\]", comment["body"])
        with self.assertRaises(ValueError):
            publish(self.api, plan, "wrong")
        self.assertEqual(publish(self.api, plan, plan["plan_sha256"])["id"], 123)
        with self.assertRaisesRegex(ValueError, "already published"):
            publish(self.api, plan, plan["plan_sha256"])

    def test_stale_head_and_tampered_anchor(self):
        report = self.panel(strategy="diff")
        plan = prepare(self.repo, report, self.api, "owner/repo", 1)
        self.api.data["head"]["sha"] = "a" * 40
        with self.assertRaises(ValueError):
            publish(self.api, plan, plan["plan_sha256"])
        self.api.data["head"]["sha"] = self.head
        self.api.patch = self.api.patch.replace("return n - 1", "return n - 2")
        with self.assertRaisesRegex(ValueError, "patch anchor"):
            prepare(self.repo, report, self.api, "owner/repo", 1)
        self.assertEqual(self.api.posts, [])

    def test_tampered_panel_and_incomplete_report_rejected(self):
        # JSON round-trip breaks object aliasing; mutate only top-level group.
        report = json.loads(json.dumps(self.panel(strategy="diff")))
        report["groups"][0]["finding"]["message"] = "forged"
        with self.assertRaisesRegex(ValueError, "provenance"):
            prepare(self.repo, report, self.api, "owner/repo", 1)
        report = self.panel(max_requests=1, strategy="diff")
        with self.assertRaisesRegex(ValueError, "complete"):
            prepare(self.repo, report, self.api, "owner/repo", 1)

    def test_evaluate_panel_and_feedback(self):
        cases = [dict(id="fixture", repository="repo", base=self.base, head=self.head,
                      expected=[dict(path="a.py", side="RIGHT", line=2)])]
        result = evaluate(cases, self.root, FixtureModel(), panel=True, verify_citations=True,
                          strategy="diff", roles=("correctness", "contracts"))
        self.assertEqual(result["micro"]["tp"], 1)
        control = evaluate(cases, self.root, NoFindingsControl(), panel=True, verify_citations=True,
                           strategy="diff")
        self.assertEqual(control["micro"]["fn"], 1)
        compare(cases, {"panel": result, "control": control})
        self.assertEqual(audit_report(self.repo, result["cases"][0], replay_review=True)["checked_anchors"], 2)
        report = result["cases"][0]
        feedback = template(report)
        feedback["judgments"][0].update(status="valid", rationale="Confirmed locally")
        self.assertEqual(summarize(report, feedback)["useful_rate"], 1)
        feedback["judgments"][0]["finding_sha256"] = "forged"
        with self.assertRaises(ValueError):
            summarize(report, feedback)

    def test_single_report_preview(self):
        report = self.panel(strategy="diff")["passes"][0]["report"]
        self.assertEqual(len(prepare(self.repo, report, self.api, "owner/repo", 1)["payload"]["comments"]), 1)
