"""Contract from every authored VST3 wire profile through the actual summary CLI."""
import copy
from itertools import product
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from tools import compatibility as compat, validate as spec
from vst3_fixtures import make_fixture, reference


ROOT = Path(__file__).resolve().parents[1]
COMPONENT = "org.tonepak.vst3-component-state"
PARAMETER = COMPONENT + "-parameter"
INITIAL = spec.LIVE_STATE_TYPE
SONG = spec.SONG_STATE_TYPE
LIVE_PARAMS = spec.LIVE_PARAMETERS_TYPE
V1, V2, V3 = ("0.1-draft.1", "0.2-draft.1", "0.3-draft.1")
PROFILES = {
    (COMPONENT, V1): {},
    (COMPONENT, V2): dict(latencySamples=0, eventInputBuses=0, eventOutputBuses=0),
    (COMPONENT, V3): dict(auxiliaryBuses="inactive", eventBuses="inactive",
                          latencySamples=16384, tailSamples=480000),
    (PARAMETER, V1): {},
    (PARAMETER, V2): dict(latencySamples=0, eventInputBuses=0, eventOutputBuses=0),
    (INITIAL, V1): dict(mode="realtime", latencySamples=128),
    (SONG, V1): dict(mode="realtime", latencySamples=128),
    (SONG, V2): dict(mode="realtime", blockFrames={"minimum": 64, "maximum": 512},
                    preferredBlockFrames=256, tailSamples=4294967295),
    (LIVE_PARAMS, V1): dict(blockFrames=[64, 128], preferredBlockFrames=128),
    (LIVE_PARAMS, V2): {},
}


