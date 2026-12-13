"""Selected VST3 class/version matching, using synthetic metadata."""

import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tools import external_ir, validate as profile, vst3

ROOT = Path(__file__).resolve().parent.parent
EXAMPLE = ROOT / "examples/vst3-dependencies.tonepak"
CID = "0123456789ABCDEF0011223344556677"
OTHER = "ABCDEF019182FAEB476E6175476E7374"


def cli(tone, *arguments):
    return subprocess.run([sys.executable, str(ROOT / "tools/validate.py"), str(EXAMPLE), "--resolve", "--tone", tone, *map(str, arguments)], capture_output=True, timeout=10)


class Vst3Tests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name)
        self.module = self.directory / "moduleinfo.json"
        self.inventory = self.directory / "inventory.json"
        self.document = {"Name": "Example Processor", "Version": "WRONG MODULE VERSION", "Classes": [
            {"CID": CID, "Category": "Audio Module Class", "Name": "Not an identity", "Version": "2.1.0"},
            {"CID": OTHER, "Category": "Audio Module Class", "Name": "Another class", "Version": "1.0"}]}
        self.write()

    def write(self):
        self.module.write_text(json.dumps(self.document), encoding="utf-8")

    def receipt(self, tone="exact", *arguments):
        result = cli(tone, *arguments)
        self.assertNotIn(b"Traceback", result.stderr)
        return result.returncode, json.loads(result.stdout)

    def test_exact_incompatible_and_explicitly_accepted_versions(self):
        profile.Draft202012Validator.check_schema(vst3.SCHEMA)
        for tone, code, reason in (("exact", 0, "exact-plugin-version"), ("incompatible", 1, "incompatible-plugin-version"), ("compatible", 0, "explicitly-compatible-plugin-version")):
            with self.subTest(tone=tone):
                actual, receipt = self.receipt(tone, "--vst3-moduleinfo", self.module)
                self.assertEqual(actual, code)
                self.assertEqual(receipt["requirements"][0]["reason"], reason)
                self.assertEqual(receipt["recipeCompleteness"], "outline")
        # An authored exact version wins over a compatible match from an earlier source.
        dependency = {"classId": CID, "authoredVersion": "2.0.0", "acceptedVersions": ["2.1.0"]}
        sources = vst3.inspect_metadata([self.module])
        exact = copy.deepcopy(sources[0]); exact["classes"][0]["version"] = "2.0.0"
        self.assertEqual(vst3.match_plugin(dependency, sources + [exact])["reason"], "exact-plugin-version")

    def test_missing_identity_mismatch_and_unsearched_are_distinct(self):
        code, receipt = self.receipt("exact", "--vst3-moduleinfo", self.directory / "missing.json")
        self.assertEqual(code, 1)
        self.assertEqual(receipt["requirements"][0]["reason"], "missing-from-supplied-plugin-inventory")
        self.document["Classes"] = [{"CID": OTHER, "Category": "Audio Module Class"}]
        self.write()
        code, receipt = self.receipt("exact", "--vst3-moduleinfo", self.module)
        self.assertEqual(code, 1)
        self.assertEqual(receipt["requirements"][0]["reason"], "plugin-identity-mismatch")
        code, receipt = self.receipt()
        self.assertEqual(code, 3)
        self.assertEqual(receipt["requirements"][0]["reason"], "no-plugin-inventory-supplied")

    def test_version_must_belong_to_the_selected_audio_class_without_fallback(self):
        self.document["Classes"][0]["Version"] = "1.0"
        self.document["Classes"][1]["Version"] = "2.1.0"
        self.document["Version"] = "2.1.0"
        self.write()
        code, receipt = self.receipt("exact", "--vst3-moduleinfo", self.module)
        self.assertEqual(code, 1)
        self.assertEqual(receipt["requirements"][0]["reason"], "incompatible-plugin-version")
        del self.document["Classes"][0]["Version"]
        self.write()
        code, receipt = self.receipt("exact", "--vst3-moduleinfo", self.module)
        self.assertEqual(code, 3)
        self.assertEqual(receipt["requirements"][0]["reason"], "unverified-plugin-metadata")
        self.document["Classes"][0]["Version"] = "2.1.0 "
        self.write()
        self.assertEqual(self.receipt("exact", "--vst3-moduleinfo", self.module)[0], 1)

    def test_unverified_inventory_and_ambiguous_metadata_are_unknown(self):
        inventory = {"format": "tonepak-vst3-inventory-draft-1", "entries": [{"classId": CID, "version": "2.1.0", "verified": False, "source": "factory-class-info"}]}
        self.inventory.write_text(json.dumps(inventory), encoding="utf-8")
        self.assertEqual(self.receipt("exact", "--plugin-inventory", self.inventory)[0], 3)
        inventory["entries"][0]["verified"] = True
        self.inventory.write_text(json.dumps(inventory), encoding="utf-8")
        self.assertEqual(self.receipt("exact", "--plugin-inventory", self.inventory)[0], 0)
        self.document["Classes"].append(copy.deepcopy(self.document["Classes"][0]))
        self.write()
        self.assertEqual(self.receipt("exact", "--vst3-moduleinfo", self.module)[0], 3)

    def test_trailing_comma_metadata_is_safe_and_controller_versions_do_not_match(self):
        text = json.dumps(self.document).replace('"1.0"}', '"1.0",}').replace(']}', '],}')
        self.module.write_text(text, encoding="utf-8")
        self.assertEqual(self.receipt("exact", "--vst3-moduleinfo", self.module)[0], 0)
        self.document["Classes"][0]["Category"] = "Component Controller Class"
        self.write()
        code, receipt = self.receipt("exact", "--vst3-moduleinfo", self.module)
        self.assertEqual(code, 1)
        self.assertEqual(receipt["requirements"][0]["reason"], "plugin-identity-mismatch")
        self.assertEqual(vst3.remove_trailing_commas('{"text":"literal,}",}'), '{"text":"literal,}"}')
        self.module.write_text('{"Classes":[],"Classes":[]}', encoding="utf-8")
        self.assertEqual(self.receipt("exact", "--vst3-moduleinfo", self.module)[0], 3)

    def test_ordinary_validation_and_unrelated_selection_never_read_plugin_metadata(self):
        for arguments in ((), ("--canonical",)):
            result = subprocess.run([sys.executable, str(ROOT / "tools/validate.py"), str(EXAMPLE), *arguments], capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
        document = profile.load_directory(ROOT / "examples/night-signal.tonepak")
        with mock.patch.object(external_ir, "inspect_metadata", side_effect=AssertionError("unselected plugin metadata read")):
            receipt = external_ir.resolve_dependencies(document, profile.validate(document), profile.recipe_key(document["recipes"][0]), moduleinfo=[self.module])
        self.assertEqual(receipt["status"], "met")
        self.assertEqual(receipt["requirements"], [])


if __name__ == "__main__":
    unittest.main()
