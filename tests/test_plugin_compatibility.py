"""Portable plug-in compatibility without inventing authorization from a capture."""

import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tools import compatibility, validate as profile
from test_stage_replacement import seal

ROOT = Path(__file__).resolve().parent.parent
PAK = ROOT / "examples/ordered-fallbacks.tonepak"
FIXTURES = ROOT / "examples/plugin-compatibility"
AMP_A = "A" * 32


class CompatibilityTests(unittest.TestCase):
    def setUp(self):
        self.summary = self.fixture("summary.json")
        self.inventory = self.fixture("stock-inventory.json")

    def fixture(self, name):
        return json.loads((FIXTURES / name).read_text(encoding="utf-8"))

    def preferred(self):
        return compatibility.check_summary(self.summary, self.inventory)["recipes"][0]["plugins"][0]

    def test_shared_summary_matches_archive_and_curator_order(self):
        document = profile.load_pak(PAK)
        self.assertEqual(compatibility.summarize(document, self.fixture("feature-evidence.json")), self.summary)
        compatibility.verify_summary(document, self.summary)
        tone = self.summary["tones"][0]
        self.assertEqual(tone["fallbacks"], document["tones"][0]["fallbacks"])
        self.assertEqual(tone["alternatives"], document["tones"][0]["alternatives"])
        recipes = compatibility.check_summary(self.summary, self.inventory)["recipes"]
        self.assertEqual([recipe["status"] for recipe in recipes], ["unmet", "met", "unknown", "met"])
        checks = [recipe["plugins"][0]["candidates"][0]["checks"]["features"] for recipe in recipes[:3]]
        self.assertEqual([check["reason"] for check in checks],
                         ["required-features-unavailable", "required-features-met", "feature-requirements-incomplete"])

    def test_required_gear_can_be_satisfied_by_individually_unlocked_feature(self):
        self.inventory["entries"][0]["features"]["available"].append("amp:extended")
        self.assertEqual(self.preferred()["status"], "met")
        self.summary["recipes"][0]["plugins"][0]["features"] = {"coverage": "unknown", "required": []}
        self.assertEqual(self.preferred()["status"], "unknown")

    def test_stock_catalog_labels_and_identity_scope(self):
        stock = compatibility.stock_edition_view(self.summary, self.inventory)
        self.assertEqual([row["status"] for row in stock["recipes"]],
                         ["additional-gear-required", "stock-tier-match", "unknown", "no-plugin-requirements"])
        missing = stock["recipes"][0]["plugins"][0]["features"][0]
        self.assertEqual((missing["id"], missing["status"]), ("amp:extended", "unmet"))
        self.inventory["entries"][0]["version"] = "1.0.1"
        unknown = compatibility.stock_edition_view(self.summary, self.inventory)["recipes"][0]
        self.assertEqual(unknown["status"], "unknown")
        self.assertEqual(unknown["plugins"][0]["reason"], "stock-class-or-version-unknown")

    def test_installed_version_is_a_candidate_without_numeric_ordering(self):
        self.inventory["entries"][0]["features"]["available"].append("amp:extended")
        self.inventory["entries"][0]["version"] = "0.9.9 (R2)"
        checks = self.preferred()["candidates"][0]["checks"]
        self.assertEqual(checks["version"], {"status": "unmet", "reason": "version-outside-declared-set"})
        self.summary["recipes"][0]["plugins"][0]["dependency"]["acceptedVersions"] = ["0.9.9 (R2)"]
        selected = self.preferred()
        self.assertEqual(selected["status"], "met")
        self.assertEqual(selected["candidates"][0]["checks"]["version"]["reason"], "explicitly-compatible-version")

    def test_candidate_checks_do_not_combine_separate_installations(self):
        other = copy.deepcopy(self.inventory["entries"][0])
        other["version"] = "1.0.1"
        other["features"]["available"].append("amp:extended")
        self.inventory["entries"].append(other)
        assessment = self.preferred()
        self.assertEqual(assessment["identity"]["status"], "met")
        self.assertEqual(assessment["status"], "unmet")
        self.assertEqual([item["status"] for item in assessment["candidates"]], ["unmet", "unmet"])

    def test_incomplete_or_unverified_class_inventory_is_unknown(self):
        self.inventory["entries"].pop(0)
        self.assertEqual(self.preferred()["identity"], {"status": "unmet", "reason": "class-not-installed"})
        self.inventory["coverage"] = "partial"
        self.assertEqual(self.preferred()["identity"], {"status": "unknown", "reason": "class-inventory-incomplete"})
        self.inventory.update(coverage="complete", entries=[{
            "classId": AMP_A, "verified": False, "source": "vst3-moduleinfo"}])
        self.assertEqual(self.preferred()["identity"], {"status": "unknown", "reason": "class-metadata-unverified"})

    def test_inventory_rejects_paths_and_contradictory_feature_facts(self):
        candidate = self.inventory["entries"][0]
        candidate["path"] = "/installed/amp.vst3"
        with self.assertRaisesRegex(profile.InvalidPak, "schema"):
            self.preferred()
        del candidate["path"]
        candidate["features"]["unavailable"].append("amp:stock")
        with self.assertRaisesRegex(profile.InvalidPak, "contradicts"):
            self.preferred()

    def test_matching_class_and_features_cannot_override_executable_pin(self):
        plugin = self.summary["recipes"][0]["plugins"][0]
        plugin["moduleSha256"] = "a" * 64
        candidate = self.inventory["entries"][0]
        candidate["features"]["available"].append("amp:extended")
        self.assertEqual(self.preferred()["status"], "unknown")
        candidate["moduleSha256"] = "b" * 64
        self.assertEqual(self.preferred()["candidates"][0]["checks"]["module"]["reason"], "module-fingerprint-mismatch")
        candidate["moduleSha256"] = plugin["moduleSha256"]
        self.assertEqual(self.preferred()["status"], "met")

    def test_duplicate_or_stale_stage_evidence_is_rejected(self):
        document = profile.load_pak(PAK)
        observations = self.fixture("feature-evidence.json")
        repeated = copy.deepcopy(observations["stages"][0])
        observations["stages"].append(repeated)
        with self.assertRaisesRegex(profile.InvalidPak, "exact offered recipe"):
            compatibility.summarize(document, observations)
        repeated["recipe"]["fingerprint"] = "sha256:" + "f" * 64
        with self.assertRaisesRegex(profile.InvalidPak, "exact offered recipe"):
            compatibility.summarize(document, observations)

    def test_after_download_verification_checks_content_and_fingerprints(self):
        document = profile.load_pak(PAK)
        self.summary["recipes"][0]["plugins"][0]["dependency"]["classId"] = "F" * 32
        with self.assertRaisesRegex(profile.InvalidPak, "does not match"):
            compatibility.verify_summary(document, self.summary)
        self.summary = self.fixture("summary.json")
        self.summary["pak"]["fingerprint"] = "sha256:" + "f" * 64
        with self.assertRaisesRegex(profile.InvalidPak, "does not match"):
            compatibility.verify_summary(document, self.summary)

    def test_inherited_capture_has_original_processing_and_state_fingerprint(self):
        processing = {"mode": "realtime", "sampleRate": 48000, "sampleFormat": "float32",
                      "inputChannels": 2, "outputChannels": 2, "latencySamples": 16,
                      "tailSamples": 0, "blockFrames": [64, 128], "preferredBlockFrames": 64}
        raw = b"opaque compatibility fixture"
        digest = profile.file_fingerprint(raw)
        base = {"kind": "recipe", "id": "urn:example:recipe:captured", "revision": "1",
                "name": "Capture", "toners": [], "completeness": "complete",
                "dependencies": [copy.deepcopy(self.summary["recipes"][0]["plugins"][0]["dependency"])],
                "files": [{"key": "state", "bytes": len(raw), "fingerprint": digest}],
                "stages": [{"id": "amp", "name": "Amp", "bypass": False, "implementation": {
                    "type": profile.SONG_STATE_TYPE, "version": "0.2-draft.1", "settings": {
                        "dependencyKey": "amp-plugin", "componentStateKey": "state", "processing": processing}}}]}
        base["fingerprint"] = profile.fingerprint(base)
        adapted = {"kind": "adaptation", "id": "urn:example:recipe:captured-variant", "revision": "1",
                   "name": "Capture variant", "toners": [], "completeness": "complete",
                   "base": compatibility.reference(base), "edits": [{"op": "add-stage", "position": {"at": "last"},
                       "stage": {"id": "trim", "name": "Trim", "bypass": False, "implementation": {
                           "type": "org.tonepak.gain", "version": "0.2-draft.1",
                           "settings": {"linearGain": "0.5"}}}}]}
        adapted["fingerprint"] = profile.fingerprint(adapted)
        document = {"format": "tonepak-directory-draft-1", "id": "urn:example:pak:captured", "revision": "1",
                    "name": "Capture", "curators": [], "recipes": [base, adapted],
                    "tones": [{"id": "amp-tone", "name": "Amp", "preferred": compatibility.reference(adapted)}],
                    "resources": [{"recipe": compatibility.reference(base), "key": "state", "path": "state/amp.bin"}]}
        document["fingerprint"] = profile.fingerprint(document)
        loaded = profile.LoadedPak(document, {profile.file_binding(base, "state"): raw})
        self.summary = compatibility.summarize(loaded)
        self.assertEqual(len(self.summary["recipes"]), 1)
        plugin = self.summary["recipes"][0]["plugins"][0]
        self.assertEqual(plugin["stateFingerprint"], digest)
        self.assertEqual(plugin["processing"], processing)
        self.assertEqual(plugin["versionPolicy"], "authored-version-only")
        self.inventory["processing"] = {
            "mode": "realtime", "sampleRate": 48000, "sampleFormat": "float32",
            "inputChannels": 2, "outputChannels": 2, "maximumLatencySamples": 128,
            "acceptsUnboundedTail": True, "pluginBlockFrames": [128, 256],
        }
        self.assertEqual(self.preferred()["processing"]["status"], "met")
        self.inventory["processing"]["pluginBlockFrames"] = [256]
        self.assertEqual(self.preferred()["processing"]["mismatched"], ["pluginBlockFrames"])
        self.inventory["processing"]["pluginBlockFrames"] = [64]
        plugin["dependency"]["acceptedVersions"] = ["1.0.1"]
        self.inventory["entries"][0]["version"] = "1.0.1"
        checks = self.preferred()["candidates"][0]["checks"]
        self.assertEqual(checks["version"], {"status": "unmet", "reason": "authored-version-required"})

    def test_declared_unbounded_tail_requires_host_support(self):
        required = {"tailSamples": 4294967295}
        self.assertEqual(compatibility.check_processing(required, {})["status"], "unknown")
        self.assertEqual(compatibility.check_processing(required, {"acceptsUnboundedTail": False})["status"], "unmet")
        self.assertEqual(compatibility.check_processing(required, {"acceptsUnboundedTail": True})["status"], "met")

    def test_inactive_processor_is_not_an_effective_requirement(self):
        loaded = profile.load_pak(ROOT / "examples/amp-replacement.tonepak")
        original = loaded["recipes"][0]
        original["stages"][1]["bypass"] = True
        # Retain the existing adaptation and its active replacement of the base stage.
        files = {(key[:2], key[3]): data for key, data in loaded.authored_files.items()}
        seal(loaded)
        loaded = profile.LoadedPak(loaded, {
            profile.file_binding(item["recipe"], item["key"]): files[(profile.recipe_key(item["recipe"]), item["key"])]
            for item in loaded["resources"]
        })
        summary = compatibility.summarize(loaded)
        self.assertEqual(summary["recipes"][0]["plugins"], [])
        self.assertEqual(len(summary["recipes"][1]["plugins"]), 1)

    def test_cli_checks_inventory_and_verifies_pak(self):
        with tempfile.TemporaryDirectory() as temp:
            summary_file = Path(temp) / "summary.json"
            tool = [sys.executable, str(ROOT / "tools/compatibility.py")]
            generated = subprocess.run([*tool, "summarize", str(PAK), "--evidence", str(FIXTURES / "feature-evidence.json")],
                                       capture_output=True, check=True, timeout=10)
            summary_file.write_bytes(generated.stdout)
            subprocess.run([*tool, "verify", str(PAK), str(summary_file)], capture_output=True, check=True, timeout=10)
            checked = subprocess.run([*tool, "check", str(summary_file), "--inventory", str(FIXTURES / "stock-inventory.json")],
                                     capture_output=True, check=True, timeout=10)
            self.assertEqual(json.loads(checked.stdout)["recipes"][0]["status"], "unmet")


if __name__ == "__main__":
    unittest.main()