class ProcessingProjectionTests(unittest.TestCase):
    def cli(self, *args, expected=0):
        proc = subprocess.run([sys.executable, str(ROOT / "tools/compatibility.py"), *map(str, args)],
                              cwd=ROOT, capture_output=True, timeout=15)
        self.assertEqual(proc.returncode, expected, proc.stderr.decode())
        return proc

    def fixture(self, path, kind, version, changes):
        state = b"synthetic component state for projection only"
        doc = make_fixture(path, state)
        recipe, = doc["recipes"]
        stage, = recipe["stages"]
        settings = stage["implementation"]["settings"]
        expected = copy.deepcopy(settings["processing"])
        expected.update(changes)
        if kind in (INITIAL, SONG):
            expected.pop("warmupFrames")
        if kind == PARAMETER:
            settings["parameter"] = dict(nativeId=42, domain="normalized-millionths", value=500000)
        if kind == LIVE_PARAMS:
            expected = dict(mode="realtime", sampleRate=48000, sampleFormat="float32",
                            inputChannels=2, outputChannels=2, latencySamples=0, **changes)
            settings = dict(dependencyKey="processor", initialState="factory-default",
                            parameters=[dict(id=20, normalizedValue="0.5")])
            if changes:
                settings["processing"] = copy.deepcopy(changes)
            if version == V1:
                settings["moduleSha256"] = "a" * 64
            recipe.pop("files")
            doc.pop("resources")
            (path / "states/component.bin").unlink()
        else:
            settings["processing"] = copy.deepcopy(expected)
        stage["implementation"] = dict(type=kind, version=version, settings=settings)
        recipe["fingerprint"] = spec.fingerprint(recipe)
        doc["tones"][0]["preferred"] = reference(recipe)
        if "resources" in doc:
            doc["resources"][0]["recipe"] = reference(recipe)
        doc["fingerprint"] = spec.fingerprint(doc)
        (path / "tonepak.json").write_text(json.dumps(doc), encoding="utf-8")
        return expected, spec.file_fingerprint(state)

    def test_matrix_covers_every_standard_vst3_type_version(self):
        defs = spec.SCHEMA["$defs"]
        combos = set()
        for option in defs["gainStage"]["properties"]["implementation"]["oneOf"]:
            name = option["$ref"].rsplit("/", 1)[-1]
            if not name.startswith("vst3"):
                continue
            schema = defs[name]
            typ, vers = (schema["properties"][field] for field in ("type", "version"))
            for key in product(typ.get("enum", [typ.get("const")]), vers.get("enum", [vers.get("const")])):
                # The shared realtime definition restricts v0.2 to song-state.
                if key != (INITIAL, V2):
                    combos.add(key)
        self.assertEqual(set(PROFILES), combos, "add a real projection fixture for every new VST3 profile")

    def test_all_profiles_summarize_verify_and_check_through_cli(self):
        for (kind, version), changes in PROFILES.items():
            with self.subTest(kind=kind, version=version), tempfile.TemporaryDirectory() as work:
                root = Path(work)
                pak = root / "pack"
                expected, state_hash = self.fixture(pak, kind, version, changes)
                generated = self.cli("summarize", pak)
                summary = json.loads(generated.stdout)
                row, = summary["recipes"][0]["plugins"]
                self.assertEqual(row["implementation"], dict(type=kind, version=version))
                self.assertEqual(row["processing"], expected)
                if kind != LIVE_PARAMS:
                    self.assertEqual(row["stateFingerprint"], state_hash)
                summary_path = root / "summary.json"
                summary_path.write_bytes(generated.stdout)
                self.cli("verify", pak, summary_path)
                checked = self.cli("check", summary_path)
                self.assertEqual(json.loads(checked.stdout)["recipes"][0]["status"], "unknown")

    def test_bus_configuration_is_evidence_not_an_assumption(self):
        with tempfile.TemporaryDirectory() as work:
            pak = Path(work) / "pack"
            expected, _ = self.fixture(pak, COMPONENT, V3, PROFILES[(COMPONENT, V3)])
            summary = compat.summarize(spec.load_pak(pak))
            self.assertEqual(summary["recipes"][0]["plugins"][0]["processing"], expected)
            offered = dict(mode="offline", sampleRate=48000, sampleFormat="float32", inputChannels=2,
                           outputChannels=2, maximumLatencySamples=16384, pluginBlockFrames=[128])
            for buses, status, field in (
                ({}, "unknown", "missing"),
                ({"auxiliaryBuses": "inactive", "eventBuses": "active"}, "unmet", "mismatched"),
                ({"auxiliaryBuses": "inactive", "eventBuses": "inactive"}, "met", None),
            ):
                with self.subTest(buses=buses):
                    inventory = {"format": "tonepak-compatibility-inventory-draft-1",
                                 "coverage": "complete", "entries": [], "processing": {**offered, **buses}}
                    processing = compat.check_summary(summary, inventory)["recipes"][0]["plugins"][0]["processing"]
                    self.assertEqual(processing["status"], status)
                    if field:
                        self.assertIn("eventBuses", processing[field])
            summary_file = Path(work) / "summary.json"
            for altered in (
                {**expected, "tailSamples": 479999},
                {key: value for key, value in expected.items() if key != "eventBuses"},
            ):
                with self.subTest(altered=altered):
                    # These are schema-valid but not the facts declared by this pak.
                    summary["recipes"][0]["plugins"][0]["processing"] = altered
                    compat.validate_summary(summary)
                    summary_file.write_text(json.dumps(summary), encoding="utf-8")
                    rejected = self.cli("verify", pak, summary_file, expected=1)
                    self.assertIn(b"does not match the downloaded pak", rejected.stderr)
                    self.assertEqual(rejected.stdout, b"")
            summary["recipes"][0]["plugins"][0]["processing"] = {**expected, "tailSamples": 480001}
            with self.assertRaisesRegex(spec.InvalidPak, "processing/tailSamples"):
                compat.validate_summary(summary)

    def test_zero_tail_retains_both_bus_policies(self):
        with tempfile.TemporaryDirectory() as work:
            pak = Path(work) / "pack"
            self.fixture(pak, COMPONENT, V3, dict(auxiliaryBuses="inactive", eventBuses="inactive"))
            row, = json.loads(self.cli("summarize", pak).stdout)["recipes"][0]["plugins"]
            self.assertEqual({field: row["processing"][field]
                              for field in ("tailSamples", "auxiliaryBuses", "eventBuses")},
                             dict(tailSamples=0, auxiliaryBuses="inactive", eventBuses="inactive"))
