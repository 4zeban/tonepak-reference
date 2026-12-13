import json
from pathlib import Path
import tempfile
import unittest
import zipfile

from tools import validate as profile
from tools.pack import pack_directory
from tools.privacy import private_path_members


class PrivacyTests(unittest.TestCase):
    def test_detects_binary_paths_and_only_returns_member_names(self):
        text = r'C:\Users\ExamplePerson\Documents\amp.preset'
        indexed = {
            "tonepak.json": b'{"note":"escaped \\/Users\\/ExamplePerson\\/preset"}',
            "state/one.bin": b'VST\0<PresetPath="/Users/ExamplePerson/preset.preset">',
            "state/two.bin": b'\x01' + text.encode("utf-16-le"),
            "state/three.bin": text.encode("utf-16-be"),
            "state/clean.bin": b"Content/state/preset.preset",
        }
        self.assertEqual(private_path_members(indexed), sorted(set(indexed) - {"state/clean.bin"}))

    def test_distribution_rejects_leak_but_keeps_local_pack_readable(self):
        example = Path(__file__).resolve().parents[1] / "examples/minimal.tonepak/tonepak.json"
        document = json.loads(example.read_text())
        document["name"] = "/home/ExamplePerson/private"
        document["fingerprint"] = profile.fingerprint(document)
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder / "tonepak.json").write_text(json.dumps(document))
            output = folder / "test.tonepak"
            with self.assertRaisesRegex(ValueError, r"indexed members: tonepak\.json$"):
                pack_directory(folder, output, for_distribution=True)
            self.assertFalse(output.exists())
            pack_directory(folder, output)
            self.assertEqual(profile.load_pak(output)["name"],
                             document["name"])

    def test_round_trip_audit_rejects_unindexed_payloads(self):
        example = Path(__file__).resolve().parents[1] / "examples/minimal.tonepak/tonepak.json"
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "test.tonepak"
            with zipfile.ZipFile(output, "w") as archive:
                archive.writestr("tonepak.json", example.read_bytes())
                archive.writestr("publisher-notes.txt", b"not an indexed member")
            self.assertTrue(profile.validate(profile.load_pak(output)))
            from unittest.mock import patch
            with patch("sys.argv", ["validate", str(output), "--check-privacy"]):
                self.assertEqual(profile.main(), 1)
