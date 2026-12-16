"""Verify only evidence supplied to the current review request."""
import hashlib
import io
import json
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import Mock, patch

from reviewer import cli, evaluate
from reviewer.baseline import review
from reviewer.diff import Change, changed_lines, iter_changed_lines
from reviewer.identity import fingerprint


def change(patch_text):
    right, left = changed_lines(patch_text)
    return Change("a.py", patch_text, right, True, deleted_lines=left)


def finding(**overrides):
    return dict(dict(path="a.py", line=5, side="RIGHT", category="correctness", severity="medium",
                     message="check the price", evidence="fixture", quote="    return new"), **overrides)


def snippet(**overrides):
    return dict(dict(path="test_a.py", symbol="test_price", side="LEFT", role="test",
                     blob="a" * 40, start=20, end=21, code="def test_price():\n    assert price() == 2"),
                **overrides)


def support(**overrides):
    return dict(dict(snippet=1, line=21, quote="    assert price() == 2"), **overrides)


class CitationTests(unittest.TestCase):
    def setUp(self):
        self.change = change("--- a/a.py\n+++ b/a.py\n@@ -4,2 +4,2 @@ def price():\n def price():\n"
                             "-    return old\n+    return new\n")
        self.model = Mock()

    def check(self, items, snippets=None, **options):
        self.model.complete.return_value = json.dumps(items)
        if snippets is not None:
            ctx = Mock(include_tests=False, include_callers=False)
            ctx.retrieve.return_value = snippets, []
            options.update(strategy="context", context=ctx)
        return review([self.change], self.model, verify_citations=True, **options)

    def test_default_contract_is_unchanged(self):
        plain = finding()
        del plain["quote"], plain["side"]
        self.model.complete.return_value = json.dumps([plain])
        result = review([self.change], self.model)
        self.assertEqual(result["findings"], [dict(plain, side="RIGHT")])
        self.assertNotIn("quote", self.model.complete.call_args.args[0])
        self.assertFalse(result["verify_citations"])
        self.assertFalse(self.check([plain])["complete"])

    def test_both_sides_match_and_quotes_are_omitted(self):
        result = self.check([finding(), finding(side="LEFT", quote="    return old"), finding()])
        self.assertTrue(result["complete"])
        self.assertTrue(result["verify_citations"])
        self.assertEqual(result["coverage"][0]["citation_errors"], [])
        self.assertEqual([f["side"] for f in result["findings"]], ["RIGHT", "LEFT"])
        self.assertNotIn("return new", json.dumps(result))
        self.assertNotIn("return old", json.dumps(result))
        citations = result["findings"][0]["citations"]
        self.assertEqual(citations["patch_sha256"], fingerprint(self.change.patch))
        self.assertEqual(citations["line_sha256"], hashlib.sha256(b"    return new").hexdigest())

    def test_hunk_markers_and_unicode_crlf(self):
        self.change = change("--- a/a.py\n+++ b/a.py\n@@ -5 +5 @@\n---old\r\n+++π\r\n"
                             "@@ -9,0 +10 @@\n+end\n\\ No newline at end of file\n")
        self.assertEqual(list(iter_changed_lines(self.change.patch)),
                         [("LEFT", 5, "--old"), ("RIGHT", 5, "++π"), ("RIGHT", 10, "end")])
        self.assertTrue(self.check([finding(quote="++π"), finding(line=10, quote="end")])["complete"])

    def test_nonblank_exact_line_only(self):
        for quote in ("    return old", "return new", "    return new ", "+    return new",
                      "    return new\n", "    return", "def price():", True, None, 1, {}, []):
            with self.subTest(quote=quote):
                result = self.check([finding(quote=quote)], validation_attempts=1)
                self.assertEqual(result["coverage"][0]["error"], "CitationError")
                self.assertFalse(result["findings"])
        self.change = change("@@ -4,0 +5 @@\n+   \n")
        self.assertFalse(self.check([finding(quote="   ")])["complete"])

    def test_explicit_side_and_quote_required(self):
        for key in ("side", "quote"):
            item = finding()
            del item[key]
            row = self.check([item], validation_attempts=1)["coverage"][0]
            self.assertEqual(row["citation_errors"], ["missing_side_or_quote"])

    def test_validate_every_item_before_deduplication(self):
        result = self.check([finding(), finding(quote="fabricated")])
        self.assertFalse(result["complete"])
        self.assertFalse(result["findings"])
        self.assertEqual(result["coverage"][0]["citation_errors"], ["anchor_quote_mismatch"] * 2)

    def test_repair_feedback_has_no_rejected_text(self):
        self.model.complete.side_effect = [json.dumps([finding(quote="invented output")]), json.dumps([finding()])]
        result = review([self.change], self.model, verify_citations=True)
        self.assertTrue(result["complete"])
        self.assertEqual(result["coverage"][0]["attempts"], 2)
        self.assertEqual(result["coverage"][0]["citation_errors"], ["anchor_quote_mismatch"])
        prompt = self.model.complete.call_args.args[0]
        self.assertIn("anchor_quote_mismatch", prompt)
        self.assertNotIn("invented output", prompt + json.dumps(result))

    def test_duplicate_json_fields_rejected_even_if_last_is_correct(self):
        self.model.complete.return_value = json.dumps([finding()]).replace('"quote":', '"quote":"wrong","quote":')
        result = review([self.change], self.model, verify_citations=True, validation_attempts=1)
        self.assertEqual(result["coverage"][0]["citation_errors"], ["duplicate_field"])

    def test_anchor_cannot_be_replaced_by_context_or_unchanged_line(self):
        for item in [finding(path="test_a.py", line=21, side="LEFT", quote=support()["quote"]),
                     finding(line=4, quote="def price():"), finding(quote=support()["quote"])]:
            self.assertFalse(self.check([item], [snippet()])["complete"])

    def test_context_metadata_comes_from_supplied_snippet(self):
        result = self.check([finding(support=[support()])], [snippet()])
        self.assertTrue(result["complete"])
        item = result["findings"][0]["citations"]["support"][0]
        self.assertEqual((item["side"], item["line"], item["role"]), ("LEFT", 21, "test"))
        self.assertEqual(item["blob"], "a" * 40)
        self.assertEqual(item["path"], "test_a.py")
        self.assertEqual(item["line_sha256"], hashlib.sha256(support()["quote"].encode()).hexdigest())
        self.assertNotIn(support()["quote"], json.dumps(result))

    def test_bad_snippet_coordinates_and_overrides(self):
        for item in [support(snippet=0), support(snippet=2), support(snippet=True), support(line=1),
                     support(line=20), support(line=22), support(line=21.0), support(line=False),
                     support(blob="a" * 40), support(quote="    assert price() == 1"), None, {}]:
            with self.subTest(item=item):
                result = self.check([finding(support=[item])], [snippet()], validation_attempts=1)
                row = result["coverage"][0]["chunks"][0]
                self.assertEqual(row["error"], "CitationError")
                self.assertFalse(result["complete"])

    def test_support_requires_visible_context_and_is_bounded(self):
        self.assertFalse(self.check([finding(support=[support()])])["complete"])
        snippets = [snippet(path=f"test_{i}.py") for i in range(4)]
        items = [support(snippet=i+1) for i in range(4)]
        self.assertTrue(self.check([finding(support=items[:3])], snippets)["complete"])
        for invalid in (items, {}, None, "x"):
            self.assertFalse(self.check([finding(support=invalid)], snippets)["complete"])

    def test_overlapping_snippets_cannot_double_count_a_line(self):
        items = [finding(support=[support(), support(snippet=2)])]
        result = self.check(items, [snippet(), snippet(role="caller")])
        detail = result["coverage"][0]["chunks"][0]
        self.assertEqual(detail["citation_errors"], ["duplicate_support"] * 2)
        self.assertTrue(self.check(items, [snippet(), snippet(side="RIGHT")])["complete"])

    def test_mismatched_chunk_fails_independently(self):
        self.change = change("@@ -0,0 +5 @@\n+    return new\n@@ -9,0 +10 @@\n+    return later\n")
        self.model.complete.side_effect = [json.dumps([finding(quote="    return later")]),
                                           json.dumps([finding(line=10, quote="    return later")])]
        result = review([self.change], self.model, 39, strategy="chunked", validation_attempts=1,
                        verify_citations=True)
        chunks = result["coverage"][0]["chunks"]
        self.assertEqual([c["error"] for c in chunks], ["CitationError", None])
        self.assertEqual([f["line"] for f in result["findings"]], [10])
        self.assertEqual(result["findings"][0]["citations"]["patch_sha256"], chunks[1]["patch_sha256"])

    def test_empty_answer_remains_valid(self):
        self.assertTrue(self.check([])["complete"])

    def test_preflight_does_not_accept_verification_flag(self):
        argv = ["evaluate", "manifest", "--repositories", ".", "--preflight", "--verify-citations"]
        with patch.object(sys, "argv", argv), redirect_stderr(io.StringIO()) as err:
            with self.assertRaises(SystemExit):
                evaluate.main()
            self.assertIn("requires review responses", err.getvalue())

    def test_verify_option_reaches_cli_and_evaluator(self):
        quote = [finding()]
        self.model.complete.return_value = json.dumps(quote)
        self.model.stats.return_value = {}
        argv = ["ai-review", "BASE", "HEAD", "--endpoint", "http://localhost:1234",
                "--model", "fixture", "--allow-send-code", "--verify-citations"]
        with patch.object(sys, "argv", argv), patch.object(cli, "revision", side_effect=["base", "head"]), \
                patch.object(cli, "changes", return_value=[self.change]), \
                patch.object(cli, "HTTPModel", return_value=self.model), redirect_stdout(io.StringIO()) as output:
            self.assertEqual(cli.main(), 0)
        report = json.loads(output.getvalue())
        self.assertTrue(report["verify_citations"])
        self.assertIn("citations", report["findings"][0])
        case = dict(id="fixture", base="base", head="head", expected=[])
        prepared = [(case, set(), [self.change])]
        with patch.object(evaluate, "prepare", return_value=prepared):
            run = evaluate.evaluate([case], None, self.model, verify_citations=True)
        self.assertTrue(run["verify_citations"])
        self.assertEqual(run["cases"][0]["findings"], report["findings"])

    def test_previous_chunk_support_is_unavailable(self):
        self.change = change("@@ -0,0 +5 @@\n+    return new\n@@ -9,0 +10 @@\n+    return later\n")
        ctx = Mock(include_tests=False, include_callers=False)
        ctx.retrieve.side_effect = [([snippet()], []), ([snippet(code="other\n    assert price() == 3")], [])]
        self.model.complete.side_effect = [json.dumps([finding(support=[support()])]),
                                           json.dumps([finding(line=10, quote="    return later", support=[support()])])]
        result = review([self.change], self.model, 39, strategy="context", context=ctx,
                        validation_attempts=1, verify_citations=True)
        self.assertFalse(result["complete"])
        self.assertEqual(result["coverage"][0]["chunks"][1]["citation_errors"], ["support_quote_mismatch"])
        self.assertEqual([f["line"] for f in result["findings"]], [5])
