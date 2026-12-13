"""Focused external-inventory receipts using owned synthetic bytes and optional real IR."""

import copy
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tools import external_ir
from tools import validate as profile

ROOT = Path(__file__).resolve().parent.parent
EXAMPLE = ROOT / "examples/external-cabinet.tonepak"


def wave_bytes(first=1.0, encoding=3):
    fmt = struct.pack("<HHIIHH", encoding, 1, 48000, 192000, 4, 32)
    samples = struct.pack("<16f", first, *([0.0] * 15))
    chunks = b"fmt " + struct.pack("<I", len(fmt)) + fmt + b"data" + struct.pack("<I", len(samples)) + samples
    return b"RIFF" + struct.pack("<I", 4 + len(chunks)) + b"WAVE" + chunks


def reference(recipe):
    return {key: recipe[key] for key in ("id", "revision", "fingerprint")}


def cli(directory, *arguments):
    return subprocess.run([sys.executable, str(ROOT / "tools/validate.py"), str(directory), *map(str, arguments)], capture_output=True, timeout=10)


class ExternalIrTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name)
        self.path = self.directory / "tonepak.json"
        self.document = json.loads((EXAMPLE / "tonepak.json").read_text(encoding="utf-8"))
        self.candidate = self.directory / "unrelated-filename.wav"
        self.data = wave_bytes()
        self.candidate.write_bytes(self.data)
        self.dependency = self.document["recipes"][0]["dependencies"][0]
        self.dependency.update(fingerprint=profile.file_fingerprint(self.data), bytes=len(self.data), wav=external_ir.wav_shape(self.data))
        self.seal()

    def seal(self):
        for recipe in self.document["recipes"]:
            recipe["fingerprint"] = profile.fingerprint(recipe)
        by_id = {recipe["id"]: recipe for recipe in self.document["recipes"]}
        for tone in self.document["tones"]:
            tone["preferred"] = reference(by_id[tone["preferred"]["id"]])
        self.document["fingerprint"] = profile.fingerprint(self.document)
        self.path.write_text(json.dumps(self.document, indent=2) + "\n", encoding="utf-8")

    def receipt(self, *arguments):
        result = cli(self.directory, "--resolve", "--tone", "cabinet", *arguments)
        self.assertNotIn(b"Traceback", result.stderr)
        return result.returncode, json.loads(result.stdout)

    def test_normal_validation_and_canonical_never_resolve_external_files(self):
        self.candidate.unlink()
        for option in ((), ("--canonical",), ("--fingerprints",)):
            result = cli(self.directory, *option)
            self.assertEqual(result.returncode, 0, result.stderr)
        document = profile.load_directory(self.directory)
        reconstructed = profile.validate(document)
        with mock.patch.object(external_ir, "inspect_inventory", side_effect=AssertionError("unexpected host read")):
            result = external_ir.resolve_external_ir(document, reconstructed, profile.recipe_key(document["recipes"][0]))
        self.assertEqual(result["status"], "unknown")
        code, result = self.receipt()
        self.assertEqual(code, 3)
        self.assertEqual(result["requirements"][0]["reason"], "no-local-inventory-supplied")

    def test_exact_candidate_and_relocation_are_independent_of_hint_and_identity(self):
        before = cli(self.directory, "--canonical").stdout
        code, result = self.receipt("--candidate", self.candidate)
        self.assertEqual((code, result["status"]), (0, "met"))
        candidate = result["requirements"][0]["candidates"][0]
        self.assertEqual(candidate["reason"], "exact-local-match")
        self.assertEqual(candidate["fingerprint"], "sha256:" + hashlib.sha256(self.data).hexdigest())
        moved = self.directory / "renamed-and-relocated.wav"
        self.candidate.rename(moved)
        code, result = self.receipt("--candidate", moved)
        self.assertEqual((code, result["status"]), (0, "met"))
        self.assertEqual(before, cli(self.directory, "--canonical").stdout)
        recipe = self.document["recipes"][0]
        direct = cli(self.directory, "--resolve", "--recipe", recipe["id"], recipe["revision"], "--candidate", moved)
        self.assertEqual(direct.returncode, 0, direct.stderr)
        self.assertEqual(json.loads(direct.stdout), result)

    def test_missing_and_existing_mismatch_have_distinct_receipts(self):
        code, result = self.receipt("--candidate", self.directory / "missing.wav")
        self.assertEqual((code, result["status"]), (1, "unmet"))
        self.assertEqual(result["requirements"][0]["reason"], "missing-from-supplied-inventory")
        same_hint = self.directory / self.dependency["filenameHint"]
        same_hint.write_bytes(wave_bytes(first=0.5))
        code, result = self.receipt("--candidate", same_hint)
        self.assertEqual((code, result["status"]), (1, "unmet"))
        self.assertEqual(result["requirements"][0]["candidates"][0]["reason"], "mismatched-bytes")
        code, result = self.receipt("--candidate", same_hint, "--candidate", self.candidate)
        self.assertEqual((code, result["status"]), (0, "met"))

    def test_shape_mismatch_and_unsupported_inventory_are_not_an_exact_match(self):
        self.dependency["wav"]["frames"] += 1
        self.seal()
        code, result = self.receipt("--candidate", self.candidate)
        self.assertEqual((code, result["status"]), (1, "unmet"))
        self.assertEqual(result["requirements"][0]["candidates"][0]["reason"], "mismatched-shape")
        unsupported = wave_bytes(encoding=65534)
        self.candidate.write_bytes(unsupported)
        self.dependency.update(fingerprint=profile.file_fingerprint(unsupported), bytes=len(unsupported))
        self.seal()
        code, result = self.receipt("--candidate", self.candidate)
        self.assertEqual((code, result["status"]), (3, "unknown"))
        self.assertEqual(result["requirements"][0]["candidates"][0]["reason"], "unsupported-wav")
        code, result = self.receipt("--candidate", self.directory)
        self.assertEqual((code, result["status"]), (3, "unknown"))
        with mock.patch.object(external_ir, "MAX_IR_BYTES", 1):
            bounded = external_ir.inspect_inventory([self.candidate])
        self.assertIn("unknown", bounded[0])

    def test_effective_selected_recipe_and_inherited_dependency_scope(self):
        document = profile.load_directory(self.directory)
        reconstructed = profile.validate(document)
        dry = profile.recipe_key(document["recipes"][1])
        with mock.patch.object(external_ir, "inspect_inventory", side_effect=AssertionError("unrelated requirement searched")):
            result = external_ir.resolve_external_ir(document, reconstructed, dry, [self.candidate])
        self.assertEqual(result["status"], "met")
        self.assertEqual(result["requirements"], [])
        base = self.document["recipes"][0]
        adapted = {"kind": "adaptation", "id": "urn:example:recipe:adapted-cabinet", "revision": "one", "name": "Adapted input gain", "toners": [], "completeness": "complete", "base": reference(base), "edits": [{"op": "set-parameter", "stageId": "input-gain", "parameter": "gainMilliDb", "value": -3000}]}
        self.document["recipes"].append(adapted)
        self.seal()
        result = cli(self.directory, "--resolve", "--recipe", adapted["id"], adapted["revision"], "--candidate", self.candidate)
        self.assertEqual(result.returncode, 0, result.stderr)
        receipt = json.loads(result.stdout)
        self.assertEqual(receipt["recipe"]["id"], adapted["id"])
        self.assertEqual(receipt["requirements"][0]["recipe"], reference(base))

    def test_split_layout_uses_identical_selected_resolution(self):
        before = cli(self.directory, "--canonical")
        baseline = self.receipt("--candidate", self.candidate)
        manifest = {key: value for key, value in self.document.items() if key != "format"}
        manifest["layout"] = "tonepak-manifest-draft-1"
        manifest["recipes"] = []
        for index, recipe in enumerate(self.document["recipes"]):
            relative = f"recipe-{index}.json"
            (self.directory / relative).write_text(json.dumps(recipe), encoding="utf-8")
            manifest["recipes"].append(relative)
        self.path.unlink()
        (self.directory / "manifest.yaml").write_text(yaml.safe_dump(manifest, sort_keys=False), encoding="utf-8")
        after = cli(self.directory, "--canonical")
        self.assertEqual(before.returncode, after.returncode, after.stderr)
        self.assertEqual(before.stdout, after.stdout)
        self.assertEqual(self.receipt("--candidate", self.candidate), baseline)

    def test_dependency_keys_must_match_their_stages(self):
        self.dependency["key"] = "wrong-key"
        self.seal()
        result = cli(self.directory)
        self.assertEqual(result.returncode, 1)
        self.assertIn(b"authored stages and dependency declarations disagree", result.stderr)

    def test_public_example_resolves_the_synthetic_wav(self):
        candidate = ROOT / "examples/bundled-cabinet.tonepak/irs/synthetic-cabinet.wav"
        result = cli(EXAMPLE, "--resolve", "--tone", "cabinet", "--candidate", candidate)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        receipt = json.loads(result.stdout)
        self.assertEqual(receipt["status"], "met")
        actual = receipt["requirements"][0]["candidates"][0]
        self.assertEqual(actual["fingerprint"], profile.file_fingerprint(candidate.read_bytes()))
        self.assertEqual(actual["wav"], {"encoding": "pcm", "channels": 1, "sampleRate": 48000, "bitsPerSample": 16, "frames": 16})


