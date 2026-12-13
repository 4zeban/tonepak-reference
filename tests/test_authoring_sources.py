"""Editable resources are checked as package data, not playback inputs."""
import copy
import json
from pathlib import Path
import shutil
import tempfile
import unittest

from tools import validate as profile
from tools.pack import pack_directory
from tools.unpack import unpack_archive

EXAMPLE = Path(__file__).resolve().parents[1] / "examples/authoring-source.tonepak"


class AuthoringSourceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.directory = self.root / "source"
        shutil.copytree(EXAMPLE, self.directory)
        self.manifest = self.directory / "tonepak.json"
        self.document = json.loads(self.manifest.read_text())
        self.recipe = self.document["recipes"][0]
        self.source = self.recipe["authoringSources"][0]
        self.path = self.directory / self.document["resources"][0]["path"]

    def seal(self):
        self.recipe["fingerprint"] = profile.fingerprint(self.recipe)
        reference = {field: self.recipe[field] for field in ("id", "revision", "fingerprint")}
        self.document["tones"][0]["preferred"] = reference
        for mapping in self.document.get("resources", []):
            mapping["recipe"] = reference
        self.document["fingerprint"] = profile.fingerprint(self.document)
        self.manifest.write_text(json.dumps(self.document))

    def verify(self):
        pak = profile.load_pak(self.directory)
        return pak, profile.validate(pak)

    def test_round_trip_catalog_and_playback(self):
        pak, chains = self.verify()
        metadata = profile.catalog_view(pak, chains)["recipes"][0]["authoredMetadata"]
        self.assertEqual(metadata["authoringSources"], [self.source])
        original_stages = chains[profile.recipe_key(self.recipe)]["stages"]
        archive = self.root / "packed.tonepak"
        pack_directory(self.directory, archive, for_distribution=True)
        unpacked = self.root / "unpacked"
        unpack_archive(archive, unpacked)
        self.assertEqual((unpacked / self.path.relative_to(self.directory)).read_bytes(), self.path.read_bytes())
        self.recipe.pop("authoringSources")
        self.recipe.pop("files")
        self.document.pop("resources")
        self.seal()
        _, chains = self.verify()
        self.assertEqual(original_stages, chains[profile.recipe_key(self.recipe)]["stages"])

    def test_duplicate_wrong_scope_and_missing_byte_count(self):
        for variant, message in (
            ("duplicate", "duplicate authoring source key"),
            ("unknown-stage", "locally authored stage"),
            ("missing-count", "requires an exact byte count"),
            ("missing-declaration", "is not declared"),
            ("missing-mapping", "missing resource mapping"),
        ):
            with self.subTest(variant=variant):
                self.document = json.loads((EXAMPLE / "tonepak.json").read_text())
                self.recipe = self.document["recipes"][0]
                self.source = self.recipe["authoringSources"][0]
                if variant == "duplicate":
                    self.recipe["authoringSources"].append(copy.deepcopy(self.source))
                elif variant == "unknown-stage":
                    self.source["stageId"] = "missing"
                elif variant == "missing-count":
                    self.recipe["files"][0].pop("bytes")
                elif variant == "missing-declaration":
                    self.source["fileKey"] = "missing"
                else:
                    self.document["resources"].clear()
                self.seal()
                with self.assertRaisesRegex(ValueError, message):
                    self.verify()

    def test_cannot_use_authoring_bytes_to_restore_playback(self):
        self.recipe["stages"][0]["implementation"] = {
            "type": "org.tonepak.gain-preset", "version": "0.1-draft.1",
            "settings": {"presetKey": self.source["fileKey"]},
        }
        self.seal()
        with self.assertRaisesRegex(ValueError, "used for playback"):
            self.verify()

    def test_corruption_and_private_paths_fail(self):
        self.path.write_bytes(b"corrupted")
        with self.assertRaisesRegex(ValueError, "fingerprint mismatch"):
            self.verify()
        data = b"/Users/example/private/project.data"
        self.path.write_bytes(data)
        self.recipe["files"][0].update(bytes=len(data), fingerprint=profile.file_fingerprint(data))
        self.seal()
        self.verify()
        with self.assertRaisesRegex(ValueError, "creator-local paths"):
            pack_directory(self.directory, self.root / "private.tonepak", for_distribution=True)

    def test_export_uses_exact_bytes_and_declared_filename(self):
        import subprocess
        import sys

        archive = self.root / "example.tonepak"
        pack_directory(self.directory, archive)
        output = self.root / "editable"
        result = subprocess.run(
            [sys.executable, str(EXAMPLE.parents[1] / "tools/export_sources.py"),
             str(archive), str(output), "--tone", "gain"],
            capture_output=True, text=True, check=True,
        )
        self.assertEqual(json.loads(result.stdout)["files"], [self.source["filename"]])
        self.assertEqual((output / self.source["filename"]).read_bytes(), self.path.read_bytes())
        self.assertEqual(list(output.iterdir()), [output / self.source["filename"]])

    def test_export_refuses_existing_destination_and_reserved_basename(self):
        from tools.export_sources import export_sources

        output = self.root / "existing"
        output.mkdir()
        existing = output / self.source["filename"]
        existing.write_bytes(b"keep")
        with self.assertRaises(FileExistsError):
            export_sources(self.directory, output)
        self.assertEqual(existing.read_bytes(), b"keep")

        output = self.root / "reserved"
        self.source["filename"] = "nul.project"
        self.seal()
        with self.assertRaisesRegex(ValueError, "unsafe authoring filename"):
            export_sources(self.directory, output)
        self.assertFalse(output.exists())

    def test_export_refuses_corrupt_source_before_creating_output(self):
        from tools.export_sources import export_sources

        self.path.write_bytes(b"corrupted")
        output = self.root / "failed"
        with self.assertRaisesRegex(ValueError, "fingerprint mismatch"):
            export_sources(self.directory, output)
        self.assertFalse(output.exists())
