import json
import unittest
from unittest.mock import Mock
from reviewer.diff import Change, changed_lines
from reviewer.baseline import review
from reviewer.privacy import sensitive_diff

class SideAndPrivacyTests(unittest.TestCase):
    def test_hunk_sides(self):
        self.assertEqual(changed_lines("@@ -2,3 +2,2 @@\n same\n-old\n-gone\n+new\n"), ({3}, {3,4}))

    def test_deletion_only(self):
        change = Change("a.py", "@@ -1 +0,0 @@\n-old\n", frozenset(), True, deleted_lines=frozenset({1}))
        model = Mock()
        finding = dict(path="a.py", line=1, side="LEFT", category="correctness", severity="high", message="missing behavior", evidence="removed")
        model.complete.return_value = json.dumps([finding])
        self.assertEqual(review([change], model)["findings"], [finding])
        finding["side"] = "RIGHT"
        model.complete.return_value = json.dumps([finding])
        self.assertFalse(review([change], model)["complete"])

    def test_sensitive_paths(self):
        for path in (".env", "config/.env.local", "cert.pem", "id_ed25519"):
            self.assertTrue(sensitive_diff(path, "+sample"))
        self.assertFalse(sensitive_diff("src/a.py", "+x = 2"))

    def test_sensitive_never_sent(self):
        model = Mock()
        change = Change("config.py", '+password = "example-not-real"', frozenset({1}), True)
        report = review([change], model)
        model.complete.assert_not_called()
        self.assertFalse(report["complete"])
        self.assertEqual(report["coverage"][0]["status"], "skipped_sensitive")
