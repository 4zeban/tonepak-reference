import json
from pathlib import Path
import tempfile
import unittest

import yaml

from tools import validate as profile
from tools.pack import pack_directory
from tools.unpack import unpack_archive


EXAMPLE = Path(__file__).resolve().parents[1] / "examples/synthetic-bundled-nam.tonepak"


class BundledNamTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.source = root / "source"
        self.repacked = root / "repacked.tonepak"
        unpack_archive(EXAMPLE, self.source)
        self.manifest = self.source / "tonepak.json"
        self.document = json.loads(self.manifest.read_text(encoding="utf-8"))

    def test_archive_resolves_both_models_and_retains_notice(self):
        document = profile.load_pak(EXAMPLE)
        reconstructed = profile.validate(document)
        for recipe in document["recipes"]:
            receipt = profile.resolve_dependencies(document, reconstructed, profile.recipe_key(recipe))
            self.assertEqual(receipt["status"], "met")
            requirement, = receipt["requirements"]
            self.assertEqual(requirement["reason"], "matched-bundled-nam")
            self.assertEqual(requirement["source"], "pak")
        original = profile.load_intake(profile.ZipIntake(EXAMPLE), capture_indexed=True)
        notice = original.indexed_files["licenses/synthetic-fixture.txt"]
        self.assertIn(b"Synthetic fixture created for Tonepak packaging tests", notice)
        self.assertIn(b"Apache-2.0", notice)
        self.assertIn((EXAMPLE.parents[1] / "LICENSE").read_bytes(), notice)
        self.assertEqual(original["revision"], "apache-license-edition")
        pack_directory(self.source, self.repacked)
        repacked = profile.load_intake(profile.ZipIntake(self.repacked), capture_indexed=True)
        self.assertEqual(repacked.indexed_files, original.indexed_files)

    def test_split_layout_keeps_logical_fingerprint_and_assets(self):
        document = self.document
        manifest = {key: value for key, value in document.items() if key not in {"format", "recipes"}}
        manifest.update(layout="tonepak-manifest-draft-1", recipes=[])
        (self.source / "recipes").mkdir()
        for index, recipe in enumerate(document["recipes"]):
            path = f"recipes/rig-{index}.json"
            manifest["recipes"].append(path)
            (self.source / path).write_text(json.dumps(recipe), encoding="utf-8")
        (self.source / "manifest.yaml").write_text(yaml.safe_dump(manifest), encoding="utf-8")
        self.manifest.unlink()
        pack_directory(self.source, self.repacked)
        split = profile.load_pak(self.repacked)
        self.assertEqual(split, document)
        self.assertEqual(split.bundled_files, profile.load_pak(EXAMPLE).bundled_files)

    def test_rejects_changed_model_and_missing_notice(self):
        model = self.source / self.document["bundledNam"][0]["path"]
        data = model.read_bytes()
        model.write_bytes(b"[" + data[1:])
        with self.assertRaisesRegex(ValueError, "bundled NAM file fingerprint or length mismatch"):
            profile.validate(profile.load_pak(self.source))
        model.write_bytes(data)
        (self.source / "licenses/synthetic-fixture.txt").unlink()
        with self.assertRaisesRegex((ValueError, OSError), "synthetic-fixture.txt"):
            profile.load_pak(self.source)

    def test_rejects_nonportable_paths_and_unbound_identities(self):
        for field, value, error in (
            ("path", "models/aux.nam", "unsafe bundled NAM path"),
            ("bytes", 1, "must uniquely match an included exact NAM dependency"),
        ):
            with self.subTest(field=field):
                document = json.loads(self.manifest.read_text(encoding="utf-8"))
                document["bundledNam"][0][field] = value
                document["fingerprint"] = profile.fingerprint(document)
                self.manifest.write_text(json.dumps(document), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, error):
                    profile.load_pak(self.source)
                self.manifest.write_text(json.dumps(self.document), encoding="utf-8")
