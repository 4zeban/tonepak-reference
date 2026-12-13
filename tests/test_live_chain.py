import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from tools import validate as profile


ROOT = Path(__file__).resolve().parent.parent


class LiveChainTests(unittest.TestCase):
    def setUp(self):
        example = ROOT / "examples/external-cabinet.tonepak/tonepak.json"
        self.document = json.loads(example.read_text(encoding="utf-8"))
        self.recipe = self.document["recipes"][0]
        self.document["recipes"] = [self.recipe]
        self.document["tones"] = [self.document["tones"][0]]
        self.recipe["dependencies"].append({
            "key": "effect", "kind": "plugin", "format": "vst3", "name": "Test effect",
            "classId": "00000000000000000000000000000001", "authoredVersion": "1",
        })
        self.plugin = {
            "dependencyKey": "effect", "moduleSha256": hashlib.sha256(b"test effect").hexdigest(),
            "initialState": "factory-default", "parameters": [{"id": 42, "normalizedValue": "0.375"}],
            "processing": {"blockFrames": [64, 128, 256], "preferredBlockFrames": 64},
        }
        self.recipe["stages"].insert(1, {
            "id": "effect", "name": "Test effect", "bypass": False,
            "implementation": {"type": profile.LIVE_PARAMETERS_TYPE, "version": "0.1-draft.1", "settings": self.plugin},
        })
        self.cabinet = {"dependencyKey": "cabinet-ir", "channelMode": "mono-per-channel",
                        "normalizationL2Target": "0.125", "outputGain": "8"}
        self.recipe["stages"][2]["implementation"].update(version="0.2-draft.1", settings=self.cabinet)
        self.recipe["stages"][0]["implementation"].update(version="0.2-draft.1", settings={"linearGain": "0.5"})

    def validate(self):
        self.recipe["fingerprint"] = profile.fingerprint(self.recipe)
        self.document["tones"][0]["preferred"] = {key: self.recipe[key] for key in ("id", "revision", "fingerprint")}
        self.document["fingerprint"] = profile.fingerprint(self.document)
        return profile.validate(self.document)[profile.recipe_key(self.recipe)]["stages"]

    def test_order_and_dependency_sources(self):
        gain, effect, cabinet = self.validate()
        self.assertEqual([stage["id"] for stage in (gain, effect, cabinet)], ["input-gain", "effect", "cabinet"])
        for stage, key in ((effect, "effect"), (cabinet, "cabinet-ir")):
            self.assertEqual(stage["dependencySource"]["key"], key)
            self.assertEqual(stage["dependencySource"]["recipe"]["fingerprint"], self.recipe["fingerprint"])

    def test_preference_and_parameter_identity_are_validated(self):
        self.plugin["processing"]["preferredBlockFrames"] = 512
        with self.assertRaisesRegex(ValueError, "preferred live VST3 block size"):
            self.validate()
        del self.plugin["processing"]["preferredBlockFrames"]
        self.plugin["parameters"].append({"id": 42, "normalizedValue": "0.5"})
        with self.assertRaisesRegex(ValueError, "duplicate live VST3 parameter ID"):
            self.validate()

    def test_cabinet_normalization_requires_a_positive_target(self):
        self.cabinet["normalizationL2Target"] = "0"
        with self.assertRaisesRegex(ValueError, "cabinet normalization target"):
            self.validate()

    def test_nam_identity_and_explicit_layout_transition(self):
        data = b"NAM inventory fixture"
        self.recipe["dependencies"][1] = {
            "key": "effect", "kind": "nam-model", "name": "Local capture", "sampleRate": 48000,
            "fingerprint": "sha256:" + hashlib.sha256(data).hexdigest(), "bytes": len(data),
        }
        stages = self.recipe["stages"]
        stages[0]["implementation"].update(version="0.3-draft.1", settings={"linearGain": "0.5", "layout": "mono"})
        stages[1]["implementation"] = {
            "type": profile.NAM_MODEL_TYPE, "version": "0.1-draft.1",
            "settings": {"dependencyKey": "effect", "childIndex": 1},
        }
        channel_map = {
            "id": "expand", "name": "Expand to stereo", "bypass": False,
            "implementation": {"type": profile.CHANNEL_MAP_TYPE, "version": "0.1-draft.1",
                               "settings": {"mode": "mono-to-stereo"}},
        }
        with self.assertRaisesRegex(ValueError, "layout mismatch before stage cabinet"):
            self.validate()
        stages.insert(2, channel_map)
        effective = self.validate()
        self.assertEqual(profile.live_chain_layouts(effective), ("mono", "stereo"))

        key = profile.recipe_key(self.recipe)
        with tempfile.TemporaryDirectory() as folder:
            candidate = Path(folder) / "capture.nam"
            candidate.write_bytes(data)
            resolved = profile.resolve_dependencies(self.document, profile.validate(self.document), key, [candidate])
            nam = next(item for item in resolved["requirements"] if item.get("kind") == "nam-model")
            self.assertEqual((nam["status"], nam["reason"]), ("met", "exact-local-match"))
            candidate.write_bytes(data[::-1])
            resolved = profile.resolve_dependencies(self.document, profile.validate(self.document), key, [candidate])
            nam = next(item for item in resolved["requirements"] if item.get("kind") == "nam-model")
            self.assertEqual((nam["status"], nam["reason"]), ("unmet", "mismatched-in-supplied-inventory"))

        channel_map["bypass"] = True
        with self.assertRaisesRegex(ValueError, "channel map cannot be bypassed"):
            self.validate()
