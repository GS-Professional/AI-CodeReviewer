"""End-to-end pinned source exploration, multilingual context and PR workflow."""
import copy
import json
import subprocess
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch
import unittest
from pathlib import Path

from reviewer.audit import audit_report
from reviewer.context import RepositoryContext
from reviewer.diff import changes, iter_changed_lines, revision
from reviewer.evaluate import evaluate, NoFindingsControl
from reviewer.explore import execute
from reviewer.github import GitHub, prepare, publish
from reviewer.panel import run_panel
from reviewer.model import HTTPModel
from reviewer.pr import review_pr
from reviewer.repository import RepositoryReader, eligible


class ToolModel:
    def __init__(self, *, invalid=False, forged=False, endless=False):
        self.invalid, self.forged, self.endless = invalid, forged, endless
        self.prompts = []

    def complete(self, prompt):
        data = json.loads(prompt.rsplit("\n", 1)[-1])
        self.prompts.append(data)
        if "candidates" not in data:
            side, line, quote = next(t for t in iter_changed_lines(data["diff"]) if t[0] == "RIGHT")
            return json.dumps([dict(path=data["path"], side=side, line=line, quote=quote,
                                    category="correctness", severity="medium", message="Unit mismatch",
                                    evidence="Caller contract")])
        history = data["tool_results"]
        if not history or self.endless:
            if self.invalid:
                return json.dumps({"request": {"op": "shell", "command": "ignored"}})
            return json.dumps({"request": dict(op="read_lines", side="RIGHT", path="client.js", start=1, end=3)})
        result = history[0]["result"]["snippets"][0]
        quote = "forged" if self.forged else result["code"].split("\n")[1]
        return json.dumps([dict(id=g["id"], status="supported", rationale="Caller contract confirms",
                                duplicate_of=None, evidence=[dict(step=1, snippet=1, line=2, quote=quote)])
                           for g in data["candidates"]])


class API:
    def __init__(self, base, head, patch):
        self.snapshot = dict(number=5, state="open", draft=False, changed_files=1,
                             base=dict(sha=base, repo=dict(full_name="owner/repo")), head=dict(sha=head))
        self.patch = patch
        self.posts = []

    def pr(self):
        return copy.deepcopy(self.snapshot)

    def files(self):
        return [dict(filename="units.js", status="modified", patch=self.patch)]

    def reviews(self):
        return self.posts

    def publish(self, payload):
        self.posts.append(copy.deepcopy(payload))
        return {"id": 7, **payload}


