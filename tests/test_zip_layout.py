"""ZIP/container equivalence and bounded no-extraction intake through the CLI."""

import copy
import json
import os
from pathlib import Path
import stat
import struct
import subprocess
import sys
import tempfile
import unittest
import warnings
import zipfile
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tools import validate as profile

ROOT = Path(__file__).resolve().parent.parent
SINGLE = ROOT / "examples/night-signal.tonepak"
SPLIT = ROOT / "examples/night-signal-split.tonepak"


class ZipTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.archive = self.root / "exchange.tonepak"

    def package(self, directory, compression=zipfile.ZIP_DEFLATED):
        with zipfile.ZipFile(self.archive, "w", compression=compression) as archive:
            for path in sorted(directory.rglob("*")):
                if path.is_file():
                    archive.write(path, path.relative_to(directory).as_posix())

    def entries(self, entries, compression=zipfile.ZIP_STORED):
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            with zipfile.ZipFile(self.archive, "w", compression=compression) as archive:
                for name, data in entries:
                    archive.writestr(name, data)

    def cli(self, *arguments, path=None):
        return subprocess.run([sys.executable, str(ROOT / "tools/validate.py"), str(path or self.archive), *arguments], capture_output=True, timeout=10)

    def reject(self, message):
        result = self.cli()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(message.encode(), result.stderr)
        self.assertNotIn(b"Traceback", result.stderr)

    def test_night_signal_both_layouts_match_complete_hashes_canonical_and_host_listing(self):
        reference = profile.load_directory(SINGLE)
        for directory in (SINGLE, SPLIT):
            for compression in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                with self.subTest(directory=directory.name, compression=compression):
                    self.package(directory, compression)
                    loaded = profile.load_pak(self.archive)
                    self.assertEqual(loaded, reference)
                    self.assertEqual(profile.validate(loaded), profile.validate(reference))
                    for recipe in loaded["recipes"]:
                        self.assertEqual(recipe["completeness"], "complete")
                        self.assertEqual(recipe["fingerprint"], profile.fingerprint(recipe))
                    self.assertEqual(loaded["fingerprint"], "sha256:92cf53d8cfc3876c4c504f19f1feb4dcfe83a4d4f45e4c980c75c9cecf2cd871")
                    for options in ((), ("--canonical",), ("--fingerprints",), ("--list-tones",), ("--check-types", "--tone", "chorus", "--supported-type", "org.tonepak.gain", "0.1-draft.1")):
                        folder = self.cli(*options, path=directory)
                        zipped = self.cli(*options)
                        self.assertEqual(zipped.returncode, folder.returncode, zipped.stderr)
                        self.assertEqual(zipped.stdout, folder.stdout)
        # The original API remains folder-only; callers can opt into load_pak.
        with self.assertRaisesRegex(profile.InvalidPak, "must be a directory"):
            profile.load_directory(self.archive)

    def test_mapped_bytes_and_catalog_ownership_match_both_portable_layouts(self):
        for name in ("catalog-metadata", "catalog-metadata-recurated"):
            directory = ROOT / f"examples/{name}.tonepak"
            self.package(directory)
            folder, zipped = profile.load_pak(directory), profile.load_pak(self.archive)
            self.assertEqual(folder, zipped)
            self.assertEqual(folder.authored_files, zipped.authored_files)
            self.assertTrue(zipped.authored_files)
            self.assertEqual(profile.validate(folder), profile.validate(zipped))
            self.assertEqual(self.cli("--catalog").stdout, self.cli("--catalog", path=directory).stdout)
            self.assertEqual(self.cli("--list-tones").stdout, self.cli("--list-tones", path=directory).stdout)
        self.package(ROOT / "examples/preset-gain.tonepak")
        with zipfile.ZipFile(self.archive, "r") as archive:
            entries = [(entry.filename, archive.read(entry)) for entry in archive.infolist()]
        self.entries([(name, data + b"\n" if name.endswith("studio-gain.json") else data) for name, data in entries])
        self.reject("authored file fingerprint mismatch")

    def test_paths_aliases_links_special_entries_and_dual_entry_points_are_rejected(self):
        manifest = (SINGLE / "tonepak.json").read_bytes()
        for name in ("../outside", "/absolute", "a/../escape", "a/./file", "a\\file", "C:/drive", "a//file", "a/file."):
            with self.subTest(name=name):
                self.entries([("tonepak.json", manifest), (name, b"unused")])
                self.reject("unsafe ZIP member path")
        for entries, message in (([("tonepak.json", manifest), ("tonepak.json", manifest)], "duplicate ZIP member"),
                                 ([("tonepak.json", manifest), ("TONEPAK.JSON", manifest)], "case-colliding ZIP paths"),
                                 ([("tonepak.json", manifest), ("a/file", b""), ("A/other", b"")], "case-colliding ZIP paths"),
                                 ([("tonepak.json", manifest), ("a", b""), ("a/file", b"")], "file/directory conflict"),
                                 ([("tonepak.json", manifest), ("manifest.yaml", b"unused")], "ambiguous layout")):
            self.entries(entries);self.reject(message)
        for kind in (stat.S_IFLNK, stat.S_IFIFO, stat.S_IFCHR):
            member = zipfile.ZipInfo("linked-or-special")
            member.create_system = 3;member.external_attr = (kind | 0o600) << 16
            self.entries([("tonepak.json", manifest), (member, b"unindexed")])
            self.reject("not link or special")
        self.assertFalse((self.root / "outside").exists())

    def test_missing_wrapped_unsafe_indexed_and_directory_members_fail_without_extraction(self):
        self.entries([("wrapper/tonepak.json", (SINGLE / "tonepak.json").read_bytes())]);self.reject("no recognized entry point")
        self.entries([("tonepak.json/", b"")]);self.reject("must be a regular file")
        manifest = profile.parse_yaml((SPLIT / "manifest.yaml").read_bytes())
        self.entries([("manifest.yaml", profile.yaml.safe_dump(manifest))]);self.reject("missing indexed ZIP member")
        manifest["recipes"][0] = "../outside.json"
        self.entries([("manifest.yaml", profile.yaml.safe_dump(manifest))]);self.reject("schema")
        directory = ROOT / "examples/preset-gain.tonepak"
        self.entries([("tonepak.json", (directory / "tonepak.json").read_bytes())]);self.reject("missing indexed ZIP member")
        self.assertEqual(sorted(path.name for path in self.root.iterdir()), ["exchange.tonepak"])

    def test_corrupt_crc_encryption_and_unsupported_compression_fail_cleanly(self):
        self.archive.write_bytes(b"not a ZIP");self.reject("ZIP end record")
        self.package(SINGLE, zipfile.ZIP_STORED)
        raw = bytearray(self.archive.read_bytes())
        # Corrupt stored payload without updating its CRC.
        offset = raw.index(b'{')
        raw[offset] ^= 1;self.archive.write_bytes(raw);self.reject("unreadable ZIP member")
        self.package(SINGLE)
        raw = bytearray(self.archive.read_bytes());local = raw.index(b'PK\x03\x04');central = raw.index(b'PK\x01\x02')
        struct.pack_into('<H', raw, local + 6, 1);struct.pack_into('<H', raw, central + 8, 1)
        self.archive.write_bytes(raw);self.reject("encrypted ZIP member")
        self.entries([("tonepak.json", (SINGLE / "tonepak.json").read_bytes())], zipfile.ZIP_BZIP2)
        self.reject("unsupported ZIP compression")
        self.package(SINGLE)
        original = self.archive.read_bytes()
        for modified, message in ((original + b"trailing", "trailing data"),
                                  (b"prefix" + original, "prefix or concatenated"),
                                  (original + original, "prefix or concatenated")):
            self.archive.write_bytes(modified);self.reject(message)

    def test_actual_member_and_archive_budgets_bound_input_and_expansion(self):
        self.entries([("tonepak.json", b"x" * (profile.MAX_BYTES + 1))]);self.reject("file exceeds 1 MiB")
        self.entries([("unused", b"x" * (profile.MAX_ARCHIVE_BYTES + 1))], zipfile.ZIP_DEFLATED)
        self.reject("advertised expansion exceeds 16 MiB")
        self.entries([(f"unused-{index}", b"") for index in range(profile.MAX_ZIP_MEMBERS + 1)])
        self.reject("exceeds 1024 members")
        entries = []
        for index in range(17):
            member = zipfile.ZipInfo(f"metadata-{index}")
            member.comment = b"x" * 65535
            entries.append((member, b""))
        self.entries(entries);self.reject("central directory exceeds 1 MiB")
        self.archive.write_bytes(b"x" * (profile.MAX_ARCHIVE_BYTES + 1));self.reject("container exceeds 16 MiB")
        # Total indexed budget is enforced before decompressing the next member.
        self.entries([("first", b"a" * profile.MAX_BYTES), ("second", b"b" * profile.MAX_BYTES)], zipfile.ZIP_DEFLATED)
        intake = profile.ZipIntake(self.archive)
        self.addCleanup(intake.close)
        intake.read("first")
        with mock.patch.object(profile, "MAX_TOTAL_BYTES", profile.MAX_BYTES):
            with self.assertRaisesRegex(profile.InvalidPak, "8 MiB of indexed input"):
                intake.read("second")
        with self.assertRaisesRegex(profile.InvalidPak, "duplicate physical file alias"):
            intake.read("first")

    @unittest.skipUnless(hasattr(os, "mkfifo"), "FIFO unavailable")
    def test_container_must_be_regular_and_fifo_is_rejected_without_blocking(self):
        fifo = self.root / "pipe.tonepak";os.mkfifo(fifo)
        result = self.cli(path=fifo)
        self.assertEqual(result.returncode, 1)
        self.assertIn(b"must be a regular file", result.stderr)


if __name__ == "__main__":
    unittest.main()
