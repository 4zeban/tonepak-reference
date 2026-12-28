"""Public consumer entry points: discovery, exact selection and verified snapshot access."""
import base64
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from tools import validate as profile
from tools.consumer import Tonepak
from tools.pack import pack_directory
from vst3_fixtures import make_fixture

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"


class ConsumerTests(unittest.TestCase):
    def cli(self, pak, *arguments, tool="consumer.py"):
        return subprocess.run([sys.executable, "-B", str(ROOT / "tools" / tool), str(pak), *arguments],
                              capture_output=True, timeout=10)

    def json_cli(self, pak, *arguments, tool="consumer.py"):
        result = self.cli(pak, *arguments, tool=tool)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_catalog_includes_aliases_in_existing_and_new_entry_points(self):
        for name in ("night-signal", "night-signal-split"):
            pak = EXAMPLES / f"{name}.tonepak"
            self.assertEqual(self.json_cli(pak, "--list-tones", tool="validate.py")["tones"][0]["aliases"], ["rhythm"])
            catalog = self.json_cli(pak, "catalog")
            self.assertEqual(catalog, self.json_cli(pak, "--catalog", tool="validate.py"))
            self.assertEqual(catalog["curation"]["tones"][1]["aliases"], ["heavy"])

    def test_match_exact_id_precedes_name_or_alias_and_ambiguity_is_preserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "pak"
            shutil.copytree(EXAMPLES / "night-signal.tonepak", source)
            manifest = source / "tonepak.json"
            doc = json.loads(manifest.read_text())
            doc["tones"][0]["aliases"] += ["chorus-lift", "shared"]
            doc["tones"][1]["aliases"] += ["shared"]
            doc["fingerprint"] = profile.fingerprint(doc)
            manifest.write_text(json.dumps(doc))
            pak = Tonepak(source)
            self.assertEqual(pak.match("chorus-lift")["matches"][0]["id"], "chorus-lift")
            self.assertEqual(pak.match("Verse Rhythm")["matches"][0]["id"], "verse-rhythm")
            self.assertEqual(pak.match("rhythm")["matches"][0]["id"], "verse-rhythm")
            self.assertEqual(pak.match("shared")["status"], "ambiguous")
            self.assertEqual(len(pak.match("shared")["matches"]), 2)
            self.assertEqual(self.json_cli(source, "match", "none")["status"], "missing")
            self.assertEqual(pak.match("Rhythm")["status"], "missing")
            with self.assertRaisesRegex(ValueError, "not offered"):
                pak.chain(tone_id="rhythm")

    def test_selected_adaptation_resources_are_exact_and_survive_recuration(self):
        first = Tonepak(EXAMPLES / "preset-gain.tonepak")
        path = EXAMPLES / "preset-gain-recurated.tonepak"
        second = Tonepak(path)
        a = first.chain(tone_id="chorus")
        b = self.json_cli(path, "chain", "--tone", "chorus")
        self.assertEqual(a["recipe"], b["recipe"])
        self.assertEqual(a["ancestry"], b["ancestry"])
        self.assertEqual(a["stages"], b["stages"])
        self.assertEqual(b["stages"][0]["implementation"]["settings"]["gainMilliDb"], -3000)
        source, = b["authoredFiles"]
        self.assertEqual(source["recipe"], b["ancestry"][0])
        self.assertEqual(source["path"], "assets/moved-gain.json")
        data = second.read_resource(source["path"], source["declaration"]["fingerprint"])
        self.assertEqual(data, (path / source["path"]).read_bytes())
        payload = self.json_cli(path, "resource", source["path"], source["declaration"]["fingerprint"])
        self.assertEqual(base64.b64decode(payload["data"]), data)
        self.assertEqual(payload["bytes"], len(data))
        self.assertEqual(payload["pak"], b["pak"])
        self.assertEqual(b["declaredDependencyRequirements"]["status"], "met")
        self.assertEqual(b["declaredTypeRequirements"]["status"], "unknown")
        self.assertEqual(b["nativePreparation"], "not-assessed")

    def test_manual_alternative_and_direct_selection_never_substitute_implicitly(self):
        pak = Tonepak(EXAMPLES / "manual-alternatives.tonepak")
        tone, = pak.catalog()["curation"]["tones"]
        preferred = tone["preferred"]["recipe"]
        alternative = tone["alternatives"][0]["recipe"]
        self.assertEqual(pak.chain(tone_id=tone["id"])["recipe"], preferred)
        edition = (alternative["id"], alternative["revision"])
        chosen = pak.chain(tone_id=tone["id"], alternative=edition)
        self.assertEqual(chosen, pak.chain(recipe=edition))
        self.assertEqual(chosen["recipe"], alternative)
        with self.assertRaisesRegex(ValueError, "not offered"):
            pak.chain(tone_id=tone["id"], alternative=(preferred["id"], preferred["revision"]))

    def test_unknown_type_preserved_and_inventory_refuses_it_separately(self):
        path = EXAMPLES / "vocal-slapback.tonepak"
        pak = Tonepak(path)
        chain = pak.chain(tone_id="vocal")
        self.assertEqual(chain["stages"][0]["implementation"]["type"], "org.example.vocal-slapback")
        self.assertEqual(chain["authoredFiles"][0]["key"], "slap-preset")
        result = self.cli(path, "--check-types", "--tone", "vocal", "--supported-type",
                          "org.tonepak.gain", "0.1-draft.1", tool="validate.py")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(json.loads(result.stdout)["status"], "unmet")
        self.assertEqual(chain["nativePreparation"], "not-assessed")

    def test_bundle_resources_return_bytes_not_host_paths_or_readiness_claims(self):
        path = EXAMPLES / "synthetic-bundled-nam.tonepak"
        pak = Tonepak(path)
        tone = pak.catalog()["curation"]["tones"][0]
        chain = pak.chain(tone_id=tone["id"])
        self.assertEqual(chain["declaredDependencyRequirements"]["status"], "met")
        self.assertEqual(chain["nativePreparation"], "not-assessed")
        model = chain["pakBundledResources"]["bundledNam"][0]
        for item in (model, *model["notices"]):
            data = pak.read_resource(item["path"], item["fingerprint"])
            self.assertEqual(profile.file_fingerprint(data), item["fingerprint"])
            self.assertEqual(len(data), item["bytes"])

    def test_state_projection_carries_exact_opaque_bytes_and_processing_contract(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = b"synthetic component state"
            manifest = make_fixture(tmp, state)
            pak = Tonepak(tmp)
            result = pak.chain(tone_id="example-state")
            state_file, = result["authoredFiles"]
            dependency, = result["dependencies"]
            requirements, = result["activePluginRequirements"]
            self.assertEqual(pak.read_resource(state_file["path"], state_file["declaration"]["fingerprint"]), state)
            self.assertEqual(result["stages"][0]["stateSource"]["recipe"], result["recipe"])
            self.assertEqual(dependency["declaration"], manifest["recipes"][0]["dependencies"][0])
            self.assertEqual(requirements["stateFingerprint"], profile.file_fingerprint(state))
            self.assertEqual(requirements["processing"]["blockFrames"], 128)
            self.assertEqual(result["declaredDependencyRequirements"]["status"], "unknown")
            self.assertEqual(result["nativePreparation"], "not-assessed")

    def test_snapshot_stays_verified_and_unindexed_or_changed_payloads_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "pak"
            shutil.copytree(EXAMPLES / "preset-gain-recurated.tonepak", source)
            archive = root / "pak.tonepak"
            pack_directory(source, archive)
            pak = Tonepak(source)
            self.assertEqual(pak.catalog(), Tonepak(archive).catalog())
            chain = pak.chain(tone_id="chorus")
            self.assertEqual(chain, Tonepak(archive).chain(tone_id="chorus"))
            file = chain["authoredFiles"][0]
            path, fingerprint = file["path"], file["declaration"]["fingerprint"]
            old = (source / path).read_bytes()
            # Mutating returned projections cannot corrupt the snapshot.
            chain["stages"][0]["implementation"]["settings"]["gainMilliDb"] = 0
            self.assertEqual(pak.chain(tone_id="chorus")["stages"][0]["implementation"]["settings"]["gainMilliDb"], -3000)
            (source / path).write_bytes(b"tampered")
            self.assertEqual(pak.read_resource(path, fingerprint), old)
            result = self.cli(source, "resource", path, fingerprint)
            self.assertEqual(result.returncode, 1)
            self.assertFalse(result.stdout)
            self.assertIn("fingerprint mismatch", json.loads(result.stderr)["error"])
            hidden = source / "unindexed.txt"
            hidden.write_bytes(b"not indexed")
            wrong = "sha256:" + hashlib.sha256(hidden.read_bytes()).hexdigest()
            for rejected in ("unindexed.txt", "../unindexed.txt", path):
                with self.assertRaisesRegex(ValueError, "verified indexed payload"):
                    pak.read_resource(rejected, wrong)

    def test_all_shipped_example_recipes_project_without_native_preparation(self):
        for path in sorted(EXAMPLES.glob("*.tonepak")):
            with self.subTest(path=path):
                pak = Tonepak(path)
                for entry in pak.catalog()["recipes"]:
                    ref = entry["recipe"]
                    chain = pak.chain(recipe=(ref["id"], ref["revision"]))
                    self.assertEqual(chain["recipe"], ref)
                    self.assertEqual(chain["nativePreparation"], "not-assessed")


if __name__ == "__main__":
    unittest.main()
