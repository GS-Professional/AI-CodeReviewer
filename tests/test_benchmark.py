import json
import tempfile
import shutil
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from reviewer.benchmark import FIXTURES, build
from reviewer.diff import changes
from reviewer.identity import fingerprint


class BenchmarkTests(unittest.TestCase):
    def test_fixture_pairs_reproducible_and_oracles_outside_git(self):
        fixtures = (FIXTURES[0], FIXTURES[2])
        with tempfile.TemporaryDirectory() as tmp, patch("reviewer.benchmark.FIXTURES", fixtures):
            first, second = (Path(tmp) / n for n in ("first", "second"))
            a, b = build(first), build(second)
            self.assertEqual(a, b)
            self.assertEqual(a["oracle_checks"], 6)
            self.assertEqual(a["cases"], 4)
            manifest = json.loads((first / "manifest.json").read_text())
            self.assertEqual(a["manifest_sha256"], fingerprint(manifest))
            for c in manifest:
                repo = first / "repos" / c["repository"]
                self.assertFalse((repo / "oracle-results.json").exists())
                self.assertFalse((repo / "manifest.json").exists())
                diff = changes(repo, c["base"], c["head"])
                self.assertEqual(len(diff), 1)
                self.assertEqual(bool(c["expected"]), c["kind"] == "buggy")

    def test_rejects_existing_destination(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(FileExistsError):
                build(Path(tmp))

    def test_rejects_oracle_that_does_not_detect_bug(self):
        with tempfile.TemporaryDirectory() as tmp, patch("reviewer.benchmark.FIXTURES", (replace(FIXTURES[0], oracle="assert True\n"),)):
            root = Path(tmp) / "output"
            with self.assertRaisesRegex(RuntimeError, "Unexpected oracle result"):
                build(root)
            self.assertFalse((root / "manifest.json").exists())

    @unittest.skipUnless(shutil.which("node") and shutil.which("g++"), "Optional multilingual toolchains unavailable")
    def test_multilingual_oracles(self):
        with tempfile.TemporaryDirectory() as tmp, patch("reviewer.benchmark.FIXTURES", ()):
            root = Path(tmp) / "multi"
            result = build(root, multilingual=True)
            self.assertEqual(result["cases"], 8)
            self.assertEqual(result["oracle_checks"], 12)
            manifest = json.loads((root / "manifest.json").read_text())
            self.assertEqual({Path(c["expected"][0]["path"]).suffix for c in manifest if c["expected"]},
                             {".js", ".hpp"})
