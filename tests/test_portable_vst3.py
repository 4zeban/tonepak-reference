import copy
import unittest

from tools import bundled_vst3, compatibility, validate as spec

MAC = "00112233445566778899AABBCCDDEEFF"
WINDOWS = "33221100554477668899AABBCCDDEEFF"


class PortableVST3Tests(unittest.TestCase):
    def document(self, *, version="0.2-draft.1", digest=None, alternatives=()):
        dep = dict(key="plugin", kind="plugin", format="vst3", name="Portable Gain",
                   classId=MAC, authoredVersion="1.2", acceptedVersions=list(alternatives))
        settings = dict(dependencyKey="plugin", initialState="factory-default",
                        parameters=[dict(id=20, normalizedValue="0.25")])
        if digest is not None:
            settings["moduleSha256"] = digest
        recipe = dict(kind="recipe", id="urn:test:recipe:portable", revision="1", name="Portable Gain",
                      toners=[], completeness="complete", dependencies=[dep],
                      stages=[dict(id="effect", name="Gain", bypass=False, implementation={
                          "type": "org.tonepak.vst3-live-parameters", "version": version, "settings": settings})])
        recipe["fingerprint"] = spec.fingerprint(recipe)
        document = dict(format="tonepak-directory-draft-1", id="urn:test:pak:portable", revision="1",
                        name="Portable Gain", curators=[], recipes=[recipe],
                        tones=[dict(id="gain", name="Gain", preferred=compatibility.reference(recipe))])
        document["fingerprint"] = spec.fingerprint(document)
        return document

    def test_portable_keeps_exact_version_without_module_hash_and_old_still_requires_hash(self):
        document = self.document()
        rebuilt = spec.validate(document)
        summary = compatibility.summarize_validated(document, rebuilt)
        requirement, = summary["recipes"][0]["plugins"]
        self.assertEqual(requirement["versionPolicy"], "authored-version-only")
        self.assertNotIn("moduleSha256", requirement)
        self.assertEqual(compatibility.check_version(requirement, "2.0")["status"], "unmet")
        with self.assertRaisesRegex(ValueError, "exactly the authored version"):
            spec.validate(self.document(alternatives=("1.3",)))
        with self.assertRaisesRegex(spec.InvalidPak, "schema at recipes/0"):
            spec.validate(self.document(digest="0" * 64))
        with self.assertRaisesRegex(spec.InvalidPak, "schema at recipes/0"):
            spec.validate(self.document(version="0.1-draft.1"))
        pinned = self.document(version="0.1-draft.1", digest="0" * 64)
        stage, = compatibility.summarize(pinned)["recipes"][0]["plugins"]
        self.assertEqual(stage["moduleSha256"], "0" * 64)
        self.assertEqual(stage["implementation"]["version"], "0.1-draft.1")

    def test_song_state_bundle_uses_only_declared_windows_class(self):
        document = self.document()
        recipe, = document["recipes"]
        implementation = recipe["stages"][0]["implementation"]
        implementation["type"] = "org.tonepak.vst3-song-state"
        dependency, = recipe["dependencies"]
        dependency["windowsRawClassId"] = "AA" * 16
        variant = dict(classId="AA" * 16, version="1.2", target="windows-x86_64",
                       bundle="plugins/windows-x86_64/Gain.vst3",
                       files=[dict(path="Contents/x86_64-win/Gain.vst3", bytes=1, fingerprint="sha256:" + "f" * 64)],
                       notices=[dict(path="licenses/fixture.txt", bytes=1, fingerprint="sha256:" + "e" * 64)])
        document["bundledVst3"] = [variant]
        self.assertEqual(len(bundled_vst3.indexed_assets(document)), 2)
        for class_id in (MAC, WINDOWS):
            variant["classId"] = class_id
            with self.assertRaisesRegex(ValueError, "uniquely match"):
                bundled_vst3.indexed_assets(document)

    def test_portable_bundles_accept_canonical_identity_without_changing_raw_id(self):
        document = self.document()
        self.assertEqual(bundled_vst3.canonical_class_id(WINDOWS, "windows-x86_64"), MAC)
        notice = {"path": "licenses/fixture.txt", "bytes": 1, "fingerprint": "sha256:" + "e" * 64}
        for target, cid, relative in (
            ("macos-arm64", MAC, ["Contents/MacOS/Gain", "Contents/Info.plist"]),
            ("windows-x86_64", WINDOWS, ["Contents/x86_64-win/Gain.vst3"]),
        ):
            document.setdefault("bundledVst3", []).append({
                "classId": cid, "version": "1.2", "target": target, "bundle": f"plugins/{target}/Gain.vst3",
                "files": [dict(path=path, bytes=1, fingerprint="sha256:" + "f" * 64) for path in relative],
                "notices": [notice],
            })
        self.assertEqual(len(bundled_vst3.indexed_assets(document)), 4)
        wrong = copy.deepcopy(document)
        wrong["bundledVst3"][-1]["classId"] = "AA" * 16
        with self.assertRaisesRegex(ValueError, "uniquely match"):
            bundled_vst3.indexed_assets(wrong)
        dependency = document["recipes"][0]["dependencies"][0]
        dependency["windowsRawClassId"] = MAC
        document["bundledVst3"][-1]["classId"] = MAC
        self.assertEqual(len(bundled_vst3.indexed_assets(document)), 4)
        document["bundledVst3"][-1]["classId"] = WINDOWS
        with self.assertRaisesRegex(ValueError, "uniquely match"):
            bundled_vst3.indexed_assets(document)
