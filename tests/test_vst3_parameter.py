"""Single native-parameter edit ownership and fail-closed bridge contracts."""

import copy
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tools import validate as profile, state_render
from vst3_fixtures import make_fixture, reference


class ParameterTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.pak = self.root / "pak"
        self.document = make_fixture(self.pak, b"synthetic opaque state; not an authentic plugin preset")
        self.base = copy.deepcopy(self.document["recipes"][0])
        self.adaptation = dict(kind="adaptation", id="urn:example:recipe:single-override", revision="one", name="One override", toners=[], completeness="complete", base=reference(self.base),
                               edits=[dict(op="set-vst3-parameter", stageId="processor", nativeId=42, domain="normalized-millionths", value=1000000)])
        self.document["recipes"].append(self.adaptation)
        self.document["tones"].append(dict(id="adapted", name="Adapted", preferred={}))
        self.seal()

    def seal(self):
        self.adaptation["fingerprint"] = profile.fingerprint(self.adaptation)
        self.document["tones"][1]["preferred"] = reference(self.adaptation)
        self.document["fingerprint"] = profile.fingerprint(self.document)
        (self.pak / "tonepak.json").write_text(json.dumps(self.document), encoding="utf-8")

    def test_adaptation_preserves_exact_base_stage_and_state_ownership(self):
        loaded = profile.load_directory(self.pak)
        result = profile.validate(loaded)
        original = result[profile.recipe_key(self.base)]["stages"][0]
        adapted = result[profile.recipe_key(self.adaptation)]["stages"][0]
        self.assertEqual(loaded["recipes"][0], self.base)
        self.assertEqual(profile.fingerprint(loaded["recipes"][0]), self.base["fingerprint"])
        self.assertEqual(original["implementation"]["type"], "org.tonepak.vst3-component-state")
        self.assertNotIn("parameter", original["implementation"]["settings"])
        self.assertEqual(adapted["implementation"]["type"], "org.tonepak.vst3-component-state-parameter")
        self.assertEqual(original["id"], adapted["id"])
        self.assertEqual(adapted["stateSource"], original["stateSource"])
        self.assertFalse(adapted["bypass"])
        self.assertEqual(adapted["implementation"]["settings"]["parameter"], {key: self.adaptation["edits"][0][key] for key in ("nativeId", "domain", "value")})

    def test_invalid_domain_range_target_and_multiple_native_ids_fail(self):
        edit = self.adaptation["edits"][0]
        for key, value in (("nativeId", -1), ("value", 1000001), ("domain", "guess-from-name")):
            with self.subTest(key=key):
                before = edit[key];edit[key] = value;self.seal()
                with self.assertRaisesRegex(profile.InvalidPak, "schema"):
                    profile.validate(profile.load_directory(self.pak))
                edit[key] = before
        edit["stageId"] = "absent";self.seal()
        with self.assertRaisesRegex(profile.InvalidPak, "edit target missing"):
            profile.validate(profile.load_directory(self.pak))
        edit["stageId"] = "processor"
        self.adaptation["edits"].append({**edit, "nativeId": 48});self.seal()
        with self.assertRaisesRegex(profile.InvalidPak, "one distinct native parameter"):
            profile.validate(profile.load_directory(self.pak))

    def test_zero_latency_profile_is_explicitly_versioned(self):
        base = self.document["recipes"][0]
        implementation = base["stages"][0]["implementation"]
        implementation["version"] = "0.2-draft.1"
        processing = implementation["settings"]["processing"]
        processing.update(latencySamples=0, eventInputBuses=0, eventOutputBuses=0)
        base["fingerprint"] = profile.fingerprint(base)
        self.document["tones"][0]["preferred"] = reference(base)
        self.document["resources"][0]["recipe"] = reference(base)
        self.adaptation["base"] = reference(base)
        self.seal()
        reconstructed = profile.validate(profile.load_directory(self.pak))
        adapted = reconstructed[profile.recipe_key(self.adaptation)]["stages"][0]
        self.assertEqual(adapted["implementation"]["version"], "0.2-draft.1")
        implementation["version"] = "0.1-draft.1"
        with self.assertRaisesRegex(profile.InvalidPak, "schema"):
            profile.validate_structure(self.document)
        implementation["version"] = "0.2-draft.1"
        del processing["eventInputBuses"]
        with self.assertRaisesRegex(profile.InvalidPak, "schema"):
            profile.validate_structure(self.document)

    def test_bridge_rejects_readonly_or_unconsumed_parameter_before_publication(self):
        document = profile.load_directory(self.pak);reconstructed = profile.validate(document);selected = profile.recipe_key(self.adaptation)
        source = reconstructed[selected]["stages"][0]["dependencySource"]
        resolution = dict(status="met", recipe=reference(self.adaptation), requirements=[dict(key=source["key"], recipe=source["recipe"], candidates=[dict(status="met", reason="exact-plugin-version", matchedClass=dict(classId="0123456789ABCDEF0011223344556677", version="2.1.0"))])])
        stimulus = self.root / "input.raw";stimulus.write_bytes(b"\0" * 131072)
        output = self.root / "output.raw"
        def native(command, stdout, stderr, timeout):
            plan = json.loads(Path(command[1]).read_text());data = b"\0" * 131072;Path(plan["outputPath"]).write_bytes(data)
            facts = dict(protocol=plan["protocol"], classId=plan["classId"], version=plan["version"], outcome="passed", stateRestored=True, cleanupSucceeded=True, deviceAccess=False, editorCreated=False,
                         stateSha256=plan["stateSha256"], inputSha256=plan["inputSha256"], warmupBlocks=32, signalBlocks=128, postActivationLatencySamples=7, postActivationTailSamples=0, processCallsCompleted=160, allProcessedSamplesFinite=True, outputSha256=hashlib.sha256(data).hexdigest(),
                         parameter={**plan["parameter"], "normalizedValue": 1, "flags": self.flags}, parameterPointReads=self.reads, parameterOrdering="component-state-before-first-process-point")
            stdout.write(json.dumps(facts).encode());return subprocess.CompletedProcess(command, 0)
        for flags, reads, message in ((3, 1, "not writable"), (1, 0, "consumption")):
            with self.subTest(flags=flags, reads=reads):
                self.flags, self.reads = flags, reads
                with mock.patch.object(state_render.subprocess, "run", native):
                    with self.assertRaisesRegex(ValueError, message):
                        state_render.render_offline(document, reconstructed, selected, resolution, sys.executable, self.root, stimulus, output)
                self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()
