import copy
import unittest

from reviewer.compare import compare
from reviewer.identity import fingerprint


class CompareTests(unittest.TestCase):
    def setUp(self):
        self.anchor = dict(path="a.py", side="LEFT", line=2, defect_id="d")
        self.manifest = [dict(id="bug", base="a", head="b", expected=[self.anchor], pair="p", kind="buggy"),
                         dict(id="clean", base="a", head="c", expected=[], pair="p", kind="clean")]
        self.report = dict(manifest_sha256=fingerprint(self.manifest), cases=[dict(
            id=c["id"], base=c["base"], head=c["head"], complete=True, elapsed_seconds=1.0,
            findings=[], coverage=[dict(path="a.py", status="reviewed")], score=dict(tp=999)) for c in self.manifest])
        self.good = copy.deepcopy(self.report)
        self.good["cases"][0]["findings"] = [self.anchor, self.anchor]

    def check(self, first=None, second=None):
        return compare(self.manifest, {"zero": self.report if first is None else first,
                                       "good": self.good if second is None else second})

    def test_recomputes_scores_and_counts_duplicate_comments(self):
        runs = self.check()["runs"]
        self.assertEqual(runs["zero"]["all_cases"]["exact_location"]["fn"], 1)
        good = runs["good"]["all_cases"]
        self.assertEqual(good["exact_location"]["tp"], 1)
        self.assertEqual(good["findings"], 2)
        self.assertEqual(good["pair_success_rate"], 1)

    def test_common_subset_does_not_hide_incomplete_all_case_score(self):
        row = self.good["cases"][1]
        row.update(complete=False, coverage=[dict(path="a.py", status="skipped_budget")])
        result = self.check()
        self.assertEqual(result["common_complete_cases"], ["bug"])
        self.assertEqual(result["runs"]["good"]["all_cases"]["complete_cases"], 1)
        self.assertIsNone(result["runs"]["good"]["common_complete"]["pair_success_rate"])

    def test_clean_alert_and_wrong_side(self):
        self.good["cases"][0]["findings"] = [dict(self.anchor, side="RIGHT")]
        self.good["cases"][1]["findings"] = [self.anchor]
        result = self.check()["runs"]["good"]["all_cases"]
        self.assertEqual(result["clean_alert_rate"], 1)
        self.assertEqual(result["exact_location"]["fp"], 2)
        self.assertEqual(result["exact_location"]["fn"], 1)
        self.assertEqual(result["pair_success_rate"], 0)

    def test_reject_wrong_manifest_and_revision(self):
        for field, value in (("manifest_sha256", "bad"), ("cases", [])):
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.check(dict(self.report, **{field: value}))
        self.report["cases"][0]["head"] = "bad"
        with self.assertRaisesRegex(ValueError, "revision"):
            self.check()

    def test_reject_missing_or_duplicate_coverage(self):
        self.good["cases"][0]["coverage"] = []
        with self.assertRaisesRegex(ValueError, "eligible coverage"):
            self.check()
        self.good["cases"][0]["coverage"] = [dict(path="a.py", status="reviewed")] * 2
        with self.assertRaisesRegex(ValueError, "Duplicate coverage"):
            self.check()

    def test_reject_invalid_completion_and_elapsed(self):
        self.report["cases"][0]["complete"] = False
        with self.assertRaisesRegex(ValueError, "completion"):
            self.check()
        self.report["cases"][0]["complete"] = True
        self.report["cases"][0]["elapsed_seconds"] = float("inf")
        with self.assertRaisesRegex(ValueError, "elapsed"):
            self.check()

    def test_reject_invalid_pair(self):
        self.manifest[1]["pair"] = "wrong"
        with self.assertRaisesRegex(ValueError, "Incomplete manifest pair"):
            self.check()
