import json
import random
import unittest
from unittest.mock import Mock, patch

from reviewer.baseline import review
from reviewer.context import RepositoryContext, Source
from reviewer.chunks import ChunkLimit, split_change
from reviewer.diff import Change, changed_lines


def change(patch):
    added, deleted = changed_lines(patch)
    return Change("sample.py", patch, added, True, deleted_lines=deleted)


def finding(line, side="RIGHT"):
    return json.dumps([dict(path="sample.py", line=line, side=side, category="correctness",
                            severity="medium", message="Test", evidence="fixture")])


class ChunkTests(unittest.TestCase):
    def setUp(self):
        self.file = change("diff --git a/sample.py b/sample.py\n"
                           "@@ -1 +1 @@\n-old value\n+new value\n"
                           "@@ -99 +99 @@\n-old value\n+new value\n")

    def assert_partition(self, file, limit):
        chunks = split_change(file, limit)
        for attr in ("added_lines", "deleted_lines"):
            lines = [line for chunk in chunks for line in getattr(chunk, attr)]
            self.assertEqual(sorted(lines), sorted(getattr(file, attr)))
        for chunk in chunks:
            self.assertLessEqual(len(chunk.patch), limit)
            self.assertEqual(changed_lines(chunk.patch), (chunk.added_lines, chunk.deleted_lines))
            self.assertTrue(chunk.added_lines or chunk.deleted_lines)
        return chunks

    def test_hunks_and_default_baseline(self):
        self.assertEqual(len(self.assert_partition(self.file, 42)), 2)
        self.assertEqual(split_change(self.file, 1000), [self.file])
        model = Mock()
        self.assertFalse(review([self.file], model, max_chars=42)["complete"])
        model.complete.assert_not_called()

    def test_ranges_and_no_newline(self):
        for patch in ("@@ -0,0 +1,20 @@\n" + "+abcd\n" * 20,
                      "@@ -1,20 +0,0 @@\n" + "-abcd\n" * 20):
            chunks = self.assert_partition(change(patch), 40)
            self.assertGreater(len(chunks), 1)
            self.assertTrue(all("0,0" in c.patch.split("\n")[0] for c in chunks))
        marker = "\\ No newline at end of file\n"
        patch = "@@ -5 +5 @@\n-old\u2028value\n" + marker + "+new\n" + marker
        chunks = self.assert_partition(change(patch), 60)
        self.assertEqual(len(chunks), 2)
        self.assertTrue(all(c.patch.endswith(marker) for c in chunks))

    def test_generated_mixed_hunks(self):
        rng = random.Random(203)
        for _ in range(100):
            lines = [rng.choice(["-x\n", "+y\n", " both\n"]) for _ in range(60)]
            old, new = 60 - lines.count("+y\n"), 60 - lines.count("-x\n")
            patch = f"@@ -200,{old} +303,{new} @@ class Item:\n" + "".join(lines)
            self.assert_partition(change(patch), rng.randint(32, 120))

    def test_prefer_definitions_then_statements_on_both_sides(self):
        for side, prefix, header, field in [
            ("RIGHT", "+", "@@ -0,0 +1,12 @@", "added_lines"),
            ("LEFT", "-", "@@ -1,12 +0,0 @@", "deleted_lines"),
        ]:
            file = change(header + "\n" + (prefix + "abcde\n") * 12)
            hints = {side: {4: 2, 6: 1, 9: 1}}
            units = split_change(file, 61, boundaries=hints)
            self.assertEqual([sorted(getattr(c, field)) for c in units],
                             [[1, 2, 3], [4, 5, 6, 7, 8], [9, 10, 11, 12]])
            self.assertTrue(all(len(c.patch) <= 61 for c in units))

    def test_boundary_overhead_falls_back_when_chunk_cap_reached(self):
        file = change("@@ -0,0 +1,12 @@\n" + "+abcde\n" * 12)
        index, model = Mock(), Mock()
        index.boundaries.return_value = {"RIGHT": {4: 2, 6: 1, 9: 1}}, []
        model.complete.return_value = "[]"
        with patch("reviewer.chunks.MAX_CHUNKS", 2):
            report = review([file], model, 61, strategy="chunked", context=index, syntax_aware=True)
        self.assertTrue(report["complete"])
        self.assertEqual(report["coverage"][0]["syntax_notes"], ["line_fallback"])
        self.assertEqual(model.complete.call_count, 2)
        index.retrieve.assert_not_called()

    def test_fragmentation_guard_keeps_ordinary_plan(self):
        file = change("@@ -0,0 +1,12 @@\n" + "+abcde\n" * 12)
        index = RepositoryContext(None, "base", "head")
        source = Source([], [("outer", 1, 6), ("outer.inner", 4, 6)], [], {}, [9])
        model = Mock()
        model.complete.return_value = "[]"
        with patch.object(index, "_source", return_value=source):
            report = review([file], model, 61, strategy="chunked", context=index, syntax_aware=True)
        self.assertEqual(report["coverage"][0]["syntax_notes"], ["definition_fallback"])
        self.assertEqual(model.complete.call_count, 2)

    def test_whole_hunks_need_no_ast(self):
        index, model = Mock(), Mock()
        model.complete.return_value = "[]"
        report = review([self.file], model, 42, strategy="chunked", context=index, syntax_aware=True)
        self.assertTrue(report["complete"])
        index.prime.assert_not_called()
        index.boundaries.assert_not_called()

    def test_mixed_ast_splits_preserve_exact_anchor_partition(self):
        rng = random.Random(901)
        for _ in range(100):
            lines = [rng.choice(["-x\n", "+é\n", " both\n"]) for _ in range(45)]
            old, new = 45 - lines.count("+é\n"), 45 - lines.count("-x\n")
            file = change(f"@@ -7,{old} +18,{new} @@\n" + "".join(lines))
            hints = {side: {i: rng.randrange(3) for i in range(70)} for side in ("LEFT", "RIGHT")}
            limit = rng.randint(34, 95)
            units = split_change(file, limit, boundaries=hints)
            self.assertTrue(all(len(c.patch) <= limit for c in units))
            for field in ("added_lines", "deleted_lines"):
                self.assertEqual(sorted(getattr(file, field)),
                                 sorted(i for unit in units for i in getattr(unit, field)))

    def test_reject_cross_chunk_anchor_and_preserve_valid_chunk(self):
        model = Mock()
        model.complete.side_effect = [finding(99), finding(99), finding(99, "LEFT")]
        result = review([self.file], model, 42, strategy="chunked")
        self.assertFalse(result["complete"])
        self.assertEqual(result["coverage"][0]["attempts"], 3)
        self.assertEqual([c["error"] for c in result["coverage"][0]["chunks"]], ["ValueError", None])
        self.assertEqual(result["findings"], json.loads(finding(99, "LEFT")))

    def test_explicit_limits_before_sending_any_chunk(self):
        for patch in ("@@ -0,0 +1,2 @@\n+abc\n+" + "x" * 100,
                      "@@ -0,0 +1,200 @@\n" + "+abcdefghi\n" * 200):
            with self.assertRaises(ChunkLimit):
                split_change(change(patch), 32)
            model = Mock()
            result = review([change(patch)], model, 32, strategy="chunked")
            self.assertEqual(result["coverage"][0]["status"], "skipped_budget")
            model.complete.assert_not_called()

    def test_sensitive_patch_blocks_every_chunk(self):
        model = Mock()
        file = change(self.file.patch + '@@ -1000,0 +1001 @@\n+password="fake-example"\n')
        result = review([file], model, 42, strategy="chunked")
        self.assertEqual(result["coverage"][0]["status"], "skipped_sensitive")
        model.complete.assert_not_called()

    def test_deeply_nested_invalid_response_is_retried(self):
        model = Mock()
        model.complete.side_effect = ["[" * 5000 + "]" * 5000, "[]"]
        self.assertTrue(review([self.file], model)["complete"])
        self.assertEqual(model.complete.call_count, 2)
