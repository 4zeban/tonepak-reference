"""Sequential insertion, removal, movement, ownership and selected dependencies."""

import copy
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tools import validate as profile
from test_stage_replacement import ref, seal

ROOT = Path(__file__).resolve().parent.parent
EXAMPLE = ROOT / "examples/stage-edits.tonepak"
INVENTORIES = ROOT / "examples/stage-edits-inventories"
BASE_HASH = "sha256:46271e774c6124bbc07a1e0d75f5115f01a226189958e1b13618ad37f1d649e3"


class StageEditTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name) / "copy.tonepak"
        shutil.copytree(EXAMPLE, self.directory)
        self.path = self.directory / "tonepak.json"
        self.document = json.loads(self.path.read_text(encoding="utf-8"))
        self.base, self.adaptation = self.document["recipes"]

    def write(self):
        seal(self.document)
        self.path.write_text(json.dumps(self.document, indent=2) + "\n", encoding="utf-8")

    def cli(self, *arguments):
        return subprocess.run([sys.executable, str(ROOT / "tools/validate.py"), str(self.directory), *arguments], capture_output=True, timeout=10)

    def chains(self):
        loaded = profile.load_directory(self.directory)
        return loaded, profile.validate(loaded)

    def test_composed_order_owner_scopes_and_base_before_after_are_exact(self):
        original = copy.deepcopy(self.base)
        standalone = copy.deepcopy(self.document)
        standalone.update(recipes=[standalone["recipes"][0]], tones=standalone["tones"][:1])
        standalone.pop("resources")
        seal(standalone)
        before = profile.validate(standalone)[profile.recipe_key(self.base)]
        loaded, result = self.chains()
        changed = result[profile.recipe_key(self.adaptation)]
        after = profile.validate(loaded)[profile.recipe_key(self.base)]
        self.assertEqual(before, result[profile.recipe_key(self.base)])
        self.assertEqual(before, after)
        self.assertEqual(loaded["recipes"][0], original)
        self.assertEqual(profile.fingerprint(original), BASE_HASH)
        self.assertEqual(self.adaptation["base"], ref(original))
        stages = changed["stages"]
        self.assertEqual([stage["id"] for stage in stages], ["shared-stage", "input-gain", "new-amp", "output-gain"])
        original_by_id = {stage["id"]: stage for stage in before["stages"]}
        for stage in stages:
            if stage["id"] != "new-amp":
                self.assertEqual(stage, original_by_id[stage["id"]])
        self.assertEqual(stages[0]["dependencySources"][0]["recipe"], ref(self.base))
        for field in ("fileSources", "dependencySources"):
            self.assertEqual(stages[2][field][0]["recipe"], ref(self.adaptation))
        self.assertEqual(changed["ancestry"], [profile.recipe_key(self.base), profile.recipe_key(self.adaptation)])
        self.assertEqual(self.cli().returncode, 0)

    def test_cli_selects_only_final_dependencies_and_types(self):
        for tone, inventory, status, expected_ids in (
            ("adapted", "adapted", "met", ["C", "B"]),
            ("base", "adapted", "unmet", ["A", "C"]),
            ("base", "base", "met", ["A", "C"]),
            ("adapted", "base", "unmet", ["C", "B"]),
            ("adapted", "new-only", "unmet", ["C", "B"]),
        ):
            with self.subTest(tone=tone, inventory=inventory):
                result = self.cli("--resolve", "--tone", tone, "--plugin-inventory", str(INVENTORIES / f"synthetic-{inventory}.json"))
                self.assertEqual(result.returncode, 0 if status == "met" else 1, result.stderr)
                receipt = json.loads(result.stdout)
                self.assertEqual(receipt["status"], status)
                self.assertEqual([need["expected"]["classId"] for need in receipt["requirements"]], [letter * 32 for letter in expected_ids])
                if tone == "adapted":
                    self.assertEqual(receipt["requirements"][0]["stages"], ["shared-stage"])
                    self.assertEqual(receipt["requirements"][0]["recipe"], ref(self.base))
                    self.assertEqual(receipt["requirements"][1]["recipe"], ref(self.adaptation))
        inventory = ("--supported-type", "org.tonepak.gain", "0.1-draft.1", "--supported-type", "org.example.shared-stage", "1", "--supported-type", "org.example.new-amp", "1")
        self.assertEqual(self.cli("--check-types", "--tone", "adapted", *inventory).returncode, 0)
        base = self.cli("--check-types", "--tone", "base", *inventory)
        self.assertEqual(base.returncode, 1)
        self.assertIn(b"UNSUPPORTED TYPE: org.example.old-amp @ 1", base.stderr)

    def test_positions_and_sequential_edits_target_new_current_stage(self):
        new = self.adaptation["edits"][0]["stage"]
        # Newly added IDs are valid later anchors and edit targets. Replacement
        # retains that ID; parameter changes and moves then use its current shape.
        gain = copy.deepcopy(self.base["stages"][0]);gain["id"] = "new-amp"
        self.adaptation["edits"] = [
            dict(op="add-stage", stage=new, position={"at": "last"}),
            dict(op="move-stage", stageId="input-gain", position={"after": "new-amp"}),
            dict(op="replace-stage", stageId="new-amp", stage=gain),
            dict(op="set-parameter", stageId="new-amp", parameter="gainMilliDb", value=-9000),
            dict(op="move-stage", stageId="new-amp", position={"before": "shared-stage"}),
            dict(op="move-stage", stageId="old-amp", position={"at": "last"}),
        ]
        self.write()
        _, result = self.chains()
        stages = result[profile.recipe_key(self.adaptation)]["stages"]
        self.assertEqual([stage["id"] for stage in stages], ["new-amp", "shared-stage", "output-gain", "input-gain", "old-amp"])
        self.assertEqual(stages[0]["implementation"]["settings"]["gainMilliDb"], -9000)
        self.assertEqual(self.cli().returncode, 0)

    def test_absent_targets_anchors_self_anchor_and_reused_ids_fail(self):
        initial = copy.deepcopy(self.document)
        bad_edits = [
            ([dict(op="remove-stage", stageId="absent")], b"edit target missing"),
            ([dict(op="move-stage", stageId="absent", position={"at": "first"})], b"edit target missing"),
            ([dict(op="move-stage", stageId="old-amp", position={"after": "absent"})], b"anchor missing"),
            ([dict(op="move-stage", stageId="old-amp", position={"before": "old-amp"})], b"own move"),
            ([dict(op="remove-stage", stageId="old-amp"), dict(op="move-stage", stageId="input-gain", position={"before": "old-amp"})], b"anchor missing"),
        ]
        gain = copy.deepcopy(self.base["stages"][0])
        bad_edits += [([dict(op="add-stage", stage=gain, position={"at": "first"})], b"ID already used"),
                      ([dict(op="remove-stage", stageId="input-gain"), dict(op="add-stage", stage=gain, position={"at": "last"})], b"ID already used")]
        gain = copy.deepcopy(gain);gain["id"] = "fresh"
        bad_edits += [([dict(op="add-stage", stage=gain, position={"after": "absent"})], b"anchor missing"),
                      ([dict(op="add-stage", stage=gain, position={"at": "first"}), dict(op="add-stage", stage=gain, position={"at": "last"})], b"ID already used"),
                      ([dict(op="add-stage", stage=gain, position={"at": "first"}), dict(op="remove-stage", stageId="fresh"), dict(op="add-stage", stage=gain, position={"at": "last"})], b"ID already used")]
        for edits, message in bad_edits:
            with self.subTest(edits=edits):
                self.document = copy.deepcopy(initial)
                adaptation = self.document["recipes"][1]
                # Keep the valid fixture's new file/dependency consumer first.
                adaptation["edits"] = [adaptation["edits"][0], *edits]
                self.write()
                result = self.cli()
                self.assertEqual(result.returncode, 1)
                self.assertIn(message, result.stderr)

    def test_empty_intermediate_is_valid_but_final_empty_and_oversize_fail(self):
        self.document.pop("resources")
        self.adaptation.pop("files");self.adaptation.pop("dependencies")
        self.base.pop("dependencies")
        self.base["stages"] = self.base["stages"][:1]
        gain = copy.deepcopy(self.base["stages"][0]);gain["id"] = "fresh"
        self.adaptation["edits"] = [dict(op="remove-stage", stageId="input-gain"), dict(op="add-stage", stage=gain, position={"at": "last"})]
        self.write()
        self.assertEqual(self.cli().returncode, 0)
        self.adaptation["edits"].pop();self.write()
        result = self.cli()
        self.assertEqual(result.returncode, 1)
        self.assertIn(b"at least one stage", result.stderr)
        self.base["stages"] = [dict(copy.deepcopy(gain), id=f"stage-{index}") for index in range(256)]
        self.adaptation["edits"] = [dict(op="add-stage", stage=gain, position={"at": "first"}), dict(op="remove-stage", stageId="stage-0")]
        self.write()
        result = self.cli()
        self.assertEqual(result.returncode, 1)
        self.assertIn(b"exceeds 256 stages", result.stderr)

    def test_ambiguous_positions_and_missing_new_declarations_fail(self):
        initial = copy.deepcopy(self.document)
        for position in ({}, {"at": "middle"}, {"at": "first", "after": "input-gain"}, {"before": "input-gain", "after": "output-gain"}):
            with self.subTest(position=position):
                self.document = copy.deepcopy(initial)
                self.document["recipes"][1]["edits"][0]["position"] = position
                self.write()
                self.assertIn(b"schema", self.cli().stderr)
        for field in ("files", "dependencies"):
            with self.subTest(field=field):
                self.document = copy.deepcopy(initial)
                self.document["recipes"][1].pop(field)
                if field == "files":
                    self.document.pop("resources")
                self.write()
                result = self.cli()
                self.assertEqual(result.returncode, 1)
                self.assertIn(b"declarations disagree", result.stderr)


if __name__ == "__main__":
    unittest.main()
