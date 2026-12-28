"""Independent Ogg pages and packet fixtures, with no decoder or device."""

import json
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools import validate as profile
from tools.pack import pack_directory
from tools.unpack import unpack_archive


ROOT = Path(__file__).resolve().parents[1]
# A 20 ms Opus silence packet. The validator checks framing, not audio content.
SILENCE = b"\xf8\xff\xfe"
HEAD = struct.pack("<8sBBHIhB", b"OpusHead", 1, 2, 312, 48000, 0, 0)
TAGS = b"OpusTags\x04\0\0\0Test" + bytes(4)


def page(number, flags, position, *packets, stream=73):
    sizes = b"".join(bytes([255]) * (len(p) // 255) + bytes([len(p) % 255]) for p in packets)
    data = bytearray(struct.pack("<4sBBQIIIB", b"OggS", 0, flags, position, stream, number, 0, len(sizes))
                     + sizes + b"".join(packets))
    crc = 0
    for value in data:
        crc ^= value << 24
        for _ in range(8):
            crc = ((crc << 1) ^ (0x04c11db7 if (crc >> 31) else 0)) & 0xffffffff
    struct.pack_into("<I", data, 22, crc)
    return bytes(data)


def ogg(head=HEAD, tags=TAGS, audio=None):
    if audio is None:
        audio = page(2, 0, 960, SILENCE) + page(3, 4, 1272, SILENCE)
    return page(0, 2, 0, head) + page(1, 0, 0, tags) + audio


class OpusPreviews(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.folder = self.root / "source"
        shutil.copytree(ROOT / "examples/night-signal.tonepak", self.folder)
        self.doc = profile.load_pak(self.folder)
        self.doc["revision"] = "ogg-preview"
        self.refs = [{k: r[k] for k in ("id", "revision", "fingerprint")} for r in self.doc["recipes"]]
        self.shape = dict(encoding="opus", channels=2, sampleRate=48000, frames=960)

    def attach(self, data, path="previews/intro.ogg", media="audio/ogg", *, extra=False):
        if not extra:
            self.doc["previews"] = []
        entries = self.doc["previews"]
        output = self.folder / path
        output.parent.mkdir(exist_ok=True)
        output.write_bytes(data)
        entries.append(dict(recipe=self.refs[len(entries)], mediaType=media, bytes=len(data),
                            fingerprint=profile.file_fingerprint(data), path=path))
        self.doc["fingerprint"] = profile.fingerprint(self.doc)
        (self.folder / "tonepak.json").write_text(json.dumps(self.doc))

    def test_mixed_folder_and_zip_preserve_bytes_and_expose_correct_shapes(self):
        data = ogg()
        fmt = struct.pack("<HHIIHH", 1, 1, 16000, 32000, 2, 16)
        wav = b"RIFF" + struct.pack("<I", 38) + b"WAVEfmt \x10\0\0\0" + fmt + b"data\x02\0\0\0\0\0"
        self.attach(data)
        self.attach(wav, "previews/other.wav", "audio/wav", extra=True)
        for layout in ("single", "split"):
            if layout == "split":
                manifest = {k: v for k, v in self.doc.items() if k != "format"}
                manifest.update(layout="tonepak-manifest-draft-1", recipes=[])
                (self.folder / "tonepak.json").unlink()
                for i, recipe in enumerate(self.doc["recipes"]):
                    location = f"recipes/test-{i}.json"
                    (self.folder / "recipes").mkdir(exist_ok=True)
                    (self.folder / location).write_text(json.dumps(recipe))
                    manifest["recipes"].append(location)
                (self.folder / "manifest.yaml").write_text(yaml.safe_dump(manifest, sort_keys=False))
            archive = self.root / (layout + ".tonepak")
            pack_directory(self.folder, archive)
            editable = self.root / layout
            unpack_archive(archive, editable)
            for path in (self.folder, archive, editable):
                doc = profile.load_pak(path)
                catalog = profile.catalog_view(doc, profile.validate(doc))
                first, other = catalog["curation"]["previews"]
                self.assertEqual(first["ogg"], self.shape)
                self.assertNotIn("wav", first)
                self.assertEqual(other["wav"]["frames"], 1)
                self.assertNotIn("ogg", other)
                self.assertEqual(profile.preview_bytes(doc, self.refs[0]), data)
                self.assertEqual(profile.preview_bytes(doc, self.refs[1]), wav)
                self.assertEqual(doc["recipes"], self.doc["recipes"])
            output = self.root / (layout + ".ogg")
            result = subprocess.run([sys.executable, ROOT / "tools/preview.py", archive, "--recipe",
                                     self.refs[0]["id"], self.refs[0]["revision"], "--output", output],
                                    capture_output=True, check=True)
            self.assertEqual(json.loads(result.stdout)["ogg"], self.shape)
            self.assertEqual(output.read_bytes(), data)

    def test_extension_media_and_payload_must_all_match(self):
        for path, media in (("x.ogg", "audio/wav"), ("x.wav", "audio/ogg"), ("x.ogg", "audio/opus")):
            with self.subTest(path=path, media=media):
                self.attach(ogg(), path, media)
                with self.assertRaisesRegex(ValueError, "schema"):
                    profile.load_pak(self.folder)
        for data, path, media in ((ogg(), "saved.wav", "audio/wav"), (b"RIFF" + bytes(60), "saved.ogg", "audio/ogg")):
            self.attach(data, path, media)
            with self.assertRaisesRegex(ValueError, "invalid preview"):
                profile.validate(profile.load_pak(self.folder))

    def test_invalid_framing_is_rejected_even_with_matching_hash(self):
        data = ogg()
        tampered = data[:-1] + bytes([data[-1] ^ 1])
        for bad in (b"OggS", data[:-1], data + data, data + b"x", tampered, ogg(b"Vorbis"), ogg(HEAD[:-1]),
                    ogg(HEAD[:9] + b"\x03" + HEAD[10:]), ogg(HEAD[:-1] + b"\1"), ogg(tags=TAGS[:-1]),
                    ogg(tags=TAGS + b"x"), ogg(tags=b"OpusTags" + b"\xff" * 4),
                    ogg(audio=page(2, 0, 960, SILENCE)), ogg(audio=page(2, 4, 312, SILENCE)),
                    ogg(audio=page(2, 4, 961, SILENCE)), ogg(audio=page(2, 4, 950, SILENCE, SILENCE)),
                    ogg(audio=page(2, 4, 960, SILENCE, stream=74)), ogg(audio=page(3, 4, 960, SILENCE)),
                    ogg(audio=page(2, 5, 960, SILENCE)), ogg(audio=page(2, 4, 960, b"")),
                    ogg(audio=page(2, 0, 1, SILENCE) + page(3, 4, 1272, SILENCE))):
            with self.subTest(size=len(bad), end=bad[-8:]):
                self.attach(bad)
                with self.assertRaisesRegex(ValueError, "invalid preview OGG"):
                    profile.validate(profile.load_pak(self.folder))
        with self.assertRaisesRegex(ValueError, "4 MiB"):
            profile.preview_shape(b"OggS" + bytes(profile.MAX_PREVIEW_BYTES))

    def test_frame_counts_and_vbr_padding_are_bounded(self):
        for packet in (b"\xf9ab", b"\xfa\x01ab", b"\xfb\x02ab", b"\xfb\x82\x01ab", b"\xfb\x42\x01ab\0"):
            self.assertEqual(profile.preview_shape(ogg(audio=page(2, 4, 1920, packet)))["frames"], 1920 - 312)
        for packet in (b"\xf9a", b"\xfa", b"\xfa\xfc", b"\xfa\x05abc", b"\xfb", b"\xfb\0",
                       b"\xfb\x07", b"\xfb\x41\xff", b"\xfb\x43\xe0", b"\xf8" + bytes(1276)):
            with self.subTest(packet=packet[:6]), self.assertRaisesRegex(ValueError, "Opus"):
                profile.preview_shape(ogg(audio=page(2, 4, 960, packet)))