class BundledIrTests(unittest.TestCase):
    setUp = ExternalIrTests.setUp
    seal = ExternalIrTests.seal
    def bundle(self):
        from tools import bundled_ir
        self.assertGreater(bundled_ir.MAX_IR_BYTES, len(self.data))
        asset = self.directory / "irs/cabinet.wav"
        notice = self.directory / "licenses/cabinet.txt"
        for path, data in ((asset, self.data), (notice, b"Fixture IR, CC0\n")):
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(data)
        entry = lambda path: {"path": path.relative_to(self.directory).as_posix(),
                              "bytes": path.stat().st_size, "fingerprint": profile.file_fingerprint(path.read_bytes())}
        self.document["bundledIr"] = [{**entry(asset), "notices": [entry(notice)]}]
        self.seal()
        return asset, notice

    def test_bundled_ir_is_exact_and_survives_zip_and_split_round_trip(self):
        from tools.pack import pack_directory
        from tools.unpack import unpack_archive
        external = profile.load_pak(self.directory)
        key = profile.recipe_key(external["recipes"][0])
        stages = profile.validate(external)[key]["stages"]
        self.bundle()
        document = profile.load_pak(self.directory)
        reconstructed = profile.validate(document)
        self.assertEqual(stages, reconstructed[key]["stages"])
        self.assertEqual(document["recipes"], external["recipes"])
        self.assertNotEqual(document["fingerprint"], external["fingerprint"])
        with mock.patch.object(external_ir, "inspect_inventory", side_effect=AssertionError("unexpected host read")):
            receipt = profile.resolve_dependencies(document, reconstructed, key, [self.candidate])
        req, = receipt["requirements"]
        self.assertEqual((req["reason"], req["source"], req["path"]),
                         ("matched-bundled-ir", "pak", "irs/cabinet.wav"))
        manifest = {k: v for k, v in self.document.items() if k not in ("format", "recipes")}
        manifest.update(layout="tonepak-manifest-draft-1", recipes=[])
        for i, recipe in enumerate(self.document["recipes"]):
            path = f"recipe-{i}.json"
            manifest["recipes"].append(path)
            (self.directory / path).write_text(json.dumps(recipe))
        self.path.unlink()
        (self.directory / "manifest.yaml").write_text(yaml.safe_dump(manifest))
        archive = self.directory / "roundtrip.tonepak"
        pack_directory(self.directory, archive, for_distribution=True)
        unpacked = self.directory / "unpacked"
        unpack_archive(archive, unpacked)
        self.assertEqual(profile.load_pak(archive), document)
        self.assertEqual((unpacked / "irs/cabinet.wav").read_bytes(), self.data)
        self.assertEqual(profile.load_pak(unpacked).bundled_files, document.bundled_files)

    def test_bundled_ir_cannot_fall_back_after_corruption_or_wrong_shape(self):
        asset, notice = self.bundle()
        asset.write_bytes(wave_bytes(first=0.5))
        check = cli(self.directory, "--resolve", "--tone", "cabinet", "--candidate", self.candidate)
        self.assertEqual(check.returncode, 1)
        self.assertIn(b"bundled cabinet IR file fingerprint", check.stderr)
        asset.write_bytes(self.data)
        self.dependency["wav"]["frames"] += 1
        self.seal()
        with self.assertRaisesRegex(ValueError, "WAV shape differs"):
            profile.validate(profile.load_pak(self.directory))
        self.dependency["wav"]["frames"] -= 1
        self.seal()
        notice.unlink()
        with self.assertRaisesRegex((ValueError, OSError), "cabinet.txt"):
            profile.load_pak(self.directory)


if __name__ == "__main__":
    unittest.main()
