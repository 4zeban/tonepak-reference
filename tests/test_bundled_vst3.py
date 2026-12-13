"""Bundle admission and transport with inert bytes, independent of native plugins."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import yaml

from tools import bundled_vst3, pack, state_render, unpack, validate
from vst3_fixtures import make_fixture


class BundledVst3Tests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "source"
        self.pak = make_fixture(self.source, b"synthetic authored state")
        dependency = self.pak["recipes"][0]["dependencies"][0]
        notice = self.include("licenses/fixture.txt", b"Example license notice\n")
        variants = self.pak["bundledVst3"] = []
        for target in ("macos-universal", "windows-x86_64"):
            bundle = f"plugins/{target}/Fixture.vst3"
            variant = {"bundle": bundle, "target": target, "classId": dependency["classId"],
                       "version": dependency["authoredVersion"], "notices": [dict(notice)]}
            paths = [bundled_vst3.module_path(variant)]
            if target.startswith("macos-"):
                paths.append("Contents/Info.plist")
            variant["files"] = [self.include(f"{bundle}/{path}", target.encode("ascii"), key=path) for path in paths]
            variants.append(variant)

    def include(self, relative, data, *, key=None):
        path = self.source / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return {"path": key or relative, "bytes": len(data), "fingerprint": validate.file_fingerprint(data)}

    def write_manifest(self):
        self.pak["fingerprint"] = validate.fingerprint(self.pak)
        (self.source / "tonepak.json").write_text(json.dumps(self.pak), encoding="utf-8")

    def test_both_layouts_preserve_variants_and_shared_notice_in_zip_round_trip(self):
        self.write_manifest()
        original = validate.load_pak(self.source)
        reconstructed = validate.validate(original)
        for layout in ("json", "yaml"):
            with self.subTest(layout=layout):
                if layout == "yaml":
                    (self.source / "tonepak.json").unlink()
                    recipe, = self.pak["recipes"]
                    (self.source / "recipe.json").write_text(json.dumps(recipe), encoding="utf-8")
                    manifest = dict(self.pak)
                    del manifest["format"]
                    manifest.update(layout="tonepak-manifest-draft-1", recipes=["recipe.json"])
                    (self.source / "manifest.yaml").write_text(yaml.safe_dump(manifest), encoding="utf-8")
                archive = self.root / f"{layout}.tonepak"
                unpacked = self.root / f"unpacked-{layout}"
                pack.pack_directory(self.source, archive)
                unpack.unpack_archive(archive, unpacked)
                with zipfile.ZipFile(archive) as data:
                    self.assertEqual(data.namelist().count("licenses/fixture.txt"), 1)
                    bundle_paths = {path for path in data.namelist() if path.startswith(("plugins/", "licenses/"))}
                    self.assertEqual(set(original.bundled_files), bundle_paths)
                for path in (archive, unpacked):
                    loaded = validate.load_pak(path)
                    self.assertEqual(loaded, original)
                    self.assertEqual(loaded.bundled_files, original.bundled_files)
                    self.assertEqual(validate.validate(loaded), reconstructed)

    def test_bytes_and_notices_are_verified_on_both_targets_before_selection(self):
        self.write_manifest()
        windows = self.pak["bundledVst3"][1]
        module = f"{windows['bundle']}/{bundled_vst3.module_path(windows)}"
        (self.source / module).write_bytes(b"corrupt")
        with self.assertRaisesRegex(ValueError, "bundled VST3 file fingerprint or length mismatch"):
            validate.validate(validate.load_pak(self.source))
        (self.source / module).write_bytes(windows["target"].encode("ascii"))
        (self.source / "licenses/fixture.txt").unlink()
        with self.assertRaisesRegex(ValueError, "unreadable path licenses/fixture.txt"):
            validate.load_pak(self.source)

    def test_rejects_unsafe_paths_duplicates_and_unmatched_identity(self):
        original = self.pak["bundledVst3"][0]
        module = bundled_vst3.module_path(original)
        extra = original["files"][0]
        cases = [
            (dict(original, target="macos-arm64"), "path must name its target"),
            (dict(original, version="unknown"), "included class/version"),
            (dict(original, files=original["files"][1:]), "nonempty native entry"),
            (dict(original, files=[*original["files"], extra]), "duplicate bundled"),
            (dict(original, files=[*original["files"], dict(extra, path="../elsewhere")]), "unsafe bundled"),
            (dict(original, files=[*original["files"], dict(extra, path="Contents/AUX.txt")]), "unsafe bundled"),
            (dict(original, files=[*original["files"], dict(extra, path=module.lower())]), "colliding bundled"),
            (dict(original, files=[*original["files"], dict(extra, path=module + "/nested")]), "colliding bundled"),
        ]
        for variant, message in cases:
            with self.subTest(message=message):
                self.pak["bundledVst3"][0] = variant
                self.write_manifest()
                with self.assertRaisesRegex(ValueError, message):
                    validate.load_pak(self.source)

    def test_exact_variant_is_prepared_privately_and_missing_target_has_no_fallback(self):
        self.write_manifest()
        loaded = validate.load_pak(self.source)
        reconstructed = validate.validate(loaded)
        selected, = reconstructed
        prepared = []

        def render(document, chain, selected_recipe, resolution, host, bundle, stimulus, output):
            self.assertEqual(bundle.name, "Fixture.vst3")
            self.assertEqual((bundle / "Contents/x86_64-win/Fixture.vst3").read_bytes(), b"windows-x86_64")
            self.assertFalse((bundle / "Contents/MacOS").exists())
            self.assertEqual(resolution["status"], "met")
            prepared.append(bundle)
            return {}

        with patch.object(state_render, "render_offline", side_effect=render) as native:
            with patch.object(bundled_vst3, "current_targets", return_value=("windows-x86_64",)):
                receipt = state_render.render_bundled_offline(loaded, reconstructed, selected, "host", "input", "output")
            self.assertEqual(receipt["plugin"]["target"], "windows-x86_64")
            self.assertFalse(prepared[0].exists())
            with patch.object(bundled_vst3, "current_targets", return_value=()):
                with self.assertRaisesRegex(ValueError, "no bundled variant"):
                    state_render.render_bundled_offline(loaded, reconstructed, selected, "host", "input", "output")
            native.assert_called_once()
