"""Real packaging commands, original-byte snapshots and exclusive publication."""

import copy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tools import pack, validate as profile

ROOT = Path(__file__).resolve().parent.parent


class PackTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "source.tonepak"
        shutil.copytree(ROOT / "examples/night-signal.tonepak", self.source)
        self.output = self.root / "packed.tonepak"

    def cli(self, source=None, output=None):
        return subprocess.run([sys.executable, str(ROOT / "tools/pack.py"), str(source or self.source), str(output or self.output)], capture_output=True, timeout=10)

    def test_real_cli_packages_both_night_signal_layouts_with_exact_identities_and_listing(self):
        for name in ("night-signal", "night-signal-split"):
            source = ROOT / f"examples/{name}.tonepak"
            output = self.root / f"{name}.tonepak"
            result = self.cli(source, output)
            self.assertEqual(result.returncode, 0, result.stderr)
            receipt = json.loads(result.stdout)
            folder, archive = profile.load_directory(source), profile.load_pak(output)
            self.assertFalse(hasattr(folder, "indexed_files"))
            self.assertFalse(hasattr(archive, "indexed_files"))
            self.assertEqual(folder, archive)
            self.assertEqual(profile.validate(folder), profile.validate(archive))
            self.assertEqual(receipt["pak"]["fingerprint"], folder["fingerprint"])
            self.assertEqual([item["fingerprint"] for item in receipt["recipes"]], [recipe["fingerprint"] for recipe in folder["recipes"]])
            self.assertEqual(profile.list_tones(folder), profile.list_tones(archive))
            with zipfile.ZipFile(output) as zipped:
                self.assertEqual(sorted(zipped.namelist()), receipt["entries"])
                for path in receipt["entries"]:
                    self.assertEqual(zipped.read(path), (source / path).read_bytes())

    def test_mapped_bytes_original_layout_and_only_indexed_files_are_packaged(self):
        shutil.rmtree(self.source)
        shutil.copytree(ROOT / "examples/catalog-metadata-recurated.tonepak", self.source)
        (self.source / "unrelated-private.txt").write_text("Must not travel with the pak")
        (self.source / "unused.bin").write_bytes(b"x" * (profile.MAX_BYTES + 1))
        result = self.cli()
        self.assertEqual(result.returncode, 0, result.stderr)
        receipt = json.loads(result.stdout)
        folder = profile.load_directory(self.source, capture_indexed=True)
        archive = profile.load_pak(self.output)
        self.assertEqual(folder, archive)
        self.assertEqual(folder.authored_files, archive.authored_files)
        self.assertEqual(receipt["entries"], sorted(folder.indexed_files))
        self.assertIn("manifest.yaml", receipt["entries"])
        self.assertIn("assets/moved-level.json", receipt["entries"])
        self.assertNotIn("tonepak.json", receipt["entries"])
        self.assertNotIn("README.md", receipt["entries"])
        self.assertNotIn("unrelated-private.txt", receipt["entries"])
        self.assertNotIn("unused.bin", receipt["entries"])
        self.assertEqual(profile.catalog_view(folder, profile.validate(folder)), profile.catalog_view(archive, profile.validate(archive)))

    def test_invalid_source_existing_outputs_and_reader_writer_conflicts_fail_closed(self):
        original = (self.source / "tonepak.json").read_bytes()
        broken = json.loads(original);broken["name"] = "Changed without updating hashes"
        (self.source / "tonepak.json").write_text(json.dumps(broken))
        result = self.cli()
        self.assertEqual(result.returncode, 1)
        self.assertIn(b"fingerprint mismatch", result.stderr)
        self.assertFalse(self.output.exists())
        (self.source / "tonepak.json").write_bytes(original)
        (self.source / "manifest.yaml").write_text("ambiguous")
        self.assertEqual(self.cli().returncode, 1);self.assertFalse(self.output.exists())
        (self.source / "manifest.yaml").unlink()
        inside = self.source / "inside.tonepak"
        result = self.cli(output=inside)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("inside.tonepak", json.loads(result.stdout)["entries"])
        profile.validate(profile.load_pak(inside))
        self.assertEqual(self.cli(output=inside).returncode, 1)
        for output in (self.source / "tonepak.json", self.source, self.root / "wrong.zip"):
            result = self.cli(output=output)
            self.assertEqual(result.returncode, 1)
        self.assertEqual((self.source / "tonepak.json").read_bytes(), original)
        self.output.write_bytes(b"Existing output belongs to someone else")
        self.assertEqual(self.cli().returncode, 1)
        self.assertEqual(self.output.read_bytes(), b"Existing output belongs to someone else")
        self.output.unlink()
        self.output.symlink_to(self.root / "absent.tonepak")
        self.assertEqual(self.cli().returncode, 1)
        self.assertTrue(self.output.is_symlink())
        self.assertFalse((self.root / "absent.tonepak").exists())

    def test_write_verification_and_publication_failures_leave_no_partial_output(self):
        real_write = zipfile.ZipFile.writestr

        def interrupted(archive, *args, **kwargs):
            real_write(archive, *args, **kwargs)
            raise OSError("simulated interrupted ZIP write")

        with mock.patch.object(zipfile.ZipFile, "writestr", interrupted):
            with self.assertRaisesRegex(OSError, "interrupted"):
                pack.pack_directory(self.source, self.output)
        self.assertFalse(self.output.exists())
        self.assertEqual(list(self.root.glob(".tonepak-pack-*")), [])
        read_intake = profile.load_intake

        def fail_verification(intake, **options):
            if isinstance(intake, profile.ZipIntake):
                intake.close()
                raise ValueError("simulated archive verification failure")
            return read_intake(intake, **options)

        with mock.patch.object(profile, "load_intake", fail_verification):
            with self.assertRaisesRegex(ValueError, "verification failure"):
                pack.pack_directory(self.source, self.output)
        self.assertFalse(self.output.exists())
        with mock.patch.object(pack.os, "link", side_effect=OSError("filesystem has no hard links")):
            with self.assertRaisesRegex(OSError, "no hard links"):
                pack.pack_directory(self.source, self.output)
        self.assertFalse(self.output.exists())
        real_link = os.link

        def competing_writer(source, destination):
            Path(destination).write_bytes(b"Competing writer won")
            real_link(source, destination)

        with mock.patch.object(pack.os, "link", competing_writer):
            with self.assertRaises(FileExistsError):
                pack.pack_directory(self.source, self.output)
        self.assertEqual(self.output.read_bytes(), b"Competing writer won")
        self.output.unlink()
        self.assertEqual(list(self.root.glob(".tonepak-pack-*")), [])
        self.assertEqual(self.cli().returncode, 0)
        profile.validate(profile.load_pak(self.output))

    def test_published_archive_uses_validated_snapshot_even_if_source_changes_afterward(self):
        shutil.rmtree(self.source)
        shutil.copytree(ROOT / "examples/preset-gain.tonepak", self.source)
        original = profile.load_directory(self.source)
        before = copy.deepcopy(original)
        validate = profile.validate
        changed = False

        def mutate_after_source_validation(document, **options):
            nonlocal changed
            result = validate(document, **options)
            if not changed:
                changed = True
                path = self.source / "tonepak.json"
                altered = json.loads(path.read_text());altered["name"] = "Concurrent unvalidated edit"
                path.write_text(json.dumps(altered))
                path = self.source / "presets/studio-gain.json"
                path.write_bytes(path.read_bytes() + b"changed")
            return result

        with mock.patch.object(profile, "validate", mutate_after_source_validation):
            pack.pack_directory(self.source, self.output)
        archive = profile.load_pak(self.output)
        self.assertEqual(archive, before)
        self.assertEqual(archive.authored_files, original.authored_files)
        validate(archive)
        with self.assertRaises(profile.InvalidPak):
            validate(profile.load_directory(self.source))


if __name__ == "__main__":
    unittest.main()
