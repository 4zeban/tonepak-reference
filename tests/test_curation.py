"""Manual tone discovery/selection, exact curation scope and identity isolation."""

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
from test_stage_replacement import ref, seal

ROOT = Path(__file__).resolve().parent.parent
EXAMPLE = ROOT / "examples/manual-alternatives.tonepak"
ORIGINAL = ROOT / "examples/amp-replacement.tonepak"
INVENTORY = ROOT / "examples/amp-replacement-inventories/synthetic-new-amp.json"


class CurationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name) / "copy.tonepak"
        shutil.copytree(EXAMPLE, self.directory)
        self.path = self.directory / "tonepak.json"
        self.document = json.loads(self.path.read_text(encoding="utf-8"))
        self.preferred, self.alternative = self.document["recipes"]

    def write(self, reseal=True):
        if reseal:
            seal(self.document)
            recipes = {profile.recipe_key(recipe): recipe for recipe in self.document["recipes"]}
            for tone in self.document["tones"]:
                for choice in tone.get("alternatives", []):
                    choice["fingerprint"] = recipes[profile.recipe_key(choice)]["fingerprint"]
            self.document["fingerprint"] = profile.fingerprint(self.document)
        self.path.write_text(json.dumps(self.document, indent=2) + "\n", encoding="utf-8")

    def cli(self, *arguments, directory=None):
        return subprocess.run([sys.executable, str(ROOT / "tools/validate.py"), str(directory or self.directory), *arguments], capture_output=True, timeout=10)

    def split_copy(self):
        split = self.directory.parent / "split.tonepak"
        shutil.copytree(self.directory, split)
        (split / "tonepak.json").unlink();(split / "recipes").mkdir()
        paths = []
        for index, recipe in enumerate(self.document["recipes"]):
            path = f"recipes/recipe-{index}.json"
            (split / path).write_text(json.dumps(recipe) + "\n", encoding="utf-8");paths.append(path)
        manifest = {key: value for key, value in self.document.items() if key != "format"}
        manifest.update(layout="tonepak-manifest-draft-1", recipes=paths)
        (split / "manifest.yaml").write_text(profile.yaml.safe_dump(manifest), encoding="utf-8")
        return split

    def test_host_listing_preserves_order_and_exact_choices_in_both_layouts(self):
        edition = copy.deepcopy(self.preferred)
        edition["revision"] = "second-edition"
        edition["fingerprint"] = profile.fingerprint(edition)
        self.document["recipes"].append(edition)
        mapping = copy.deepcopy(self.document["resources"][0])
        mapping["recipe"] = ref(edition)
        self.document["resources"].append(mapping)
        self.document["tones"][0]["alternatives"].append(ref(edition))
        self.write()
        loaded = profile.load_directory(self.directory);profile.validate(loaded)
        expected = profile.list_tones(loaded)
        self.assertFalse(expected["automaticSubstitution"])
        tone = expected["tones"][0]
        self.assertEqual((tone["id"], tone["name"]), ("amp-tone", "Amp Tone"))
        self.assertEqual(tone["preferred"]["name"], self.preferred["name"])
        self.assertEqual(tone["preferred"]["recipe"], ref(self.preferred))
        self.assertEqual([choice["recipe"] for choice in tone["alternatives"]], [ref(self.alternative), ref(edition)])
        split = self.split_copy()
        for directory in (self.directory, split):
            result = self.cli("--list-tones", directory=directory)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout), expected)
        self.assertEqual(self.cli("--canonical").stdout, self.cli("--canonical", directory=split).stdout)
        # Names can collide; explicit ID/revision/fingerprint still identifies choices.
        self.alternative["name"] = self.preferred["name"];self.write()
        result = json.loads(self.cli("--list-tones").stdout)["tones"][0]
        self.assertEqual(result["preferred"]["name"], result["alternatives"][0]["name"])
        self.assertNotEqual(result["preferred"]["recipe"], result["alternatives"][0]["recipe"])
        same_id = result["alternatives"][1]["recipe"]
        self.assertEqual(same_id["id"], result["preferred"]["recipe"]["id"])
        self.assertNotEqual(same_id["revision"], result["preferred"]["recipe"]["revision"])
        before = self.document["fingerprint"]
        self.document["tones"][0]["alternatives"].reverse();self.write()
        reordered = json.loads(self.cli("--list-tones").stdout)["tones"][0]
        self.assertEqual([choice["recipe"] for choice in reordered["alternatives"]], [ref(edition), ref(self.alternative)])
        self.assertNotEqual(self.document["fingerprint"], before)

    def test_selected_alternative_uses_its_requirements_without_fallback(self):
        split = self.split_copy()
        selection = ("--alternative", self.alternative["id"], self.alternative["revision"])
        for directory in (self.directory, split):
            preferred = self.cli("--resolve", "--tone", "amp-tone", "--plugin-inventory", str(INVENTORY), directory=directory)
            alternative = self.cli("--resolve", "--tone", "amp-tone", *selection, "--plugin-inventory", str(INVENTORY), directory=directory)
            direct = self.cli("--resolve", "--recipe", self.alternative["id"], self.alternative["revision"], "--plugin-inventory", str(INVENTORY), directory=directory)
            self.assertEqual(preferred.returncode, 1)
            self.assertEqual(json.loads(preferred.stdout)["recipe"], ref(self.preferred))
            self.assertEqual(json.loads(preferred.stdout)["requirements"][0]["expected"]["classId"], "A" * 32)
            self.assertEqual(alternative.returncode, 0, alternative.stderr)
            self.assertEqual(json.loads(alternative.stdout)["recipe"], ref(self.alternative))
            self.assertEqual(json.loads(alternative.stdout)["requirements"][0]["expected"]["classId"], "B" * 32)
            self.assertEqual(alternative.stdout, direct.stdout)
            inventory = ("--supported-type", "org.tonepak.gain", "0.1-draft.1", "--supported-type", "org.example.amp-b", "1")
            self.assertEqual(self.cli("--check-types", "--tone", "amp-tone", *selection, *inventory, directory=directory).returncode, 0)
            self.assertEqual(self.cli("--check-types", "--tone", "amp-tone", *inventory, directory=directory).returncode, 1)

    def test_curation_changes_pak_only_and_copied_recipes_credits_bytes_stay_identical(self):
        one, two = profile.load_directory(ORIGINAL), profile.load_directory(self.directory)
        self.assertNotEqual(one["id"], two["id"])
        self.assertNotEqual(one["fingerprint"], two["fingerprint"])
        self.assertEqual(one["recipes"], two["recipes"])
        self.assertEqual(one.authored_files, two.authored_files)
        self.assertEqual(profile.validate(one), profile.validate(two))
        original_recipes = copy.deepcopy(self.document["recipes"])
        before = self.document["fingerprint"]
        self.document["curators"] = [{"name": "Another curator"}]
        self.document["revision"] = "second-edition"
        self.document["tones"][0]["alternatives"] = []
        self.write()
        self.assertNotEqual(self.document["fingerprint"], before)
        self.assertEqual(self.document["recipes"], original_recipes)
        # An included base/recipe can still be inspected directly when not offered.
        self.document["tones"][0]["preferred"] = ref(self.alternative);self.write()
        direct = self.cli("--resolve", "--recipe", self.preferred["id"], self.preferred["revision"], "--plugin-inventory", str(INVENTORY))
        self.assertEqual(direct.returncode, 1)
        self.assertEqual(json.loads(direct.stdout)["recipe"], ref(self.preferred))
        unavailable = self.cli("--resolve", "--tone", "amp-tone", "--alternative", self.preferred["id"], self.preferred["revision"])
        self.assertEqual(unavailable.returncode, 2)
        self.assertIn(b"not offered for this tone", unavailable.stderr)

    def test_bad_exact_refs_duplicates_and_cross_tone_choices_fail(self):
        initial = copy.deepcopy(self.document)
        for mode, message in (("preferred-duplicate", b"duplicate recipe choice"), ("duplicate-alternative", b"schema"), ("missing", b"missing exact recipe"), ("fingerprint", b"conflicting recipe fingerprint")):
            with self.subTest(mode=mode):
                self.document = copy.deepcopy(initial)
                tone = self.document["tones"][0]
                if mode == "preferred-duplicate":tone["alternatives"] = [copy.deepcopy(tone["preferred"])]
                elif mode == "duplicate-alternative":tone["alternatives"] *= 2
                elif mode == "missing":tone["alternatives"][0]["id"] = "urn:example:recipe:absent"
                else:tone["alternatives"][0]["fingerprint"] = tone["preferred"]["fingerprint"]
                self.document["fingerprint"] = profile.fingerprint(self.document);self.write(reseal=False)
                result = self.cli("--list-tones")
                self.assertEqual(result.returncode, 1)
                self.assertIn(message, result.stderr)
        self.document = initial
        self.document["tones"].append(dict(id="preferred-only", name="Different offering", preferred=ref(self.preferred)))
        self.write()
        result = self.cli("--resolve", "--tone", "preferred-only", "--alternative", self.alternative["id"], self.alternative["revision"])
        self.assertEqual(result.returncode, 2)
        self.assertIn(b"not offered for this tone", result.stderr)

    def test_manual_choice_needs_tone_and_wrong_revision_is_not_offered(self):
        for arguments in (("--resolve", "--recipe", self.alternative["id"], self.alternative["revision"], "--alternative", self.alternative["id"], self.alternative["revision"]),
                          ("--resolve", "--tone", "amp-tone", "--alternative", self.alternative["id"], "not-offered"),
                          ("--list-tones", "--tone", "amp-tone")):
            with self.subTest(arguments=arguments):
                result = self.cli(*arguments)
                self.assertEqual(result.returncode, 2)
        # Omitted alternatives preserve the old profile and default selection.
        old = profile.load_directory(ORIGINAL);profile.validate(old)
        self.assertEqual(profile.select_recipe(old, tone_id="base"), profile.recipe_key(old["recipes"][0]))
        self.assertEqual(profile.list_tones(old)["tones"][0]["alternatives"], [])


if __name__ == "__main__":
    unittest.main()
