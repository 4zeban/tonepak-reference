"""Real CLI equivalence and hostile intake for the second storage layout."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tools import validate as profile

ROOT = Path(__file__).resolve().parent.parent
SINGLE = ROOT / "examples/night-signal.tonepak"
SPLIT = ROOT / "examples/night-signal-split.tonepak"


def cli(directory, *options):
    return subprocess.run(
        [sys.executable, str(ROOT / "tools/validate.py"), str(directory), *options],
        capture_output=True, timeout=10,
    )


class SplitLayoutTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name) / "pak"
        shutil.copytree(SPLIT, self.directory)
        self.manifest_path = self.directory / "manifest.yaml"
        self.manifest = yaml.safe_load(self.manifest_path.read_text(encoding="utf-8"))

    def write_manifest(self):
        self.manifest_path.write_text(yaml.safe_dump(self.manifest, allow_unicode=True, sort_keys=False), encoding="utf-8")

    def reject(self, message):
        result = cli(self.directory)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(message.encode(), result.stderr)
        self.assertNotIn(b"Traceback", result.stderr)

    def test_all_schemas_and_cli_logical_bytes_fingerprints_and_results_match(self):
        for schema in (profile.SCHEMA, profile.MANIFEST_SCHEMA, profile.RECIPE_SCHEMA):
            profile.Draft202012Validator.check_schema(schema)
        single = profile.load_directory(SINGLE)
        split = profile.load_directory(SPLIT)
        self.assertEqual(single, split)
        self.assertEqual(profile.validate(single), profile.validate(split))
        for options in ((), ("--fingerprints",), ("--canonical",)):
            with self.subTest(options=options):
                one, two = cli(SINGLE, *options), cli(SPLIT, *options)
                self.assertEqual(one.returncode, 0, one.stderr)
                self.assertEqual(two.returncode, 0, two.stderr)
                self.assertEqual(one.stdout, two.stdout)
                if options == ("--canonical",):
                    self.assertEqual(one.stdout, profile.canonical_bytes(single))

    def test_recipe_rename_and_unindexed_file_do_not_change_logical_identity(self):
        renamed = "recipes/renamed-base.json"
        (self.directory / self.manifest["recipes"][0]).rename(self.directory / renamed)
        self.manifest["recipes"][0] = renamed
        self.write_manifest()
        (self.directory / "ignored.json").write_text("not valid JSON", encoding="utf-8")
        result = cli(self.directory, "--canonical")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, cli(SINGLE, "--canonical").stdout)

    def test_changed_recipe_bytes_fail_hash_and_reference_file_cannot_fetch(self):
        path = self.directory / self.manifest["recipes"][1]
        recipe = json.loads(path.read_text())
        recipe["edits"][0]["value"] = -4500
        path.write_text(json.dumps(recipe), encoding="utf-8")
        self.reject("recipe fingerprint mismatch")
        path.write_text('{"$ref":"https://example.invalid/remote.json"}', encoding="utf-8")
        self.reject("schema at")

    def test_missing_base_and_conflicting_tone_are_common_semantic_errors(self):
        self.manifest["recipes"] = self.manifest["recipes"][1:]
        self.manifest["tones"] = self.manifest["tones"][1:]
        self.write_manifest()
        self.manifest["fingerprint"] = profile.fingerprint(profile.load_directory(self.directory))
        self.write_manifest()
        self.reject("missing exact recipe")
        self.manifest = yaml.safe_load((SPLIT / "manifest.yaml").read_text())
        self.manifest["tones"][0]["preferred"]["fingerprint"] = self.manifest["tones"][1]["preferred"]["fingerprint"]
        self.write_manifest()
        self.manifest["fingerprint"] = profile.fingerprint(profile.load_directory(self.directory))
        self.write_manifest()
        self.reject("conflicting recipe fingerprint")

    def test_unsafe_duplicate_and_ambiguous_path_spellings(self):
        bad_paths = ["../outside.json", "/outside.json", "recipes/../album-level.json", "recipes/./album-level.json", "recipes//album-level.json", "recipes\\album-level.json", "C:/album-level.json", "recipes/%61lbum-level.json", "Recipes/album-level.json", "recipes/album-level.json\n"]
        for path in bad_paths:
            with self.subTest(path=path):
                self.manifest["recipes"][0] = path
                self.write_manifest()
                self.reject("schema at" if not path.endswith("\n") else "unsafe recipe path")
        self.manifest["recipes"] = ["recipes/chorus-level.json"] * 2
        self.write_manifest()
        self.reject("schema at")

    def test_symlink_leaf_parent_and_hardlink_alias_are_rejected(self):
        path = self.directory / self.manifest["recipes"][0]
        path.unlink()
        path.symlink_to(SPLIT / self.manifest["recipes"][0])
        self.reject("symlink")
        path.unlink()
        shutil.copyfile(SPLIT / self.manifest["recipes"][0], path)
        path.parent.rename(self.directory / "actual-recipes")
        (self.directory / "recipes").symlink_to("actual-recipes", target_is_directory=True)
        self.reject("symlink")
        (self.directory / "recipes").unlink()
        (self.directory / "actual-recipes").rename(self.directory / "recipes")
        alias = self.directory / "recipes/alias.json"
        os.link(path, alias)
        self.manifest["recipes"].append("recipes/alias.json")
        self.write_manifest()
        self.reject("duplicate physical file alias")

    def test_missing_nonregular_and_oversized_recipe_files(self):
        path = self.directory / self.manifest["recipes"][0]
        path.unlink()
        self.reject("unreadable path")
        os.mkfifo(path)
        self.reject("must be regular")
        path.unlink()
        path.write_bytes(b" " * (profile.MAX_BYTES + 1))
        self.reject("exceeds 1 MiB")

    def test_aggregate_input_budget(self):
        recipe = (SPLIT / "recipes/album-level.json").read_bytes()
        self.manifest["recipes"] = []
        for index in range(9):
            relative = f"recipes/large-{index}.json"
            (self.directory / relative).write_bytes(recipe + b" " * (profile.MAX_BYTES - len(recipe)))
            self.manifest["recipes"].append(relative)
        self.write_manifest()
        self.reject("exceeds 8 MiB")

    def test_ambiguous_entry_points_unknown_layout_and_manifest_symlink(self):
        (self.directory / "tonepak.json").write_text("{}", encoding="utf-8")
        self.reject("ambiguous layout")
        (self.directory / "tonepak.json").unlink()
        self.manifest["layout"] = "unknown"
        self.write_manifest()
        self.reject("unsupported layout")
        self.manifest_path.unlink()
        self.manifest_path.symlink_to(SPLIT / "manifest.yaml")
        self.reject("symlink")

    def test_yaml_aliases_merges_tags_duplicate_and_nonstring_keys(self):
        invalid = [
            ("a: &name value\nb: *name\n", "anchors and aliases"),
            ("a: *absent\n", "anchors and aliases"),
            ("<<: {}\n", "merges are prohibited"),
            ("a: !!str value\n", "explicit YAML tags"),
            ("a: !custom value\n", "explicit YAML tags"),
            ("a: 1\na: 2\n", "duplicate JSON key"),
            ("1: value\n", "keys must be strings"),
            ("a: 1.5\n", "unsupported YAML scalar"),
            ("a: 01\n", "unsupported YAML scalar"),
            ("a: yes\n", "unsupported YAML scalar"),
            ("a: null\n", "unsupported YAML scalar"),
            ("a: 2026-11-12\n", "unsupported YAML scalar"),
            ("%YAML 1.1\n---\na: text\n", "directives are prohibited"),
            ("a: text\n---\na: other\n", "single document"),
            ("a: " + "[" * 33 + "text" + "]" * 33, "nesting exceeds"),
        ]
        for text, message in invalid:
            with self.subTest(text=text):
                self.manifest_path.write_text(text, encoding="utf-8")
                self.reject(message)

    def test_yaml_quoted_labels_and_explicit_types(self):
        self.manifest["revision"] = "1"
        self.write_manifest()
        parsed = profile.parse_yaml(self.manifest_path.read_bytes())
        self.assertEqual(parsed["revision"], "1")
        self.manifest_path.write_text(self.manifest_path.read_text().replace("revision: '1'", "revision: 1"), encoding="utf-8")
        self.reject("schema at revision")

    def test_portable_intake_reads_both_layouts_and_rejects_links(self):
        with mock.patch.object(profile, "POSIX_INTAKE", False):
            one = profile.load_directory(SINGLE)
            two = profile.load_directory(self.directory)
            self.assertEqual(one, two)
            self.assertEqual(profile.validate(one), profile.validate(two))
            path = self.directory / self.manifest["recipes"][0]
            path.unlink()
            path.symlink_to(SPLIT / self.manifest["recipes"][0])
            with self.assertRaisesRegex(profile.InvalidPak, "symlink/reparse"):
                profile.load_directory(self.directory)
            path.unlink()
            shutil.copyfile(SPLIT / self.manifest["recipes"][0], path)
            path.parent.rename(self.directory / "actual-recipes")
            (self.directory / "recipes").symlink_to("actual-recipes", target_is_directory=True)
            with self.assertRaisesRegex(profile.InvalidPak, "symlink/reparse"):
                profile.load_directory(self.directory)

    def test_portable_intake_rejects_reparse_point_even_without_symlink_bits(self):
        # Exercise Windows junction/reparse classification on this local platform.
        class ReparseInfo:
            st_mode = 0o040755
            st_file_attributes = 0x400

        actual = Path.lstat
        reparse_path = (self.directory / "recipes").resolve()

        def lstat(path, *args, **kwargs):
            if path == reparse_path:
                return ReparseInfo()
            return actual(path, *args, **kwargs)

        with mock.patch.object(profile, "POSIX_INTAKE", False), mock.patch.object(Path, "lstat", lstat):
            with self.assertRaisesRegex(profile.InvalidPak, "symlink/reparse point"):
                profile.load_directory(self.directory)


if __name__ == "__main__":
    unittest.main()
