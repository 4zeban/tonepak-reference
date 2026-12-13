"""State-byte admission and publication boundaries; synthetic state only."""

import hashlib
import json
from pathlib import Path
import subprocess
import struct
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tools import validate as profile, state_render
from vst3_fixtures import make_fixture


class StateTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.pak = self.root / "state.tonepak"
        self.state = b"synthetic opaque bytes; not a real plugin state"
        make_fixture(self.pak, self.state)
        self.document = profile.load_directory(self.pak)
        self.reconstructed = profile.validate(self.document)
        self.selected = profile.recipe_key(self.document["recipes"][0])
        self.output = self.root / "output.raw"
        self.input = self.root / "input.raw"
        self.input.write_bytes(b"\0" * 131072)
        owner = self.document["recipes"][0]
        self.resolution = {"status": "met", "recipe": {key: owner[key] for key in ("id", "revision", "fingerprint")}, "requirements": [{"key": "processor", "recipe": {key: owner[key] for key in ("id", "revision", "fingerprint")}, "candidates": [{"status": "met", "reason": "exact-plugin-version", "matchedClass": {"classId": "0123456789ABCDEF0011223344556677", "version": "2.1.0"}}]}]}

    def test_component_bytes_are_verified_and_do_not_decode_as_gain_json(self):
        stage = self.reconstructed[self.selected]["stages"][0]
        self.assertEqual(stage["stateSource"]["key"], "component")
        self.assertEqual(self.document.authored_files[(*self.selected, self.document["recipes"][0]["fingerprint"], "component")], self.state)
        (self.pak / "states/component.bin").write_bytes(self.state + b"changed")
        with self.assertRaisesRegex(profile.InvalidPak, "authored file fingerprint mismatch"):
            profile.validate(profile.load_directory(self.pak))

    def render(self):
        return state_render.render_offline(
            self.document, self.reconstructed, self.selected, self.resolution,
            sys.executable, self.root, self.input, self.output,
        )

    def native(self, *, change=None, samples=None, exit_code=0):
        """Fake only the child process; execute the bridge's real receipt and output checks."""
        def run(command, stdout, stderr, timeout):
            plan = json.loads(Path(command[1]).read_text())
            self.assertEqual(plan["mode"], "restore")
            self.assertEqual(Path(plan["statePath"]).read_bytes(), self.state)
            self.assertNotEqual(Path(plan["outputPath"]), self.output)
            self.assertEqual(timeout, 45)
            data = b"\0" * 131072 if samples is None else samples
            Path(plan["outputPath"]).write_bytes(data)
            facts = dict(protocol=plan["protocol"], outcome="passed", classId=plan["classId"],
                         version=plan["version"], stateRestored=True, cleanupSucceeded=True,
                         deviceAccess=False, editorCreated=False, stateSha256=plan["stateSha256"],
                         inputSha256=plan["inputSha256"], warmupBlocks=32, signalBlocks=128,
                         postActivationLatencySamples=7, postActivationTailSamples=0,
                         processCallsCompleted=160, allProcessedSamplesFinite=True,
                         outputSha256=hashlib.sha256(data).hexdigest())
            if change:
                facts.update(change)
            stdout.write(json.dumps(facts).encode())
            return subprocess.CompletedProcess(command, exit_code)
        return run

    def test_bad_receipts_never_publish_or_consume_the_requested_output_path(self):
        cases = (
            ({"version": "2.2.0"}, "class/version or protocol differs"),
            ({"cleanupSucceeded": False}, "restoration/cleanup/device-free evidence"),
            ({"deviceAccess": True}, "restoration/cleanup/device-free evidence"),
            ({"stateSha256": "0" * 64}, "bindings or finite processing profile differ"),
            ({"inputSha256": "0" * 64}, "bindings or finite processing profile differ"),
            ({"processCallsCompleted": 159}, "processing observations differ"),
            ({"postActivationTailSamples": 1}, "processing observations differ"),
            ({"outputSha256": "0" * 64}, "output hash differs"),
        )
        for alteration, message in cases:
            with self.subTest(alteration=alteration), mock.patch.object(
                state_render.subprocess, "run", self.native(change=alteration)
            ):
                with self.assertRaisesRegex(ValueError, message):
                    self.render()
                self.assertFalse(self.output.exists(), "a refused receipt must not publish")
        # A good hash and a claim that samples are finite cannot excuse the samples.
        nonfinite = struct.pack("<f", float("nan")) + b"\0" * (131072 - 4)
        with mock.patch.object(state_render.subprocess, "run", self.native(samples=nonfinite)):
            with self.assertRaisesRegex(ValueError, "native output is nonfinite"):
                self.render()
            self.assertFalse(self.output.exists())

    def test_child_failure_or_timeout_does_not_publish_and_retry_can_succeed(self):
        with mock.patch.object(state_render.subprocess, "run", self.native(exit_code=1)):
            with self.assertRaisesRegex(ValueError, "native state render failed"):
                self.render()
        self.assertFalse(self.output.exists())
        with mock.patch.object(state_render.subprocess, "run", side_effect=subprocess.TimeoutExpired("host", 45)):
            with self.assertRaises(subprocess.TimeoutExpired):
                self.render()
        self.assertFalse(self.output.exists())
        with mock.patch.object(state_render.subprocess, "run", self.native()):
            receipt = self.render()
        self.assertEqual(receipt["outcome"], "passed")
        self.assertEqual(self.output.read_bytes(), b"\0" * 131072)

    def test_unmatched_dependency_or_existing_output_never_starts_the_child(self):
        self.resolution["status"] = "unknown"
        with mock.patch.object(state_render.subprocess, "run") as child:
            with self.assertRaisesRegex(ValueError, "inventory requirement is not met"):
                self.render()
            self.assertFalse(self.output.exists())
            self.resolution["status"] = "met"
            self.output.write_bytes(b"keep this")
            with self.assertRaisesRegex(ValueError, "output must not already exist"):
                self.render()
            self.assertEqual(self.output.read_bytes(), b"keep this")
            child.assert_not_called()


if __name__ == "__main__":
    unittest.main()
