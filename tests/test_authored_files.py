"""Focused authored-byte exchange, relocation, restoration, and rejection checks."""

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

ROOT = Path(__file__).resolve().parent.parent
ORIGINAL = ROOT / "examples/preset-gain.tonepak"
RECURATED = ROOT / "examples/preset-gain-recurated.tonepak"


def reference(recipe):
    return {key: recipe[key] for key in ("id", "revision", "fingerprint")}


def cli(directory, *options):
    return subprocess.run(
        [sys.executable, str(ROOT / "tools/validate.py"), str(directory), *options],
        capture_output=True, timeout=10,
    )


class AuthoredFileTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name) / "pak"
        shutil.copytree(ORIGINAL, self.directory)
        self.path = self.directory / "tonepak.json"
        self.document = json.loads(self.path.read_text(encoding="utf-8"))
        self.preset_path = self.directory / self.document["resources"][0]["path"]
        self.preset_bytes = self.preset_path.read_bytes()

    def write(self):
        self.path.write_text(json.dumps(self.document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    def seal(self):
        base, child = self.document["recipes"][:2]
        base["fingerprint"] = profile.fingerprint(base)
        child["base"] = reference(base)
        child["fingerprint"] = profile.fingerprint(child)
        self.document["tones"][0]["preferred"] = reference(child)
        self.document["resources"][0]["recipe"] = reference(base)
        self.document["fingerprint"] = profile.fingerprint(self.document)

    def reject(self, message):
        result = cli(self.directory)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(message.encode(), result.stderr)
        self.assertNotIn(b"Traceback", result.stderr)

    def test_original_and_recurated_preserve_recipes_bytes_and_effective_settings(self):
        profile.Draft202012Validator.check_schema(profile.PRESET_SCHEMA)
        original, recurated = profile.load_directory(ORIGINAL), profile.load_directory(RECURATED)
        self.assertNotEqual(original["id"], recurated["id"])
        self.assertNotEqual(original["fingerprint"], recurated["fingerprint"])
        self.assertEqual(original["recipes"], recurated["recipes"])
        self.assertNotEqual(original["resources"][0]["path"], recurated["resources"][0]["path"])
        self.assertEqual(original.authored_files, recurated.authored_files)
        for document in (original, recurated):
            chains = profile.validate(document)
            base, child = document["recipes"]
            self.assertEqual(chains[profile.recipe_key(base)]["stages"][0]["implementation"]["settings"]["gainMilliDb"], -6000)
            inherited = chains[profile.recipe_key(child)]["stages"][0]
            self.assertEqual(inherited["implementation"]["settings"]["gainMilliDb"], -3000)
            self.assertEqual(inherited["presetSource"], {"recipe": reference(base), "key": "input-preset"})
            self.assertEqual(len(document["tones"]), 1)  # Base remains included and unoffered.
        results = [cli(directory, "--fingerprints") for directory in (ORIGINAL, RECURATED)]
        self.assertTrue(all(result.returncode == 0 for result in results))
        self.assertEqual(results[0].stdout.splitlines()[:2], results[1].stdout.splitlines()[:2])
        for directory in (ORIGINAL, RECURATED):
            result = cli(directory)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(b"gainMilliDb=-6000", result.stdout)
            self.assertIn(b"gainMilliDb=-3000", result.stdout)
            logical = json.loads(cli(directory, "--canonical").stdout)
            self.assertNotIn("resources", logical)
            self.assertIn("files", logical["recipes"][0])
        with mock.patch.object(profile, "POSIX_INTAKE", False):
            self.assertEqual(profile.validate(profile.load_directory(ORIGINAL)), profile.validate(profile.load_directory(RECURATED)))

    def test_copy_to_another_pak_then_move_preset_keeps_recipe_and_pak_fingerprints(self):
        original_recipe_fingerprints = [recipe["fingerprint"] for recipe in self.document["recipes"]]
        self.document["id"] = "urn:example:pak:copy-check"
        self.document["curators"] = [{"name": "Another Curator"}]
        self.document["fingerprint"] = profile.fingerprint(self.document)
        self.write()
        before = cli(self.directory, "--canonical")
        self.assertEqual(before.returncode, 0, before.stderr)
        pak_fingerprint = self.document["fingerprint"]
        relocated = self.directory / "moved/preset.json"
        relocated.parent.mkdir()
        self.preset_path.rename(relocated)
        self.document["resources"][0]["path"] = "moved/preset.json"
        self.write()  # Physical relocation requires no logical revision or rehash.
        after = cli(self.directory, "--canonical")
        self.assertEqual(after.returncode, 0, after.stderr)
        self.assertEqual(after.stdout, before.stdout)
        loaded = profile.load_directory(self.directory)
        self.assertEqual(profile.fingerprint(loaded), pak_fingerprint)
        self.assertEqual([profile.fingerprint(recipe) for recipe in loaded["recipes"]], original_recipe_fingerprints)

    def test_modified_bytes_missing_mapping_and_missing_file_are_rejected(self):
        self.preset_path.write_bytes(self.preset_bytes + b"\n")
        self.reject("authored file fingerprint mismatch")
        self.preset_path.write_bytes(self.preset_bytes)
        saved = self.document.pop("resources")
        self.write()
        self.reject("missing resource mapping")
        self.document["resources"] = saved
        self.write()
        self.preset_path.unlink()
        self.reject("unreadable path")

    def test_exact_bytes_alone_do_not_establish_valid_preset_settings(self):
        for preset in ({"format": "unknown", "gainMilliDb": -6000}, {"format": "tonepak-gain-preset-draft-1", "gainMilliDb": 25000}):
            with self.subTest(preset=preset):
                data = json.dumps(preset).encode("utf-8")
                self.preset_path.write_bytes(data)
                self.document["recipes"][0]["files"][0]["fingerprint"] = profile.file_fingerprint(data)
                self.seal()
                self.write()
                self.reject("schema at")

    def test_shared_storage_scoped_keys_and_state_before_overrides(self):
        base = self.document["recipes"][0]
        shared = copy.deepcopy(base)
        shared["id"] = "urn:example:recipe:shared-preset"
        shared["stages"][0]["implementation"]["settings"]["gainMilliDb"] = -4500
        shared["fingerprint"] = profile.fingerprint(shared)
        self.document["recipes"].append(shared)
        self.document["resources"].append({"recipe": reference(shared), "key": "input-preset", "path": self.document["resources"][0]["path"]})
        different = copy.deepcopy(base)
        different["id"] = "urn:example:recipe:different-preset"
        data = self.preset_bytes.replace(b"-6000", b"-9000")
        different["files"][0]["fingerprint"] = profile.file_fingerprint(data)
        different["fingerprint"] = profile.fingerprint(different)
        (self.directory / "presets/different.json").write_bytes(data)
        self.document["recipes"].append(different)
        self.document["resources"].append({"recipe": reference(different), "key": "input-preset", "path": "presets/different.json"})
        self.document["fingerprint"] = profile.fingerprint(self.document)
        self.write()
        result = cli(self.directory)
        self.assertEqual(result.returncode, 0, result.stderr)
        chains = profile.validate(profile.load_directory(self.directory))
        for recipe, expected in ((base, -6000), (shared, -4500), (different, -9000)):
            self.assertEqual(chains[profile.recipe_key(recipe)]["stages"][0]["implementation"]["settings"]["gainMilliDb"], expected)

    def test_mapping_references_keys_and_uniqueness_are_exact(self):
        original = copy.deepcopy(self.document)
        for mutation, message in (("reference", "exact included recipe"), ("key", "undeclared key"), ("duplicate", "duplicate resource mapping"), ("declaration", "duplicate recipe-local file key")):
            with self.subTest(mutation=mutation):
                self.document = copy.deepcopy(original)
                mapping = self.document["resources"][0]
                if mutation == "reference":
                    mapping["recipe"] = reference(self.document["recipes"][1])
                    mapping["recipe"]["fingerprint"] = self.document["recipes"][0]["fingerprint"]
                elif mutation == "key":
                    mapping["key"] = "absent"
                elif mutation == "duplicate":
                    self.document["resources"].append(copy.deepcopy(mapping))
                else:
                    self.document["recipes"][0]["files"].append(copy.deepcopy(self.document["recipes"][0]["files"][0]))
                self.write()
                self.reject(message)

    def test_resource_intake_reuses_safe_paths_and_rejects_links(self):
        self.document["resources"][0]["path"] = "../outside.json"
        self.write()
        self.reject("schema at")
        self.document["resources"][0]["path"] = "presets/studio-gain.json"
        self.write()
        self.preset_path.unlink()
        self.preset_path.symlink_to(ORIGINAL / "presets/studio-gain.json")
        self.reject("symlink")
        with mock.patch.object(profile, "POSIX_INTAKE", False):
            with self.assertRaisesRegex(profile.InvalidPak, "symlink/reparse"):
                profile.load_directory(self.directory)

    def test_plain_manifest_data_needs_explicit_authored_bytes(self):
        loaded = profile.load_directory(ORIGINAL)
        plain = dict(loaded)
        with self.assertRaisesRegex(profile.InvalidPak, "authored bytes unavailable"):
            profile.validate(plain)
        self.assertEqual(profile.validate(loaded), profile.validate(plain, authored_files=loaded.authored_files))


if __name__ == "__main__":
    unittest.main()
