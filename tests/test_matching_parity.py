"""The inventory-only resolver and catalog matcher share authored identity rules."""
import json
from pathlib import Path
import tempfile
import unittest

import test_processing_projection as fixtures
from test_processing_projection import PROFILES, SONG, LIVE_PARAMS, V1, V2
from tools import compatibility as compat, external_ir, validate as spec
from vst3_fixtures import reference


class MatchingParityTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.pak = self.root / "source"

    def fixture(self, kind, version, **dependency_fields):
        fixtures.ProcessingProjectionTests().fixture(self.pak, kind, version, PROFILES[(kind, version)])
        doc = json.loads((self.pak / "tonepak.json").read_text())
        recipe, = doc["recipes"]
        dependency, = recipe["dependencies"]
        dependency.update(dependency_fields)
        recipe["fingerprint"] = spec.fingerprint(recipe)
        doc["tones"][0]["preferred"] = reference(recipe)
        if "resources" in doc:
            doc["resources"][0]["recipe"] = reference(recipe)
        doc["fingerprint"] = spec.fingerprint(doc)
        (self.pak / "tonepak.json").write_text(json.dumps(doc))
        self.document = spec.load_pak(self.pak)
        self.rebuilt = spec.validate(self.document)
        self.selected = spec.recipe_key(recipe)
        self.summary = compat.summarize_validated(self.document, self.rebuilt)
        return dependency

    def assess(self, class_id, version, *, context=None, module=None, verified=True):
        candidate = dict(classId=class_id, version=version, verified=verified, source="factory-class-info")
        if module is not None:
            candidate["moduleSha256"] = module
        data = {"entries": [candidate]}
        if context is not None:
            data["classIdContext"] = context
        path = self.root / "inventory.json"
        path.write_text(json.dumps({"format": "tonepak-vst3-inventory-draft-1", **data}))
        narrow = external_ir.resolve_dependencies(self.document, self.rebuilt, self.selected,
                                                  plugin_inventories=[path])
        broad = compat.check_summary(self.summary, {
            "format": "tonepak-compatibility-inventory-draft-1", "coverage": "complete", **data})
        self.assertIn("native-preparation", narrow["notAssessed"])
        return narrow["requirements"][0], broad["recipes"][0]["plugins"][0]

    def test_song_state_cannot_use_listed_alternate_version(self):
        dep = self.fixture(SONG, V1, acceptedVersions=["2.2.0"])
        narrow, broad = self.assess(dep["classId"], "2.2.0")
        expected = {"status": "unmet", "reason": "authored-version-required"}
        self.assertEqual({key: narrow[key] for key in expected}, expected)
        self.assertEqual(broad["candidates"][0]["checks"]["version"], expected)
        self.assertEqual(narrow["expected"]["acceptedVersions"], [])

    def test_missing_and_wrong_hash_cannot_become_identity_matches(self):
        dep = self.fixture(LIVE_PARAMS, V1)
        for digest, expected, reason in ((None, "unknown", "module-fingerprint-unknown"),
                                         ("b" * 64, "unmet", "module-fingerprint-mismatch"),
                                         ("a" * 64, "met", "module-fingerprint-matched")):
            with self.subTest(digest=digest):
                narrow, broad = self.assess(dep["classId"], dep["authoredVersion"], module=digest)
                self.assertEqual(narrow["status"], expected)
                self.assertEqual(narrow["candidates"][0]["checks"]["module"],
                                 {"status": expected, "reason": reason})
                self.assertEqual(broad["candidates"][0]["checks"]["module"],
                                 narrow["candidates"][0]["checks"]["module"])

    def test_windows_override_uses_one_id_in_each_representation(self):
        raw = "AABBCCDDEEFF00112233445566778899"
        dep = self.fixture(LIVE_PARAMS, V2, windowsRawClassId=raw)
        # Literal vectors, not calculated with the same converter as the matcher.
        cases = (
            ("windows", "factory-bytes", raw, "met"),
            ("windows", "canonical-guid", "DDCCBBAAFFEE11002233445566778899", "met"),
            ("windows", "factory-bytes", "67452301AB89EFCD0011223344556677", "unmet"),
            ("windows", "canonical-guid", dep["classId"], "unmet"),
            ("macos", "factory-bytes", dep["classId"], "met"),
            ("macos", "canonical-guid", raw, "unmet"),
        )
        for platform, encoding, identifier, expected in cases:
            with self.subTest(platform=platform, encoding=encoding, identifier=identifier):
                narrow, broad = self.assess(identifier, dep["authoredVersion"],
                                            context={"platform": platform, "encoding": encoding})
                self.assertEqual(narrow["status"], expected)
                self.assertEqual(broad["identity"]["status"], expected)
        narrow, broad = self.assess(dep["classId"], dep["authoredVersion"])
        self.assertEqual(narrow["reason"], "class-id-context-unknown")
        self.assertEqual(broad["identity"], {"status": "unknown", "reason": "class-id-context-unknown"})

    def test_song_state_keeps_exact_version_and_never_guesses_platform(self):
        raw = "AABBCCDDEEFF00112233445566778899"
        dep = self.fixture(SONG, V2, windowsRawClassId=raw, acceptedVersions=["2.2.0"])
        windows_raw = {"platform": "windows", "encoding": "factory-bytes"}
        windows_guid = {"platform": "windows", "encoding": "canonical-guid"}
        mac = {"platform": "macos", "encoding": "factory-bytes"}
        for identifier, context, status in (
            (raw, windows_raw, "met"),
            ("DDCCBBAAFFEE11002233445566778899", windows_guid, "met"),
            (dep["classId"], windows_guid, "unmet"),
            (dep["classId"], mac, "met"),
            (raw, mac, "unmet"),
            (dep["classId"], None, "unknown"),
        ):
            with self.subTest(identifier=identifier, context=context):
                narrow, broad = self.assess(identifier, dep["authoredVersion"], context=context)
                self.assertEqual(narrow["status"], status)
                self.assertEqual(broad["identity"]["status"], status)
        narrow, broad = self.assess(raw, "2.2.0", context=windows_raw)
        self.assertEqual(narrow["reason"], "authored-version-required")
        self.assertEqual(broad["candidates"][0]["checks"]["version"]["status"], "unmet")

    def test_old_song_state_does_not_accept_platform_override(self):
        with self.assertRaisesRegex(spec.InvalidPak, "0.2 song-state dependency"):
            self.fixture(SONG, V1, windowsRawClassId="AABBCCDDEEFF00112233445566778899")

    def test_portable_default_conversion_without_an_override(self):
        dep = self.fixture(LIVE_PARAMS, V2)
        narrow, broad = self.assess("67452301AB89EFCD0011223344556677", dep["authoredVersion"],
                                    context={"platform": "windows", "encoding": "factory-bytes"})
        self.assertEqual(narrow["status"], "met")
        self.assertEqual(broad["identity"]["status"], "met")

    def test_hash_pins_do_not_merge_when_two_stages_share_one_dependency(self):
        import copy

        dependency = self.fixture(LIVE_PARAMS, V1)
        doc = json.loads((self.pak / "tonepak.json").read_text())
        recipe, = doc["recipes"]
        second = copy.deepcopy(recipe["stages"][0])
        second["id"] = "effect-two"
        second["implementation"]["settings"]["moduleSha256"] = "b" * 64
        recipe["stages"].append(second)
        recipe["fingerprint"] = spec.fingerprint(recipe)
        doc["tones"][0]["preferred"] = reference(recipe)
        doc["fingerprint"] = spec.fingerprint(doc)
        candidate = dict(classId=dependency["classId"], version=dependency["authoredVersion"], verified=True,
                         source="factory-class-info", moduleSha256="a" * 64)
        path = self.root / "inventory.json"
        path.write_text(json.dumps({"format": "tonepak-vst3-inventory-draft-1", "entries": [candidate]}))
        rebuilt = spec.validate(doc)
        receipt = spec.select_tone(doc, rebuilt, doc["tones"][0]["id"],
                                   supported=[(LIVE_PARAMS, V1)], plugin_inventories=[path])
        results = receipt["assessments"][0]["dependencies"]["requirements"]
        self.assertEqual([(row["stages"], row["status"]) for row in results],
                         [(["processor"], "met"), (["effect-two"], "unmet")])
        self.assertEqual(receipt["selection"], "none")
        self.assertNotIn("selected", receipt)
