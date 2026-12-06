import json
import unittest
from reviewer.diff import Change, added_lines
from reviewer.baseline import review
from reviewer.metrics import score

class Fake:
    def __init__(self, output): self.output = output
    def complete(self, prompt): return self.output

class Tests(unittest.TestCase):
    def test_hunks(self):
        self.assertEqual(added_lines("@@ -1,2 +1,3 @@\n a\n-b\n+c\n+d\n@@ -9 +10 @@\n-x\n+y"), {2, 3, 10})

    def test_valid(self):
        change = Change("a.py", "+bad", frozenset({2}), True)
        item = dict(path="a.py", line=2, category="correctness", severity="high", message="Bug", evidence="bad")
        report = review([change], Fake(json.dumps([item])))
        self.assertTrue(report["complete"])
        self.assertEqual(report["findings"], [dict(item, side="RIGHT")])

    def test_invalid_location(self):
        change = Change("a.py", "+bad", frozenset({2}), True)
        item = dict(path="a.py", line=3, category="correctness", severity="high", message="Bug", evidence="bad")
        report = review([change], Fake(json.dumps([item])))
        self.assertFalse(report["complete"])
        self.assertEqual(report["findings"], [])

    def test_budget(self):
        report = review([Change("a.py", "large", frozenset({1}), True)], Fake("[]"), 1)
        self.assertEqual(report["coverage"][0]["status"], "skipped_budget")

    def test_invalid_json(self):
        self.assertFalse(review([Change("a.py", "+x", frozenset({1}), True)], Fake("bad"))["complete"])

    def test_metrics(self):
        self.assertEqual(score({("a", 1)}, {("a", 1), ("a", 2)})["precision"], .5)
        self.assertIsNone(score(set(), set())["recall"])
