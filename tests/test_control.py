import unittest
from reviewer.evaluate import NoFindingsControl
from reviewer.baseline import review
from reviewer.diff import Change
from reviewer.metrics import score

class ControlTests(unittest.TestCase):
    def test_no_findings_control(self):
        control = NoFindingsControl()
        result = review([Change("a.py", "+x", frozenset({1}), True)], control)
        self.assertEqual(result["findings"], [])
        self.assertTrue(result["complete"])
        self.assertEqual(control.calls, 1)
        metrics = score({("a.py", "RIGHT", 1)}, set())
        self.assertEqual(metrics["fn"], 1)
        self.assertEqual(metrics["recall"], 0)
        self.assertIsNone(metrics["precision"])

    def test_skipped_not_called(self):
        control = NoFindingsControl()
        result = review([Change(".env", "+x", frozenset({1}), True)], control)
        self.assertFalse(result["complete"])
        self.assertEqual(control.calls, 0)
