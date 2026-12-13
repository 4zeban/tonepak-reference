"""Editable folder materialization, exact round trips, and bounded failure cleanup."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tools import unpack, validate as profile

ROOT = Path(__file__).resolve().parent.parent


class UnpackTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.archive = self.root / "source.tonepak"
        self.output = self.root / "editable.tonepak"
        self.make_archive(ROOT / "examples/night-signal.tonepak")

    def make_archive(self, folder):
        with zipfile.ZipFile(self.archive, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for path in sorted(folder.rglob("*")):
                if path.is_file():
                    archive.write(path, path.relative_to(folder).as_posix())

    def cli(self, source=None, output=None):
        return subprocess.run([sys.executable, str(ROOT / "tools/unpack.py"), str(source or self.archive), str(output or self.output)], capture_output=True, timeout=10)

    def test_real_cli_archive_to_folder_to_pack_preserves_both_night_signal_layouts(self):
        for name in ("night-signal", "night-signal-split"):
            folder = ROOT / f"examples/{name}.tonepak"
            self.make_archive(folder)
            output = self.root / name
            result = self.cli(output=output)
            self.assertEqual(result.returncode, 0, result.stderr)
            receipt = json.loads(result.stdout)
            original = profile.load_pak(self.archive)
            editable = profile.load_directory(output)
            self.assertEqual(original, editable)
            self.assertEqual(profile.validate(original), profile.validate(editable))
            self.assertEqual(receipt["pak"]["fingerprint"], original["fingerprint"])
            self.assertEqual([item["fingerprint"] for item in receipt["recipes"]], [recipe["fingerprint"] for recipe in original["recipes"]])
            repacked = self.root / f"{name}-repacked.tonepak"
            result = subprocess.run([sys.executable, str(ROOT / "tools/pack.py"), str(output), str(repacked)], capture_output=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            reopened = profile.load_pak(repacked)
            self.assertEqual(reopened, original)
            self.assertEqual(profile.list_tones(reopened), profile.list_tones(editable))
            for relative in receipt["entries"]:
                self.assertEqual((output / relative).read_bytes(), (folder / relative).read_bytes())
            self.assertEqual((output / "manifest.yaml").exists(), name.endswith("split"))

    def test_mapped_original_bytes_and_only_indexed_members_materialize(self):
        self.make_archive(ROOT / "examples/catalog-metadata-recurated.tonepak")
        with zipfile.ZipFile(self.archive, "a") as archive:
            archive.writestr("unrelated.txt", b"Not an implicit resource")
        result = self.cli()
        self.assertEqual(result.returncode, 0, result.stderr)
        receipt = json.loads(result.stdout)
        archive = profile.load_pak(self.archive)
        folder = profile.load_directory(self.output)
        self.assertEqual(archive.authored_files, folder.authored_files)
        self.assertTrue(folder.authored_files)
        self.assertIn("assets/moved-level.json", receipt["entries"])
        self.assertFalse((self.output / "unrelated.txt").exists())
        self.assertFalse((self.output / "README.md").exists())
        self.assertEqual(profile.catalog_view(archive, profile.validate(archive)), profile.catalog_view(folder, profile.validate(folder)))
        repacked = self.root / "mapped-repacked.tonepak"
        result = subprocess.run([sys.executable, str(ROOT / "tools/pack.py"), str(self.output), str(repacked)], capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(profile.load_pak(repacked), archive)
        self.assertEqual(profile.load_pak(repacked).authored_files, archive.authored_files)

    def test_unsafe_or_invalid_archives_and_existing_destinations_are_untouched(self):
        with zipfile.ZipFile(self.archive, "a") as archive:
            archive.writestr("../outside", b"Must not be extracted")
        result = self.cli()
        self.assertEqual(result.returncode, 1)
        self.assertIn(b"unsafe ZIP member path", result.stderr)
        self.assertFalse(self.output.exists())
        self.assertFalse((self.root / "outside").exists())
        self.make_archive(ROOT / "examples/night-signal.tonepak")
        # Invalid logical fingerprints fail before reserving any output.
        original = json.loads((ROOT / "examples/night-signal.tonepak/tonepak.json").read_text())
        original["name"] = "Unvalidated change"
        with zipfile.ZipFile(self.archive, "w") as archive:
            archive.writestr("tonepak.json", json.dumps(original))
        result = self.cli()
        self.assertEqual(result.returncode, 1)
        self.assertIn(b"fingerprint mismatch", result.stderr)
        self.assertFalse(self.output.exists())
        self.make_archive(ROOT / "examples/night-signal.tonepak")
        self.output.mkdir();sentinel = self.output / "keep.txt";sentinel.write_text("User data")
        self.assertEqual(self.cli().returncode, 1)
        self.assertEqual(sentinel.read_text(), "User data")
        sentinel.unlink()
        self.assertEqual(self.cli().returncode, 1)  # Existing empty folders are protected too.
        self.output.rmdir();self.output.write_bytes(b"Existing file")
        self.assertEqual(self.cli().returncode, 1)
        self.assertEqual(self.output.read_bytes(), b"Existing file")

    def test_racing_destination_is_preserved_and_new_folder_cleanup_is_not_recursive(self):
        mkdir = Path.mkdir

        def competing_directory(path, *args, **kwargs):
            if path == self.output.resolve() and not path.exists():
                mkdir(path)
                (path / "user.txt").write_text("Concurrent user data")
            return mkdir(path, *args, **kwargs)

        with mock.patch.object(Path, "mkdir", competing_directory):
            with self.assertRaises(FileExistsError):
                unpack.unpack_archive(self.archive, self.output)
        self.assertEqual((self.output / "user.txt").read_text(), "Concurrent user data")
        (self.output / "user.txt").unlink();self.output.rmdir()
        fdopen = os.fdopen

        class InterruptedFile:
            def __init__(self, stream, interfere=False):
                self.stream, self.interfere = stream, interfere
            def __enter__(self):
                return self
            def __exit__(self, *args):
                self.stream.close()
            def fileno(self):
                return self.stream.fileno()
            def write(self, data):
                self.stream.write(data[:10]);self.stream.flush()
                if self.interfere:
                    (self.output / "user.txt").write_text("Keep this unrelated entry")
                raise OSError("simulated partial write")

        # Store a reference for the small fake stream without altering filesystem APIs.
        InterruptedFile.output = self.output
        for interfere in (False, True):
            def interrupted(fd, mode, *args, **kwargs):
                stream = fdopen(fd, mode, *args, **kwargs)
                return InterruptedFile(stream, interfere) if mode == "wb" else stream
            with mock.patch.object(unpack.os, "fdopen", interrupted):
                with self.assertRaisesRegex((OSError, ValueError), "partial write"):
                    unpack.unpack_archive(self.archive, self.output)
            if not interfere:
                self.assertFalse(self.output.exists())
            else:
                self.assertEqual((self.output / "user.txt").read_text(), "Keep this unrelated entry")
                self.assertEqual([path.name for path in self.output.iterdir()], ["user.txt"])

    def test_verification_failure_cleans_owned_files_and_allows_retry(self):
        with mock.patch.object(profile, "load_directory", side_effect=ValueError("simulated folder verification failure")):
            with self.assertRaisesRegex(ValueError, "verification failure"):
                unpack.unpack_archive(self.archive, self.output)
        self.assertFalse(self.output.exists())
        self.assertEqual(self.cli().returncode, 0)
        profile.validate(profile.load_directory(self.output))

    def test_windows_device_guard_is_write_specific_and_portably_testable(self):
        for path in ("recipes/con.json", "presets/nul.bin", "aux/valid.json", "com1/data.json", "lpt9.bin"):
            self.assertIsNotNone(unpack.windows_device_component(path))
        for path in ("recipes/console.json", "presets/nulled.bin", "com10/file.json"):
            self.assertIsNone(unpack.windows_device_component(path))
        folder = ROOT / "examples/night-signal-split.tonepak"
        manifest = profile.parse_yaml((folder / "manifest.yaml").read_bytes())
        original = manifest["recipes"][0];manifest["recipes"][0] = "recipes/con.json"
        with zipfile.ZipFile(self.archive, "w") as archive:
            archive.writestr("manifest.yaml", profile.yaml.safe_dump(manifest))
            archive.writestr("recipes/con.json", (folder / original).read_bytes())
            archive.writestr(manifest["recipes"][1], (folder / manifest["recipes"][1]).read_bytes())
        profile.validate(profile.load_pak(self.archive))  # Reading remains permitted.
        with mock.patch.object(unpack, "WINDOWS_PATHS", True):
            with self.assertRaisesRegex(ValueError, "Windows device name"):
                unpack.unpack_archive(self.archive, self.output)
        self.assertFalse(self.output.exists())


if __name__ == "__main__":
    unittest.main()
