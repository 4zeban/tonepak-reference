"""Curator-order automatic selection from complete declared compatibility only."""

import copy
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tools import validate as profile
from test_stage_replacement import ref, seal

ROOT = Path(__file__).resolve().parent.parent
EXAMPLE = ROOT / "examples/ordered-fallbacks.tonepak"
INVENTORIES = ROOT / "examples/ordered-fallback-inventories"
SUPPORTED = ("--supported-type", "org.example.inventory-amp", "1", "--supported-type", "org.tonepak.gain", "0.1-draft.1")


class FallbackTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name) / "copy.tonepak"
        shutil.copytree(EXAMPLE, self.directory)
        self.path = self.directory / "tonepak.json"
        self.document = json.loads(self.path.read_text(encoding="utf-8"))

    def write(self, reseal=True):
        if reseal:
            seal(self.document)
            recipes = {profile.recipe_key(recipe): recipe for recipe in self.document["recipes"]}
            for tone in self.document["tones"]:
                for choice in tone.get("alternatives", []) + tone.get("fallbacks", []):
                    choice["fingerprint"] = recipes[profile.recipe_key(choice)]["fingerprint"]
            self.document["fingerprint"] = profile.fingerprint(self.document)
        self.path.write_text(json.dumps(self.document, indent=2) + "\n", encoding="utf-8")

    def cli(self, *arguments, directory=None):
        return subprocess.run([sys.executable, str(ROOT / "tools/validate.py"), str(directory or self.directory), *arguments], capture_output=True, timeout=10)

    def auto(self, inventory=None, *, supported=SUPPORTED, directory=None):
        arguments = ["--auto-select", "--tone", "amp-tone", *supported]
        if inventory is not None:
            arguments += ["--plugin-inventory", str(inventory)]
        result = self.cli(*arguments, directory=directory)
        self.assertIn(result.returncode, (0, 1, 3), result.stderr)
        return result, json.loads(result.stdout)

    def custom_inventory(self, versions, verified):
        source = json.loads((INVENTORIES / "synthetic-all-met.json").read_text())
        for item, version, trust in zip(source["entries"], versions, verified):
            item.update(version=version, verified=trust)
        path = self.directory / "synthetic-custom.json"
        path.write_text(json.dumps(source) + "\n")
        return path

    def split_copy(self):
        split = self.directory.parent / "split.tonepak"
        shutil.copytree(self.directory, split)
        (split / "tonepak.json").unlink();(split / "recipes").mkdir()
        paths = []
        for index, recipe in enumerate(self.document["recipes"]):
            path = f"recipes/recipe-{index}.json"
            (split / path).write_text(json.dumps(recipe) + "\n");paths.append(path)
        manifest = {key: value for key, value in self.document.items() if key != "format"}
        manifest.update(layout="tonepak-manifest-draft-1", recipes=paths)
        (split / "manifest.yaml").write_text(profile.yaml.safe_dump(manifest))
        return split

    def test_cli_prefers_met_then_curator_order_for_unknown_or_unmet_in_both_layouts(self):
        split = self.split_copy()
        for directory in (self.directory, split):
            for inventory, selected, statuses, role in (
                ("all-met", 0, ["met"], "preferred"),
                ("fallbacks-met", 1, ["unknown", "met"], "fallback"),
                ("second-met", 2, ["unmet", "unmet", "met"], "fallback"),
            ):
                with self.subTest(directory=directory.name, inventory=inventory):
                    result, receipt = self.auto(INVENTORIES / f"synthetic-{inventory}.json", directory=directory)
                    self.assertEqual(result.returncode, 0)
                    self.assertEqual(receipt["selection"], role)
                    self.assertEqual(receipt["selected"], ref(self.document["recipes"][selected]))
                    self.assertEqual([item["status"] for item in receipt["assessments"]], statuses)
                    self.assertEqual(receipt["manualAlternatives"], [ref(self.document["recipes"][3])])
            offers = json.loads(self.cli("--list-tones", directory=directory).stdout)
            catalog = json.loads(self.cli("--catalog", directory=directory).stdout)
            self.assertTrue(offers["automaticSubstitution"])
            self.assertEqual(offers["tones"], catalog["curation"]["tones"])
            self.assertEqual([item["recipe"] for item in offers["tones"][0]["fallbacks"]], [ref(recipe) for recipe in self.document["recipes"][1:3]])
            self.assertEqual([item["recipe"] for item in offers["tones"][0]["alternatives"]], [ref(self.document["recipes"][3])])
        self.assertEqual(self.cli("--canonical").stdout, self.cli("--canonical", directory=split).stdout)

    def test_order_is_curation_only_and_selection_stops_at_first_known_match(self):
        original = copy.deepcopy(self.document["recipes"])
        old_hash = self.document["fingerprint"]
        self.document["tones"][0]["fallbacks"].reverse()
        self.document["revision"] = "second-edition";self.write()
        result, receipt = self.auto(INVENTORIES / "synthetic-fallbacks-met.json")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(receipt["selected"], ref(original[2]))
        self.assertEqual(self.document["recipes"], original)
        self.assertNotEqual(self.document["fingerprint"], old_hash)
        loaded = profile.load_directory(self.directory);resolved = profile.validate(loaded)
        # Only dependency metadata is consulted, and later offers are not inspected.
        with mock.patch.object(profile, "resolve_dependencies", wraps=profile.resolve_dependencies) as resolve:
            receipt = profile.select_tone(loaded, resolved, "amp-tone", supported=[("org.example.inventory-amp", "1")], plugin_inventories=[str(INVENTORIES / "synthetic-all-met.json")])
        self.assertEqual(resolve.call_count, 1)
        self.assertEqual(receipt["selection"], "preferred")

    def test_unknown_fallback_and_abstract_candidate_are_not_known_compatible(self):
        inventory = self.custom_inventory(["2.0.0", "1.0.0", "1.0.0"], [True, False, True])
        result, receipt = self.auto(inventory)
        self.assertEqual(result.returncode, 0)
        self.assertEqual([item["status"] for item in receipt["assessments"]], ["unmet", "unknown", "met"])
        self.assertEqual(receipt["selected"], ref(self.document["recipes"][2]))
        outline = self.document["recipes"][1]
        outline.update(completeness="outline", stages=[dict(id="amp", name="Abstract amp", dependencyKeys=["amp-plugin"])])
        self.write()
        inventory = self.custom_inventory(["2.0.0", "1.0.0", "1.0.0"], [True, True, True])
        result, receipt = self.auto(inventory)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(receipt["assessments"][1]["dependencies"]["status"], "met")
        self.assertEqual(receipt["assessments"][1]["status"], "unknown")
        self.assertEqual(receipt["selected"], ref(self.document["recipes"][2]))

    def test_partial_or_no_eligible_evidence_never_auto_selects_manual_choice(self):
        for inventory, supported, expected in (
            (INVENTORIES / "synthetic-all-met.json", (), "unknown"),
            (None, SUPPORTED, "unknown"),
            (self.custom_inventory(["2.0.0"] * 3, [True] * 3), SUPPORTED, "unmet"),
        ):
            with self.subTest(inventory=inventory, supported=supported):
                result, receipt = self.auto(inventory, supported=supported)
                self.assertEqual(result.returncode, 3 if expected == "unknown" else 1)
                self.assertEqual(receipt["status"], expected)
                self.assertEqual(receipt["selection"], "none")
                self.assertNotIn("selected", receipt)
                self.assertEqual(len(receipt["assessments"]), 3)
                self.assertTrue(all(item["recipe"] != ref(self.document["recipes"][3]) for item in receipt["assessments"]))
        # The manual-only choice is independently known met, but not an automatic candidate.
        manual = self.document["recipes"][3]
        result = self.cli("--check-types", "--tone", "amp-tone", "--alternative", manual["id"], manual["revision"], *SUPPORTED)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.document["tones"][0].pop("fallbacks");self.write()
        _, receipt = self.auto()
        self.assertEqual(receipt["selection"], "none")
        self.assertEqual(len(receipt["assessments"]), 1)

    def test_fallback_refs_are_exact_and_disjoint_from_preferred_and_manual(self):
        initial = copy.deepcopy(self.document)
        for mode, message in (("preferred", b"duplicate recipe choice"), ("manual", b"duplicate recipe choice"), ("duplicate", b"schema"), ("missing", b"missing exact recipe"), ("hash", b"conflicting recipe fingerprint")):
            with self.subTest(mode=mode):
                self.document = copy.deepcopy(initial);tone = self.document["tones"][0]
                if mode == "preferred":tone["fallbacks"][0] = copy.deepcopy(tone["preferred"])
                elif mode == "manual":tone["fallbacks"][0] = copy.deepcopy(tone["alternatives"][0])
                elif mode == "duplicate":tone["fallbacks"][1] = copy.deepcopy(tone["fallbacks"][0])
                elif mode == "missing":tone["fallbacks"][0]["id"] = "urn:example:recipe:absent"
                else:tone["fallbacks"][0]["fingerprint"] = tone["preferred"]["fingerprint"]
                self.document["fingerprint"] = profile.fingerprint(self.document);self.write(reseal=False)
                result = self.cli("--list-tones")
                self.assertEqual(result.returncode, 1)
                self.assertIn(message, result.stderr)

    def test_existing_explicit_selection_is_unchanged_and_auto_mode_is_distinct(self):
        # A fallback recommendation does not change --resolve's preferred default.
        inventory = str(INVENTORIES / "synthetic-fallbacks-met.json")
        default = self.cli("--resolve", "--tone", "amp-tone", "--plugin-inventory", inventory)
        self.assertEqual(default.returncode, 3)
        self.assertEqual(json.loads(default.stdout)["recipe"], ref(self.document["recipes"][0]))
        fallback = self.document["recipes"][1]
        direct = self.cli("--resolve", "--recipe", fallback["id"], fallback["revision"], "--plugin-inventory", inventory)
        self.assertEqual(direct.returncode, 0, direct.stderr)
        # Fallbacks are distinct from manual alternatives; direct selection can try one.
        wrong_manual = self.cli("--resolve", "--tone", "amp-tone", "--alternative", fallback["id"], fallback["revision"])
        self.assertEqual(wrong_manual.returncode, 2)
        for arguments in (("--auto-select",), ("--auto-select", "--recipe", fallback["id"], fallback["revision"]),
                          ("--auto-select", "--tone", "amp-tone", "--alternative", fallback["id"], fallback["revision"]),
                          ("--auto-select", "--tone", "amp-tone", "--host", "must-not-run")):
            self.assertEqual(self.cli(*arguments).returncode, 2)
        old = profile.load_directory(ROOT / "examples/manual-alternatives.tonepak")
        self.assertFalse(profile.list_tones(old)["automaticSubstitution"])
        self.assertEqual(profile.list_tones(old)["tones"][0]["fallbacks"], [])


if __name__ == "__main__":
    unittest.main()
