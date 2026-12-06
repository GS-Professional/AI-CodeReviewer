import unittest
from reviewer.adjudicate import adjudicate

class AdjudicationTests(unittest.TestCase):
    def setUp(self):
        self.manifest = [{"id":"a","expected":[{"defect_id":"d1"},{"defect_id":"d2"}]}]
        self.report = {"cases":[{"id":"a","complete":False,"findings":[{}, {}, {}, {}, {}]}]}
        self.judgments = [
            {"case_id":"a","finding_index":i,"status":status,"defect_id":defect,"rationale":"checked"}
            for i,(status,defect) in enumerate([("known","d1"),("known","d1"),("novel_valid","n1"),("false_positive",None),("uncertain",None)])
        ]

    def test_metrics(self):
        result = adjudicate(self.manifest,self.report,self.judgments)
        self.assertEqual(result["known_recall"],0.5)
        self.assertEqual(result["unique_useful_finding_rate"],0.4)
        self.assertEqual(result["duplicate"],1)
        self.assertEqual(result["complete_cases"],0)

    def test_missing_judgment(self):
        with self.assertRaises(ValueError):
            adjudicate(self.manifest,self.report,self.judgments[:-1])

    def test_invalid_novel(self):
        self.judgments[2]["defect_id"] = "d2"
        with self.assertRaises(ValueError):
            adjudicate(self.manifest,self.report,self.judgments)
