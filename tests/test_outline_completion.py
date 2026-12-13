"""Complete an exact outline through ordinary edits without mutating its sketch."""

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
EXAMPLE = ROOT / "examples/outline-completion.tonepak"
INVENTORY = ROOT / "examples/outline-completion-inventory/synthetic-completed-amp.json"
OUTLINE_HASH = "sha256:a0f2e4bde05b96a0d155b1aa58561f0a2e5c54fbee78ebfcdb1f535230923ef9"


class OutlineCompletionTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name) / "copy.tonepak"
        shutil.copytree(EXAMPLE, self.directory)
        self.path = self.directory / "tonepak.json"
        self.document = json.loads(self.path.read_text(encoding="utf-8"))
        self.outline, self.completion = self.document["recipes"]

    def write(self, reseal=True):
        if reseal:
            seal(self.document)
        self.path.write_text(json.dumps(self.document, indent=2) + "\n", encoding="utf-8")

    def cli(self, *arguments):
        return subprocess.run([sys.executable, str(ROOT / "tools/validate.py"), str(self.directory), *arguments], capture_output=True, timeout=10)

    def test_outline_and_credits_are_identical_before_and_after_completion(self):
        original = copy.deepcopy(self.outline)
        standalone = copy.deepcopy(self.document)
        standalone.update(recipes=[standalone["recipes"][0]], tones=standalone["tones"][:1])
        standalone.pop("resources")
        seal(standalone)
        before = profile.validate(standalone)[profile.recipe_key(self.outline)]
        loaded = profile.load_directory(self.directory)
        resolved = profile.validate(loaded)
        after = profile.validate(loaded)[profile.recipe_key(self.outline)]
        self.assertEqual(before, resolved[profile.recipe_key(self.outline)])
        self.assertEqual(before, after)
        self.assertEqual(loaded["recipes"][0], original)
        self.assertEqual(original["completeness"], "outline")
        self.assertEqual(original["toners"], [{"name": "Jules"}])
        self.assertEqual(profile.fingerprint(original), OUTLINE_HASH)
        self.assertTrue(all("implementation" not in stage for stage in before["stages"]))
        complete = resolved[profile.recipe_key(self.completion)]
        self.assertEqual(complete["ancestry"], [profile.recipe_key(self.outline), profile.recipe_key(self.completion)])
        self.assertEqual([stage["id"] for stage in complete["stages"]], [stage["id"] for stage in original["stages"]])
        self.assertTrue(all("implementation" in stage for stage in complete["stages"]))
        amp, level = complete["stages"]
        self.assertEqual(level["implementation"]["settings"], {"gainMilliDb": -6000})
        self.assertEqual(amp["implementation"]["settings"], {"presetKey": "amp-preset"})
        self.assertEqual(amp["dependencySources"][0]["recipe"], ref(self.completion))
        self.assertEqual(amp["fileSources"][0]["recipe"], ref(self.completion))
        self.assertNotIn("dependencyKeys", amp)
        self.assertEqual(before["stages"][0]["dependencySources"][0]["recipe"], ref(self.outline))
        self.assertEqual(self.cli().returncode, 0)

    def test_normal_cli_resolves_new_owner_and_keeps_outline_type_status_unknown(self):
        for tone, status, owner, class_id in (("completed", "met", self.completion, "B" * 32), ("outline", "unmet", self.outline, "A" * 32)):
            result = self.cli("--resolve", "--tone", tone, "--plugin-inventory", str(INVENTORY))
            self.assertEqual(result.returncode, 0 if status == "met" else 1, result.stderr)
            receipt = json.loads(result.stdout)
            self.assertEqual(receipt["status"], status)
            self.assertEqual(len(receipt["requirements"]), 1)
            self.assertEqual(receipt["requirements"][0]["recipe"], ref(owner))
            self.assertEqual(receipt["requirements"][0]["expected"]["classId"], class_id)
        inventory = ("--supported-type", "org.example.completed-amp", "1", "--supported-type", "org.tonepak.gain", "0.1-draft.1")
        complete = self.cli("--check-types", "--tone", "completed", *inventory)
        sketch = self.cli("--check-types", "--tone", "outline", *inventory)
        self.assertEqual(complete.returncode, 0, complete.stderr)
        self.assertEqual(sketch.returncode, 3, sketch.stderr)
        self.assertEqual(json.loads(sketch.stdout)["reason"], "outline-has-no-complete-chain")
        unsupported = self.cli("--check-types", "--tone", "completed", "--supported-type", "org.tonepak.gain", "0.1-draft.1")
        self.assertEqual(unsupported.returncode, 1)
        self.assertIn(b"UNSUPPORTED TYPE: org.example.completed-amp @ 1", unsupported.stderr)

    def test_claimed_completion_rejects_partial_and_untouched_abstract_stages(self):
        initial = copy.deepcopy(self.document)
        for mode in ("partial", "untouched"):
            with self.subTest(mode=mode):
                self.document = copy.deepcopy(initial)
                child = self.document["recipes"][1]
                if mode == "partial":
                    child["edits"] = child["edits"][:1]
                else:
                    child["edits"] = [dict(op="move-stage", stageId="amp", position={"at": "last"})]
                    child.pop("files");child.pop("dependencies");self.document.pop("resources")
                self.write()
                result = self.cli()
                self.assertEqual(result.returncode, 1)
                self.assertIn(b"incomplete resulting chain", result.stderr)

    def test_exact_base_and_stable_targets_are_enforced(self):
        initial = copy.deepcopy(self.document)
        for mode, message in (("missing-base", b"missing exact recipe"), ("wrong-fingerprint", b"conflicting recipe fingerprint"), ("missing-target", b"edit target missing"), ("conflicting-id", b"replacement stage ID must equal")):
            with self.subTest(mode=mode):
                self.document = copy.deepcopy(initial)
                child = self.document["recipes"][1]
                if mode == "missing-base":
                    child["base"]["id"] = "urn:example:recipe:absent"
                elif mode == "wrong-fingerprint":
                    child["base"]["fingerprint"] = initial["recipes"][1]["fingerprint"]
                elif mode == "missing-target":
                    child["edits"][1]["stageId"] = child["edits"][1]["stage"]["id"] = "absent"
                else:
                    child["edits"][1]["stage"]["id"] = "renamed-output"
                child["fingerprint"] = profile.fingerprint(child)
                self.document["tones"][1]["preferred"] = ref(child)
                self.document["resources"][0]["recipe"] = ref(child)
                self.document["fingerprint"] = profile.fingerprint(self.document)
                self.write(reseal=False)
                result = self.cli()
                self.assertEqual(result.returncode, 1)
                self.assertIn(message, result.stderr)

    def test_further_adaptation_retains_completed_stage_owners(self):
        original = profile.validate(profile.load_directory(self.directory))
        next_recipe = dict(kind="adaptation", id="urn:example:recipe:completed-quieter", revision="one", name="Quieter completed chain", toners=[{"name": "Rowan"}], completeness="complete", base=ref(self.completion),
            edits=[dict(op="set-parameter", stageId="output-level", parameter="gainMilliDb", value=-9000)])
        self.document["recipes"].append(next_recipe)
        self.write()
        loaded = profile.load_directory(self.directory)
        resolved = profile.validate(loaded)
        self.assertEqual(resolved[profile.recipe_key(self.outline)], original[profile.recipe_key(self.outline)])
        self.assertEqual(resolved[profile.recipe_key(self.completion)], original[profile.recipe_key(self.completion)])
        final = resolved[profile.recipe_key(next_recipe)]
        self.assertEqual(final["stages"][0], original[profile.recipe_key(self.completion)]["stages"][0])
        self.assertEqual(final["stages"][1]["implementation"]["settings"]["gainMilliDb"], -9000)
        result = self.cli("--resolve", "--recipe", next_recipe["id"], next_recipe["revision"], "--plugin-inventory", str(INVENTORY))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["requirements"][0]["recipe"], ref(self.completion))

    def test_current_scope_does_not_accept_mixed_direct_outlines_or_partial_adaptation_kind(self):
        mixed = copy.deepcopy(self.document)
        mixed["recipes"][0]["stages"][1] = copy.deepcopy(self.completion["edits"][1]["stage"])
        with self.assertRaisesRegex(profile.InvalidPak, "schema"):
            profile.validate_structure(mixed)
        partial = copy.deepcopy(self.document)
        partial["recipes"][1]["completeness"] = "outline"
        with self.assertRaisesRegex(profile.InvalidPak, "schema"):
            profile.validate_structure(partial)


if __name__ == "__main__":
    unittest.main()
