import unittest
from reviewer.adjudicate import adjudicate, judgment_template
from reviewer.identity import fingerprint

class AdjudicationTests(unittest.TestCase):
    def setUp(self):
        self.manifest = [{"id":"a","base":"base","head":"head","expected":[{"defect_id":"d1"},{"defect_id":"d2"}]}]
        self.report = {"manifest_sha256":fingerprint(self.manifest),"cases":[{"id":"a","base":"base","head":"head","complete":False,"findings":[{}, {}, {}, {}, {}]}]}
        self.judgments = {"report_sha256":fingerprint(self.report),"judgments":[
            {"case_id":"a","finding_index":i,"status":status,"defect_id":defect,"rationale":"checked"}
            for i,(status,defect) in enumerate([("known","d1"),("known","d1"),("novel_valid","n1"),("false_positive",None),("uncertain",None)])
        ]}

    def test_metrics(self):
        result = adjudicate(self.manifest,self.report,self.judgments)
        self.assertEqual(result["known_recall"],0.5)
        self.assertEqual(result["unique_useful_finding_rate"],0.4)
        self.assertEqual(result["duplicate"],1)
        self.assertEqual(result["complete_cases"],0)

    def test_missing_judgment(self):
        with self.assertRaises(ValueError):
            adjudicate(self.manifest,self.report,dict(self.judgments, judgments=self.judgments["judgments"][:-1]))

    def test_invalid_novel(self):
        self.judgments["judgments"][2]["defect_id"] = "d2"
        with self.assertRaises(ValueError):
            adjudicate(self.manifest,self.report,self.judgments)

    def test_wrong_report(self):
        self.report["cases"][0]["findings"][0]["changed"] = True
        with self.assertRaises(ValueError):
            adjudicate(self.manifest,self.report,self.judgments)

    def test_wrong_manifest(self):
        self.manifest[0]["expected"].append({"defect_id":"another"})
        with self.assertRaises(ValueError):
            adjudicate(self.manifest,self.report,self.judgments)

    def test_template(self):
        template = judgment_template(self.report)
        self.assertEqual(template["report_sha256"], fingerprint(self.report))
        self.assertEqual(len(template["judgments"]), 5)
