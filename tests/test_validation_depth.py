"""Run the worked example via the documented CLI and check its claim boundaries."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from examples.validation_depth import run as demo
from tools import validate as spec

ROOT = Path(__file__).resolve().parents[1]


class ValidationDepthTests(unittest.TestCase):
    def cli(self, mode):
        proc = subprocess.run(
            [sys.executable, "-m", "examples.validation_depth.run", mode],
            cwd=ROOT, capture_output=True, text=True, timeout=20, check=True,
        )
        return json.loads(proc.stdout)

    def test_examples_compare_the_same_pak_at_different_depths(self):
        fast, explain, deep = [self.cli(mode) for mode in ("fast", "explain", "deep")]
        self.assertEqual(fast["pak"], explain["pak"])
        self.assertEqual(explain["pak"], deep["pak"])
        for report in (fast, explain, deep):
            self.assertEqual(report["pakIntegrity"], "valid")
            self.assertEqual(report["backend"], "synthetic-only")
        self.assertNotIn("declaredCompatibility", fast)
        failure, = fast["preparation"]
        self.assertEqual((failure["stage"], failure["reason"], failure["parameterId"]),
                         ("amp", "parameter-not-present", 20))
        self.assertIsNone(fast["selected"])
        self.assertEqual(explain["preparation"], [])
        self.assertIsNone(explain["selected"])
        self.assertEqual(explain["declaredCompatibility"], deep["declaredCompatibility"])
        for row in explain["declaredCompatibility"]["recipes"]:
            self.assertEqual(row["status"], "unknown")
            checks = row["plugins"][0]["candidates"][0]["checks"]
            self.assertEqual(checks["version"]["status"], "met")
            self.assertEqual(checks["features"]["reason"], "feature-requirements-unknown")
        self.assertEqual(deep["processing"]["sampleRate"], 48000)
        self.assertEqual(deep["preparation"][0], failure)
        fallback = deep["preparation"][1]
        self.assertEqual(fallback["status"], "prepared")
        self.assertEqual(fallback["build"], "demo-amp-b-201")
        self.assertEqual(fallback["probe"], {"frames": 64, "peak": .25})
        self.assertEqual(deep["selected"], deep["declaredCompatibility"]["tones"][0]["fallbacks"][0])

    def test_invalid_pak_never_reaches_preparation_or_matching(self):
        document = json.loads((demo.PAK / "tonepak.json").read_text())
        document["recipes"][0]["name"] = "Unsealed edit"
        with tempfile.TemporaryDirectory(suffix=".tonepak") as directory:
            pak = Path(directory)
            (pak / "tonepak.json").write_text(json.dumps(document))
            with mock.patch.object(demo, "prepare") as prepare, mock.patch.object(demo, "inventory") as inventory:
                for mode in ("fast", "explain", "deep", "override"):
                    with self.subTest(mode=mode), self.assertRaisesRegex(spec.InvalidPak, "fingerprint mismatch"):
                        demo.run(mode, pak)
                prepare.assert_not_called()
                inventory.assert_not_called()

    def test_deep_checks_fallback_even_if_preferred_works(self):
        amp = {**demo.AMPS["A" * 32], "controls": {20}}
        with mock.patch.dict(demo.AMPS, {"A" * 32: amp}):
            fast = demo.run("fast")
            deep = demo.run("deep")
        self.assertEqual(fast["selected"], deep["selected"])
        self.assertEqual(len(fast["preparation"]), 1)
        self.assertEqual([row["status"] for row in deep["preparation"]], ["prepared", "prepared"])

    def test_explicit_trial_does_not_change_authored_match(self):
        report = self.cli("override")
        preferred = report["declaredCompatibility"]["recipes"][0]
        self.assertEqual(preferred["status"], "unmet")
        self.assertEqual(preferred["plugins"][0]["candidates"][0]["checks"]["version"],
                         {"status": "unmet", "reason": "authored-version-required"})
        outcome, = report["preparation"]
        self.assertEqual((outcome["status"], outcome["version"]), ("prepared", "1.1"))
        self.assertEqual(report["audition"]["status"], "available-under-local-override")
        self.assertEqual(report["audition"]["userAcceptance"], "not-recorded")
        self.assertEqual(report["audition"]["build"], outcome["build"])
        self.assertIsNone(report["selected"])
