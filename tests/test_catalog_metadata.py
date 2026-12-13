"""Authored discovery metadata, exact declaration ownership and independent curation."""

import copy
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tools import validate as profile
from test_stage_replacement import seal

ROOT = Path(__file__).resolve().parent.parent
ORIGINAL = ROOT / "examples/catalog-metadata.tonepak"
RECURATED = ROOT / "examples/catalog-metadata-recurated.tonepak"


class CatalogMetadataTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name) / "copy.tonepak"
        shutil.copytree(ORIGINAL, self.directory)
        self.path = self.directory / "tonepak.json"
        self.document = json.loads(self.path.read_text(encoding="utf-8"))

    def write(self):
        seal(self.document)
        recipes = {profile.recipe_key(recipe): recipe for recipe in self.document["recipes"]}
        for tone in self.document["tones"]:
            for choice in tone.get("alternatives", []):
                choice["fingerprint"] = recipes[profile.recipe_key(choice)]["fingerprint"]
        self.document["fingerprint"] = profile.fingerprint(self.document)
        self.path.write_text(json.dumps(self.document, indent=2) + "\n", encoding="utf-8")

    def cli(self, *arguments, directory=None):
        return subprocess.run([sys.executable, str(ROOT / "tools/validate.py"), str(directory or self.directory), *arguments], capture_output=True, timeout=10)

    def view(self):
        result = self.cli("--catalog")
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_catalog_separates_album_metadata_from_two_curators_track_guidance(self):
        one, two = profile.load_directory(ORIGINAL), profile.load_directory(RECURATED)
        self.assertNotEqual(one["id"], two["id"])
        self.assertNotEqual(one["resources"][0]["path"], two["resources"][0]["path"])
        self.assertEqual(one["recipes"], two["recipes"])
        self.assertEqual(one.authored_files, two.authored_files)
        self.assertEqual(profile.validate(one), profile.validate(two))
        first, second = self.view(), json.loads(self.cli("--catalog", directory=RECURATED).stdout)
        self.assertEqual(first["recipes"], second["recipes"])
        recipe = first["recipes"][0]
        self.assertEqual(recipe["authoredMetadata"]["subject"], {"artist": "The Example Ensemble", "album": "Night Signals"})
        self.assertEqual(recipe["authoredMetadata"]["intendedScope"], ["artist", "album"])
        self.assertNotIn("song", recipe["authoredMetadata"]["subject"])
        self.assertNotIn("recommendation", recipe)
        self.assertEqual(recipe["toners"], [{"name": "Jules"}])
        self.assertEqual(first["curation"]["curators"], [{"name": "Sam"}])
        self.assertEqual(second["curation"]["curators"], [{"name": "Rowan"}])
        self.assertNotEqual(first["curation"]["pak"], second["curation"]["pak"])
        self.assertIn("track three", first["curation"]["tones"][0]["recommendation"])
        self.assertIn("track seven", second["curation"]["tones"][0]["recommendation"])
        self.assertEqual(json.loads(self.cli("--list-tones").stdout)["tones"][0]["recommendation"], first["curation"]["tones"][0]["recommendation"])
        adaptation = first["recipes"][1]
        self.assertEqual(adaptation["toners"], [{"name": "Mira"}])
        self.assertEqual(adaptation["ancestry"], [first["recipes"][0]["recipe"], adaptation["recipe"]])

    def test_terms_are_independent_exact_declarations_and_absence_is_unspecified(self):
        view = self.view()
        base, adaptation, unannotated = view["recipes"]
        declarations = [view["curation"]["redistribution"], base["redistribution"], adaptation["redistribution"], base["authoredFiles"][0]["redistribution"]]
        for owner, source in zip(declarations, [self.document, self.document["recipes"][0], self.document["recipes"][1], self.document["recipes"][0]["files"][0]]):
            self.assertEqual(owner, {"status": "declared", "declaration": source["redistribution"]})
        self.assertEqual(len({json.dumps(item, sort_keys=True) for item in declarations}), 4)
        self.assertEqual(unannotated["redistribution"], {"status": "unspecified"})
        self.assertEqual(unannotated["authoredMetadata"], {})
        # A base declaration must not silently supply missing child/file terms.
        self.document["recipes"][1].pop("redistribution")
        self.document["recipes"][0]["files"][0].pop("redistribution")
        self.document["recipes"][2]["redistribution"] = {"standardId": "CC-BY-4.0"}
        self.write();view = self.view()
        self.assertEqual(view["recipes"][1]["redistribution"], {"status": "unspecified"})
        self.assertEqual(view["recipes"][0]["authoredFiles"][0]["redistribution"], {"status": "unspecified"})
        self.assertEqual(view["recipes"][2]["redistribution"], {"status": "declared", "declaration": {"standardId": "CC-BY-4.0"}})

    def test_informational_metadata_generalizes_inputs_without_processing_inference(self):
        dry = self.document["recipes"][2]
        before = profile.validate(profile.load_directory(self.directory))[profile.recipe_key(dry)]
        for guidance in ("Bridge pickup at full volume.", "Close-miked lead vocal.", "Bowed double bass; retain the player's dynamics."):
            with self.subTest(guidance=guidance):
                dry.update(subject={"description": "An association without an artist or song classification"}, intendedScope=["album", "personal-rehearsal"], inputGuidance=guidance)
                self.write()
                loaded = profile.load_directory(self.directory)
                after = profile.validate(loaded)[profile.recipe_key(dry)]
                self.assertEqual(after, before)
                metadata = self.view()["recipes"][2]["authoredMetadata"]
                self.assertEqual(metadata["inputGuidance"], guidance)
                self.assertEqual(metadata["intendedScope"], ["album", "personal-rehearsal"])
                self.assertNotIn("artist", metadata["subject"])
        # The same optional fields are accepted on an outline without completing it.
        outline = profile.load_directory(ROOT / "examples/minimal.tonepak")
        recipe = outline["recipes"][0]
        recipe.update(subject={"song": "An association only"}, inputGuidance="Unclassified acoustic source.", redistribution={"standardId": "CC-BY-4.0"})
        recipe["fingerprint"] = profile.fingerprint(recipe)
        outline["fingerprint"] = profile.fingerprint(outline)
        view = profile.catalog_view(outline, profile.validate(outline))["recipes"][0]
        self.assertEqual(view["completeness"], "outline")
        self.assertNotIn("intendedScope", view["authoredMetadata"])

    def test_metadata_and_curator_edits_have_separate_hash_ownership(self):
        original_recipes = copy.deepcopy(self.document["recipes"])
        before = self.document["fingerprint"]
        self.document["tones"][0]["recommendation"] = "A curator's different track suggestion."
        self.document["redistribution"] = {"terms": "A different illustrative collection-only declaration."}
        self.document["revision"] = "second-edition"
        self.write()
        self.assertNotEqual(self.document["fingerprint"], before)
        self.assertEqual(self.document["recipes"], original_recipes)
        self.assertEqual(self.cli().returncode, 0)
        self.document["recipes"][0]["intendedScope"].append("artist-live-set")
        self.path.write_text(json.dumps(self.document) + "\n")
        result = self.cli("--catalog")
        self.assertEqual(result.returncode, 1)
        self.assertIn(b"recipe fingerprint mismatch", result.stderr)
        self.assertNotEqual(profile.fingerprint(self.document["recipes"][0]), original_recipes[0]["fingerprint"])

    def test_bounded_metadata_and_unambiguous_terms_are_enforced(self):
        initial = copy.deepcopy(self.document)
        cases = [("subject", {}), ("subject", {"rating": 5}), ("intendedScope", ["album", "album"]),
                 ("intendedScope", ["scope-" + str(index) for index in range(17)]),
                 ("inputGuidance", {"requiredDevice": "invented"}), ("inputGuidance", "x" * 2001),
                 ("redistribution", {}), ("redistribution", {"standardId": "CC-BY-4.0", "terms": "Also supplied"}),
                 ("redistribution", {"standardId": "not a single identifier"}), ("redistribution", {"terms": "x" * 8001})]
        for field, value in cases:
            with self.subTest(field=field, value=str(value)[:60]):
                self.document = copy.deepcopy(initial)
                self.document["recipes"][0][field] = value
                with self.assertRaisesRegex(profile.InvalidPak, "schema"):
                    profile.validate_structure(self.document)

    def test_absent_fields_preserve_old_profile_fingerprints_and_unspecified_terms(self):
        old = profile.load_directory(ROOT / "examples/preset-gain.tonepak")
        view = profile.catalog_view(old, profile.validate(old))
        self.assertEqual(old["fingerprint"], "sha256:43652b78eb3d43599dea13b3b8bed859abc25ea5b47c485a6ac579a77f0e8eae")
        self.assertEqual(view["curation"]["redistribution"], {"status": "unspecified"})
        for recipe in view["recipes"]:
            self.assertEqual(recipe["authoredMetadata"], {})
            self.assertEqual(recipe["redistribution"], {"status": "unspecified"})
            for authored in recipe["authoredFiles"]:
                self.assertEqual(authored["redistribution"], {"status": "unspecified"})


if __name__ == "__main__":
    unittest.main()
