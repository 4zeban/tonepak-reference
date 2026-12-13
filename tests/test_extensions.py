"""Unknown extension preservation, byte integrity, and selected player type checks."""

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

ROOT = Path(__file__).resolve().parent.parent
ORIGINAL = ROOT / "examples/vocal-slapback.tonepak"
RECURATED = ROOT / "examples/vocal-slapback-recurated.tonepak"


def cli(directory, *arguments):
    return subprocess.run([sys.executable, str(ROOT / "tools/validate.py"), str(directory), *arguments], capture_output=True, timeout=10)


def seal(document):
    recipes = {}
    for recipe in document["recipes"]:
        if recipe["kind"] == "adaptation":
            parent = recipes[profile.recipe_key(recipe["base"])]
            recipe["base"] = {key: parent[key] for key in ("id", "revision", "fingerprint")}
        recipe["fingerprint"] = profile.fingerprint(recipe)
        recipes[profile.recipe_key(recipe)] = recipe
    for tone in document["tones"]:
        tone["preferred"]["fingerprint"] = recipes[profile.recipe_key(tone["preferred"])]["fingerprint"]
    for mapping in document.get("resources", []):
        mapping["recipe"]["fingerprint"] = recipes[profile.recipe_key(mapping["recipe"])]["fingerprint"]
    document["fingerprint"] = profile.fingerprint(document)


class ExtensionTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name) / "copy.tonepak"
        shutil.copytree(ORIGINAL, self.directory)
        self.path = self.directory / "tonepak.json"
        self.document = json.loads(self.path.read_text(encoding="utf-8"))

    def write(self):
        self.path.write_text(json.dumps(self.document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    def test_real_copied_recipe_and_preset_have_identical_identities(self):
        profile.Draft202012Validator.check_schema(profile.SCHEMA)
        one, two = profile.load_directory(ORIGINAL), profile.load_directory(RECURATED)
        self.assertNotEqual(one["id"], two["id"])
        self.assertNotEqual(one["resources"][0]["path"], two["resources"][0]["path"])
        self.assertEqual(one["recipes"], two["recipes"])
        self.assertEqual(one.authored_files, two.authored_files)
        self.assertEqual(profile.validate(one), profile.validate(two))
        for directory in (ORIGINAL, RECURATED):
            result = cli(directory)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(b"opaque instructions preserved", result.stdout)
            hashes = cli(directory, "--fingerprints")
            self.assertEqual(hashes.returncode, 0, hashes.stderr)
        self.assertEqual(cli(ORIGINAL, "--fingerprints").stdout.splitlines()[:2], cli(RECURATED, "--fingerprints").stdout.splitlines()[:2])

    def test_relocation_preserves_pak_and_recipe_hashes_and_changed_bytes_fail(self):
        self.document["id"] = "urn:example:pak:temporary-copy"
        seal(self.document);self.write()
        before = cli(self.directory, "--canonical")
        self.assertEqual(before.returncode, 0, before.stderr)
        preset = self.directory / self.document["resources"][0]["path"]
        moved = self.directory / "moved/preset.json"
        moved.parent.mkdir();preset.rename(moved)
        self.document["resources"][0]["path"] = "moved/preset.json";self.write()
        after = cli(self.directory, "--canonical")
        self.assertEqual(after.returncode, 0, after.stderr)
        self.assertEqual(after.stdout, before.stdout)
        moved.write_bytes(moved.read_bytes() + b"\n")
        failed = cli(self.directory)
        self.assertEqual(failed.returncode, 1)
        self.assertIn(b"authored file fingerprint mismatch", failed.stderr)

    def test_generic_reader_does_not_allowlist_type_or_decode_preset(self):
        vocal = self.document["recipes"][0]
        implementation = vocal["stages"][0]["implementation"]
        implementation.update(type="com.independent.unfamiliar", version="edition-two", settings={"unrecognized": {"values": [True, "preserve this", 123]}})
        data = b"\x00opaque preset bytes, not JSON\xff"
        (self.directory / self.document["resources"][0]["path"]).write_bytes(data)
        vocal["files"][0].update(bytes=len(data), fingerprint=profile.file_fingerprint(data))
        seal(self.document);self.write()
        loaded = profile.load_directory(self.directory)
        result = profile.validate(loaded)
        self.assertEqual(result[profile.recipe_key(vocal)]["stages"][0]["implementation"], implementation)
        self.assertIn(data, loaded.authored_files.values())

    def test_malformed_reserved_standard_cannot_use_generic_extension_branch(self):
        for kind, version in (("org.tonepak.gain", "0.1-draft.1"), ("org.tonepak.gain", "unissued"), ("org.tonepak.unissued", "1")):
            with self.subTest(kind=kind, version=version):
                document = copy.deepcopy(self.document)
                implementation = document["recipes"][0]["stages"][0]["implementation"]
                implementation.update(type=kind, version=version)
                with self.assertRaisesRegex(profile.InvalidPak, "schema"):
                    profile.validate_structure(document)

    def test_player_reports_exact_missing_type_without_blocking_independent_recipe(self):
        inventory = ("--supported-type", "org.tonepak.gain", "0.1-draft.1")
        for directory in (ORIGINAL, RECURATED):
            missing = cli(directory, "--check-types", "--tone", "vocal", *inventory)
            self.assertEqual(missing.returncode, 1, missing.stderr)
            receipt = json.loads(missing.stdout)
            requirement = receipt["requirements"][0]
            self.assertEqual((requirement["type"], requirement["version"], requirement["reason"]), ("org.example.vocal-slapback", "1", "unsupported-required-type"))
            self.assertIn(b"UNSUPPORTED TYPE: org.example.vocal-slapback @ 1", missing.stderr)
            independent = cli(directory, "--check-types", "--tone", "dry", *inventory)
            self.assertEqual(independent.returncode, 0, independent.stderr)
            self.assertEqual(json.loads(independent.stdout)["status"], "met")
        wrong_version = cli(ORIGINAL, "--check-types", "--tone", "vocal", "--supported-type", "org.example.vocal-slapback", "2")
        self.assertEqual(wrong_version.returncode, 1)
        unavailable = cli(ORIGINAL, "--check-types", "--tone", "vocal")
        self.assertEqual(unavailable.returncode, 3)
        # Existing --resolve remains external-inventory-only, with no external needs here.
        external = cli(ORIGINAL, "--resolve", "--tone", "vocal")
        self.assertEqual(external.returncode, 0, external.stderr)
        self.assertEqual(json.loads(external.stdout)["scope"], "external-dependency-inventory")

    def test_inherited_unknown_stage_and_common_dependency_keys_are_preserved(self):
        vocal = self.document["recipes"][0]
        external = json.loads((ROOT / "examples/external-cabinet.tonepak/tonepak.json").read_text())["recipes"][0]["dependencies"][0]
        vocal["dependencies"] = [external]
        vocal["stages"][0]["implementation"]["dependencyKeys"] = [external["key"]]
        vocal["stages"].append(copy.deepcopy(self.document["recipes"][1]["stages"][0]))
        adaptation = dict(kind="adaptation", id="urn:example:recipe:quieter-vocal", revision="one", name="Quieter vocal", toners=[], completeness="complete", base={key: vocal[key] for key in ("id", "revision", "fingerprint")}, edits=[dict(op="set-parameter", stageId="dry-gain", parameter="gainMilliDb", value=-3000)])
        self.document["recipes"].append(adaptation);seal(self.document);self.write()
        result = cli(self.directory, "--check-types", "--recipe", adaptation["id"], adaptation["revision"], "--supported-type", "org.tonepak.gain", "0.1-draft.1")
        self.assertEqual(result.returncode, 1)
        receipt = json.loads(result.stdout)
        self.assertEqual([item["status"] for item in receipt["requirements"]], ["unmet", "met"])
        loaded = profile.load_directory(self.directory)
        chain = profile.validate(loaded)[profile.recipe_key(adaptation)]["stages"]
        self.assertEqual(chain[0]["implementation"], vocal["stages"][0]["implementation"])
        self.assertEqual(chain[0]["dependencySources"][0]["key"], external["key"])
        self.assertEqual(chain[0]["dependencySources"][0]["recipe"]["fingerprint"], vocal["fingerprint"])
        self.assertEqual(chain[0]["fileSources"][0]["key"], "slap-preset")
        self.assertEqual(chain[0]["fileSources"][0]["recipe"]["fingerprint"], vocal["fingerprint"])


if __name__ == "__main__":
    unittest.main()