class ExplorationTests(unittest.TestCase):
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
        (self.repo / "units.js").write_text("exports.millis = seconds => seconds * 1000;\n")
        (self.repo / "client.js").write_text("const {millis} = require('./units.js');\nexports.delay = millis(2);\n")
        (self.repo / ".env").write_text("private_setting=fixture\n")
        (self.repo / "secret.js").write_text('const password = "fixture-secret-value";\n')
        (self.repo / "link.js").symlink_to("client.js")
        git("add", ".")
        git("commit", "-m", "base")
        self.base = revision(self.repo, "HEAD")
        (self.repo / "units.js").write_text("exports.millis = seconds => seconds * 100;\n")
        git("add", ".")
        git("commit", "-m", "head")
        self.head = revision(self.repo, "HEAD")
        self.diff = changes(self.repo, self.base, self.head)
        self.api = API(self.base, self.head, self.diff[0].patch)

    def panel(self, model=None, **options):
        return run_panel(self.repo, self.base, self.head, model or ToolModel(),
                         roles=("correctness",), strategy="context", lexical_context=True,
                         explore_rounds=options.pop("rounds", 2), **options)

    def test_reader_pinned_and_allowlisted(self):
        reader = RepositoryReader(self.repo, self.base, self.head)
        (self.repo / "client.js").write_text("uncommitted\n")
        got = reader.execute(dict(op="read_lines", side="RIGHT", path="client.js", start=1, end=2))
        self.assertIn("millis(2)", got["snippets"][0]["code"])
        self.assertNotIn("uncommitted", got["snippets"][0]["code"])
        for path in (".env", "secret.js", "link.js", "../client.js", "/client.js", "missing.js"):
            with self.subTest(path=path):
                result = execute(reader, dict(op="read_lines", side="RIGHT", path=path, start=1, end=2))
                self.assertFalse(result["ok"])
        self.assertFalse(eligible("foo/../client.js"))
        self.assertFalse(eligible("vendor/a.js"))
        with self.assertRaises(ValueError):
            execute(reader, dict(op="read_lines", side="RIGHT", path="client.js", start=True, end=2))
        self.assertFalse(execute(reader, dict(op="read_lines", side="RIGHT", path="client.js", start=1, end=61))["ok"])

    def test_search_and_list(self):
        reader = RepositoryReader(self.repo, self.base, self.head)
        names = reader.execute(dict(op="list_files", side="RIGHT", query=".js"))["paths"]
        self.assertIn("client.js", names)
        self.assertNotIn("link.js", names)
        matches = reader.execute(dict(op="search_symbol", side="RIGHT", symbol="millis", near="units.js"))
        self.assertIn("client.js", [s["path"] for s in matches["snippets"]])
        self.assertNotIn("secret.js", [s["path"] for s in matches["snippets"]])
        self.assertFalse(execute(reader, dict(op="search_symbol", side="RIGHT", symbol=".*", near=""))["ok"])

    def test_lexical_context_and_legacy_default(self):
        c = RepositoryContext(self.repo, self.base, self.head, lexical=True)
        snippets, notes = c.retrieve(self.diff[0])
        self.assertIn("lexical_heuristic", notes)
        self.assertTrue(any(s["path"] == "client.js" and s["role"] == "lexical_reference" for s in snippets))
        self.assertTrue(any(s["role"] == "lexical_window" for s in snippets))
        old = RepositoryContext(self.repo, self.base, self.head)
        self.assertEqual(old.retrieve(self.diff[0]), ([], ["unsupported_language"]))

    def test_agentic_read_citations_and_replay(self):
        model = ToolModel()
        report = self.panel(model)
        self.assertTrue(report["complete"])
        self.assertEqual(len(report["findings"]), 1)
        self.assertEqual(report["logical_calls"], 3)
        trace = report["exploration"][0]
        self.assertEqual(len(trace["steps"]), 1)
        self.assertEqual(len(trace["citations"][trace["ids"][0]]), 1)
        self.assertNotIn("exports.delay", json.dumps(trace))
        audited = audit_report(self.repo, report, replay_review=True, require_chunk_replay=True)
        self.assertEqual(audited["replayed_exploration_calls"], 1)
        self.assertEqual(audited["checked_exploration_citations"], 1)
        for field in ("response_sha256", "request"):
            tampered = copy.deepcopy(report)
            step = tampered["exploration"][0]["steps"][0]
            if field == "request":
                step[field]["start"] = 2
            else:
                step[field] = "forged"
            with self.assertRaises(ValueError):
                audit_report(self.repo, tampered, replay_review=True)
        tampered = copy.deepcopy(report)
        item = next(iter(tampered["exploration"][0]["citations"].values()))[0]
        item["line_sha256"] = "forged"
        with self.assertRaises(ValueError):
            audit_report(self.repo, tampered)

    def test_invalid_action_bad_citation_and_budget_fail_closed(self):
        for model, options in [(ToolModel(invalid=True), {}), (ToolModel(forged=True), {}),
                               (ToolModel(endless=True), {"rounds": 1}), (ToolModel(), {"max_requests": 2})]:
            with self.subTest(options=options):
                report = self.panel(model, **options)
                self.assertFalse(report["complete"])
                self.assertEqual(report["findings"], [])
                audit_report(self.repo, report, replay_review=True)

    def test_pr_workflow_and_repeat_content(self):
        report = review_pr(self.repo, self.api, "Owner/Repo", 5, ToolModel(),
                           roles=("correctness",), lexical_context=True, explore_rounds=2)
        self.assertEqual(report["pull_request"]["repository"], "owner/repo")
        plan = prepare(self.repo, report, self.api, "owner/repo", 5)
        self.assertEqual(self.api.posts, [])
        publish(self.api, plan, plan["plan_sha256"])
        again = copy.deepcopy(report)
        again["elapsed_seconds"] += 1
        new_plan = prepare(self.repo, again, self.api, "owner/repo", 5)
        self.assertNotEqual(plan["report_sha256"], new_plan["report_sha256"])
        self.assertEqual(plan["review_key"], new_plan["review_key"])
        with self.assertRaisesRegex(ValueError, "already published"):
            publish(self.api, new_plan, new_plan["plan_sha256"])

    def test_pr_snapshot_and_file_count_fail_closed(self):
        report = review_pr(self.repo, self.api, "owner/repo", 5, ToolModel(),
                           roles=("correctness",), lexical_context=True, explore_rounds=2)
        self.api.snapshot["changed_files"] = 2
        with self.assertRaisesRegex(ValueError, "incomplete"):
            prepare(self.repo, report, self.api, "owner/repo", 5)
        self.api.snapshot["changed_files"] = 1
        report["pull_request"]["number"] += 1
        with self.assertRaisesRegex(ValueError, "different PR"):
            prepare(self.repo, report, self.api, "owner/repo", 5)

    def test_draft_read_only_and_tokenless_write_blocked(self):
        self.api.snapshot["draft"] = True
        report = review_pr(self.repo, self.api, "owner/repo", 5, ToolModel(),
                           roles=("correctness",), lexical_context=True, explore_rounds=2)
        self.assertTrue(report["complete"])
        with self.assertRaisesRegex(ValueError, "non-draft"):
            prepare(self.repo, report, self.api, "owner/repo", 5)
        self.assertEqual(self.api.posts, [])
        anonymous = GitHub("owner/repo", 5, None)
        self.assertNotIn("Authorization", anonymous.headers)
        with self.assertRaisesRegex(ValueError, "GITHUB_TOKEN"):
            anonymous.publish({"event": "COMMENT"})

    def test_pr_moves_during_review(self):
        api = self.api
        model = ToolModel()
        original = model.complete

        def moved(prompt):
            result = original(prompt)
            api.snapshot["head"]["sha"] = "a" * 40
            return result

        model.complete = moved
        with self.assertRaisesRegex(ValueError, "changed during review"):
            review_pr(self.repo, api, "owner/repo", 5, model, roles=("correctness",),
                      lexical_context=True, explore_rounds=2)

    def test_evaluation_control_lexical_flags(self):
        cases = [dict(id="one", repository="repo", base=self.base, head=self.head,
                      expected=[dict(path="units.js", side="RIGHT", line=1)])]
        result = evaluate(cases, self.root, NoFindingsControl(), strategy="context",
                          lexical_context=True, panel=True, verify_citations=True, explore_rounds=2)
        self.assertEqual(result["complete_cases"], 1)
        self.assertEqual(result["micro"]["fn"], 1)
        audit_report(self.repo, result["cases"][0], replay_review=True)

    def test_loopback_model_tool_round_trip(self):
        fixture = ToolModel()

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                content = fixture.complete(body["messages"][-1]["content"])
                raw = json.dumps(dict(choices=[dict(message=dict(content=content), finish_reason="stop")],
                                      usage=dict(prompt_tokens=1, completion_tokens=1))).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with patch.dict("os.environ", {"NO_PROXY": "127.0.0.1", "REVIEW_API_KEY": ""}):
                model = HTTPModel(f"http://127.0.0.1:{server.server_port}/v1/chat/completions", "fixture")
                report = self.panel(model)
            self.assertTrue(report["complete"])
            self.assertEqual(report["usage"]["requests"], 3)
            self.assertEqual(report["usage"]["prompt_tokens"], 3)
            self.assertEqual(audit_report(self.repo, report, replay_review=True)["checked_exploration_citations"], 1)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(2)

    def test_blob_budget_and_privacy_block(self):
        reader = RepositoryReader(self.repo, self.base, self.head, blocked={"client.js"})
        self.assertFalse(execute(reader, dict(op="read_lines", side="LEFT", path="client.js", start=1, end=1))["ok"])
        self.assertFalse(execute(reader, dict(op="read_lines", side="RIGHT", path="client.js", start=1, end=1))["ok"])
        with patch("reviewer.repository.MAX_BLOBS", 1):
            reader = RepositoryReader(self.repo, self.base, self.head)
            self.assertTrue(execute(reader, dict(op="read_lines", side="LEFT", path="units.js", start=1, end=1))["ok"])
            denied = execute(reader, dict(op="read_lines", side="RIGHT", path="units.js", start=1, end=1))
            self.assertEqual(denied["error"], "blob_budget")
