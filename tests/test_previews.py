"""Focused curator-owned previews: original bytes, identity, layouts and safe intake."""

import copy
import io
import json
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import wave

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools import validate as profile
from tools.pack import pack_directory
from tools.unpack import unpack_archive

ROOT = Path(__file__).resolve().parents[1]


def wav(frames=64, rate=32000):
    stream = io.BytesIO()
    with wave.open(stream, "wb") as output:
        output.setparams((2, 3, rate, frames, "NONE", "not compressed"))
        output.writeframes(b"\1\0\0" * 2 * frames)
    return stream.getvalue()


class PreviewTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name);self.folder = self.root / "pak"
        shutil.copytree(ROOT / "examples/night-signal.tonepak", self.folder)
        self.document = profile.load_pak(self.folder)
        self.original = copy.deepcopy(self.document)
        self.recipe = self.document["recipes"][-1]
        self.reference = {key:self.recipe[key] for key in ("id", "revision", "fingerprint")}
        self.data = wav()

    def write(self):
        (self.folder / "tonepak.json").write_text(json.dumps(self.document) + "\n")

    def attach(self, data=None):
        self.data = self.data if data is None else data
        self.document["revision"] = "with-preview"
        self.document["previews"] = [dict(recipe=self.reference, mediaType="audio/wav", bytes=len(self.data),
                                         fingerprint=profile.file_fingerprint(self.data), path="previews/chorus.wav")]
        (self.folder / "previews").mkdir(exist_ok=True)
        (self.folder / "previews/chorus.wav").write_bytes(self.data)
        self.document["fingerprint"] = profile.fingerprint(self.document);self.write()

    def test_optional_curator_preview_changes_only_pak_identity_and_relocation_is_storage(self):
        profile.validate(self.document)
        self.assertIsNone(profile.preview_bytes(self.document, self.reference))
        self.attach();loaded = profile.load_pak(self.folder);resolved = profile.validate(loaded)
        self.assertEqual(loaded["recipes"], self.original["recipes"])
        self.assertNotEqual(loaded["fingerprint"], self.original["fingerprint"])
        self.assertEqual(profile.preview_bytes(loaded, self.reference), self.data)
        catalog = profile.catalog_view(loaded, resolved)
        self.assertEqual(catalog["curation"]["previews"][0]["wav"]["sampleRate"], 32000)
        self.assertNotIn("previews", catalog["recipes"][-1])
        before = loaded["fingerprint"]
        (self.folder / "previews/chorus.wav").rename(self.folder / "previews/moved.wav")
        self.document["previews"][0]["path"] = "previews/moved.wav";self.write()
        moved = profile.load_pak(self.folder);profile.validate(moved)
        self.assertEqual(moved["fingerprint"], before)
        replacement = wav(128);(self.folder / "previews/moved.wav").write_bytes(replacement)
        self.document["previews"][0].update(bytes=len(replacement),fingerprint=profile.file_fingerprint(replacement))
        self.assertNotEqual(profile.fingerprint(self.document), before)
        self.assertEqual(self.document["recipes"], self.original["recipes"])

    def test_large_preview_in_both_layouts_and_zip_pack_unpack_is_byte_exact_through_cli(self):
        self.attach(wav(180000))  # >1 MiB, solely a preview receives the 4 MiB allowance.
        for split in (False, True):
            if split:
                import yaml
                (self.folder / "tonepak.json").unlink();(self.folder / "recipes").mkdir()
                manifest = {key:value for key,value in self.document.items() if key != "format"}
                manifest["layout"] = "tonepak-manifest-draft-1";manifest["recipes"] = []
                for index, recipe in enumerate(self.document["recipes"]):
                    path = f"recipes/recipe-{index}.json";manifest["recipes"].append(path)
                    (self.folder / path).write_text(json.dumps(recipe) + "\n")
                (self.folder / "manifest.yaml").write_text(yaml.safe_dump(manifest,sort_keys=False))
            archive = self.root / f"packed-{split}.tonepak"
            pack_directory(self.folder, archive)
            editable = self.root / f"editable-{split}";unpack_archive(archive, editable)
            for source in (self.folder, archive, editable):
                loaded = profile.load_pak(source);profile.validate(loaded)
                self.assertEqual(profile.preview_bytes(loaded, self.reference), self.data)
                self.assertEqual(loaded, self.document)
            output = self.root / f"copy-{split}.wav"
            command = [sys.executable,str(ROOT / "tools/preview.py"),str(archive),"--recipe",self.reference["id"],self.reference["revision"],"--output",str(output)]
            done = subprocess.run(command,capture_output=True,timeout=10)
            self.assertEqual(done.returncode,0,done.stderr);self.assertEqual(output.read_bytes(),self.data)
            refused = subprocess.run(command,capture_output=True,timeout=10)
            self.assertEqual(refused.returncode,1);self.assertEqual(output.read_bytes(),self.data)

    def test_nonexact_duplicate_changed_or_missing_bytes_and_unsafe_paths_refuse(self):
        self.attach();self.document["previews"][0]["recipe"] = dict(self.reference,fingerprint="sha256:" + "0" * 64);self.write()
        with self.assertRaisesRegex(ValueError,"exact included recipe"):profile.load_pak(self.folder)
        self.document["previews"][0]["recipe"] = self.reference
        self.document["previews"].append(copy.deepcopy(self.document["previews"][0]));self.write()
        with self.assertRaisesRegex(ValueError,"duplicate preview"):profile.load_pak(self.folder)
        self.document["previews"].pop();self.document["fingerprint"]=profile.fingerprint(self.document);self.write()
        (self.folder / "previews/chorus.wav").write_bytes(self.data[:-1] + b"x")
        with self.assertRaisesRegex(ValueError,"preview byte count or fingerprint"):profile.validate(profile.load_pak(self.folder))
        (self.folder / "previews/chorus.wav").unlink()
        with self.assertRaisesRegex(profile.InvalidPak, "unreadable path previews/chorus.wav"):
            profile.load_pak(self.folder)
        self.document["previews"][0]["path"] = "../outside.wav";self.write()
        with self.assertRaisesRegex(ValueError,"schema"):profile.load_pak(self.folder)

    def test_shared_preview_is_read_and_inspected_once_per_validation_or_catalog(self):
        self.attach(wav(180000))
        other = self.document["recipes"][0]
        second = copy.deepcopy(self.document["previews"][0])
        second["recipe"] = {key:other[key] for key in ("id", "revision", "fingerprint")}
        self.document["previews"].append(second)
        self.document["fingerprint"] = profile.fingerprint(self.document);self.write()
        loaded = profile.load_pak(self.folder)
        keys = list(loaded.preview_files)
        self.assertIs(loaded.preview_files[keys[0]],loaded.preview_files[keys[1]])
        with mock.patch.object(profile,"preview_shape",wraps=profile.preview_shape) as inspect:
            resolved = profile.validate(loaded)
            self.assertEqual(inspect.call_count,1)
            profile.catalog_view(loaded,resolved)
            self.assertEqual(inspect.call_count,2)
        self.document["previews"][1]["fingerprint"] = "sha256:" + "0" * 64
        self.document["fingerprint"] = profile.fingerprint(self.document);self.write()
        with self.assertRaisesRegex(ValueError,"preview byte count or fingerprint"):
            profile.validate(profile.load_pak(self.folder))

    def test_wav_framing_finite_float_and_preview_only_limits(self):
        for data in (b"not a WAV",wav()[:-1],wav() + b"x"):
            self.attach(data)
            with self.assertRaisesRegex(ValueError,"invalid preview WAV"):profile.validate(profile.load_pak(self.folder))
        data = bytearray(wav());struct.pack_into("<H",data,32,2)  # wrong block alignment
        self.attach(bytes(data))
        with self.assertRaisesRegex(ValueError,"frame layout"):profile.validate(profile.load_pak(self.folder))
        fmt = struct.pack("<HHIIHH",3,1,88200,88200*4,4,32)
        def floating(value):
            return b"RIFF"+struct.pack("<I",40)+b"WAVEfmt "+struct.pack("<I",16)+fmt+b"data"+struct.pack("<I",4)+struct.pack("<f",value)
        self.attach(floating(.25));profile.validate(profile.load_pak(self.folder))
        self.attach(floating(float("nan")))
        with self.assertRaisesRegex(ValueError,"nonfinite"):profile.validate(profile.load_pak(self.folder))
        self.attach();(self.folder / "previews/chorus.wav").write_bytes(b"x"*(profile.MAX_PREVIEW_BYTES+1))
        with self.assertRaisesRegex(ValueError,"4 MiB"):profile.load_pak(self.folder)
        (self.folder / "tonepak.json").write_bytes(b" "*(profile.MAX_BYTES+1))
        with self.assertRaisesRegex(ValueError,"1 MiB"):profile.load_pak(self.folder)
        # The larger preview allowance never relaxes the existing aggregate.
        self.attach(wav(180000))
        with mock.patch.object(profile,"MAX_TOTAL_BYTES",len(self.data)):
            with self.assertRaisesRegex(ValueError,"indexed input"):profile.load_pak(self.folder)


if __name__ == "__main__":
    unittest.main()
