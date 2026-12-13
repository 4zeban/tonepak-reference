"""Stage replacement identity, exact owner scope, and selected requirements."""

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

ROOT = Path(__file__).resolve().parent.parent
EXAMPLE = ROOT / "examples/amp-replacement.tonepak"
INVENTORIES = ROOT / "examples/amp-replacement-inventories"
BASE_HASH = "sha256:4661f07a4bb9a6a89abf933e1d707ad9812368b59ea5c8711839524d2b75474b"


def ref(recipe):
    return {key: recipe[key] for key in ("id", "revision", "fingerprint")}


def seal(document):
    recipes = {}
    for recipe in document["recipes"]:
        if recipe["kind"] == "adaptation":
            recipe["base"] = ref(recipes[profile.recipe_key(recipe["base"])])
        recipe["fingerprint"] = profile.fingerprint(recipe)
        recipes[profile.recipe_key(recipe)] = recipe
    for tone in document["tones"]:
        tone["preferred"] = ref(recipes[profile.recipe_key(tone["preferred"])])
    for mapping in document.get("resources", []):
        mapping["recipe"] = ref(recipes[profile.recipe_key(mapping["recipe"])])
    document["fingerprint"] = profile.fingerprint(document)


class StageReplacementTests(unittest.TestCase):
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

    def resolve(self, tone, inventory, expected):
        result = self.cli("--resolve", "--tone", tone, "--plugin-inventory", str(inventory))
        self.assertEqual(result.returncode, 0 if expected == "met" else 1, result.stderr)
        receipt = json.loads(result.stdout)
        self.assertEqual(receipt["status"], expected)
        return receipt

    def test_full_replacement_keeps_id_order_ancestry_and_original_base(self):
        profile.Draft202012Validator.check_schema(profile.SCHEMA)
        original = copy.deepcopy(self.base)
        # Reconstruct the exact base alone, then within the full exchange, then again.
        standalone = copy.deepcopy(self.document)
        standalone["recipes"] = [standalone["recipes"][0]]
        standalone["tones"] = standalone["tones"][:1]
        standalone["resources"] = standalone["resources"][:1]
        seal(standalone)
        loaded = profile.load_directory(self.directory)
        before = profile.validate(standalone, authored_files=loaded.authored_files)[profile.recipe_key(self.base)]
        full = profile.validate(loaded)
        base = full[profile.recipe_key(self.base)]
        changed = full[profile.recipe_key(self.adaptation)]
        after = profile.validate(loaded)[profile.recipe_key(self.base)]
        self.assertEqual(before, base)
        self.assertEqual(base, after)
        self.assertEqual(loaded["recipes"][0], original)
        self.assertEqual(profile.fingerprint(original), BASE_HASH)
        self.assertEqual(self.adaptation["base"], ref(original))
        self.assertEqual(changed["ancestry"], [profile.recipe_key(self.base), profile.recipe_key(self.adaptation)])
        self.assertEqual([item["id"] for item in changed["stages"]], ["input-gain", "amp", "output-gain"])
        self.assertEqual(base["stages"][::2], changed["stages"][::2])
        amp = changed["stages"][1]
        self.assertEqual(amp["implementation"], self.adaptation["edits"][0]["stage"]["implementation"])
        self.assertNotIn("warmthMillionths", amp["implementation"]["settings"])
        for field in ("fileSources", "dependencySources"):
            self.assertEqual(amp[field][0]["recipe"], ref(self.adaptation))
            self.assertEqual(base["stages"][1][field][0]["recipe"], ref(self.base))
        self.assertEqual(self.cli().returncode, 0)
        canonical = self.cli("--canonical")
        self.assertEqual(canonical.returncode, 0, canonical.stderr)
        split = self.directory.parent / "split.tonepak"
        shutil.copytree(self.directory, split)
        (split / "tonepak.json").unlink()
        (split / "recipes").mkdir()
        paths = []
        for index, recipe in enumerate(self.document["recipes"]):
            path = f"recipes/recipe-{index}.json"
            (split / path).write_text(json.dumps(recipe) + "\n", encoding="utf-8")
            paths.append(path)
        manifest = {key: value for key, value in self.document.items() if key != "format"}
        manifest.update(layout="tonepak-manifest-draft-1", recipes=paths)
        (split / "manifest.yaml").write_text(profile.yaml.safe_dump(manifest), encoding="utf-8")
        result = subprocess.run([sys.executable, str(ROOT / "tools/validate.py"), str(split), "--canonical"], capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, canonical.stdout)

    def test_normal_cli_resolves_only_effective_new_or_old_amp(self):
        new = INVENTORIES / "synthetic-new-amp.json"
        old = INVENTORIES / "synthetic-old-amp.json"
        for tone, inventory, status, owner, class_id in (
            ("replacement", new, "met", self.adaptation, "B" * 32),
            ("base", new, "unmet", self.base, "A" * 32),
            ("base", old, "met", self.base, "A" * 32),
            ("replacement", old, "unmet", self.adaptation, "B" * 32),
        ):
            with self.subTest(tone=tone, inventory=inventory.name):
                receipt = self.resolve(tone, inventory, status)
                self.assertEqual(len(receipt["requirements"]), 1)
                need = receipt["requirements"][0]
                self.assertEqual(need["recipe"], ref(owner))
                self.assertEqual(need["expected"]["classId"], class_id)
                self.assertEqual(need["stages"], ["amp"])
        supported = ("--supported-type", "org.tonepak.gain", "0.1-draft.1", "--supported-type", "org.example.amp-b", "1")
        passed = self.cli("--check-types", "--tone", "replacement", *supported)
        failed = self.cli("--check-types", "--tone", "base", *supported)
        self.assertEqual(passed.returncode, 0, passed.stderr)
        self.assertEqual(failed.returncode, 1)
        self.assertIn(b"UNSUPPORTED TYPE: org.example.amp-a @ 1", failed.stderr)

    def test_unaffected_stage_retains_base_owned_shared_dependency(self):
        shared = copy.deepcopy(self.base["dependencies"][0])
        shared.update(key="shared", name="Fictional shared requirement", classId="C" * 32)
        self.base["dependencies"].append(shared)
        self.base["stages"][1]["implementation"]["dependencyKeys"].append("shared")
        self.base["stages"].append(dict(id="shared-stage", name="Unchanged stage", bypass=False,
            implementation=dict(type="org.example.shared-stage", version="1", settings={}, fileKeys=[], dependencyKeys=["shared"])))
        self.write()
        result = self.resolve("replacement", INVENTORIES / "synthetic-new-amp.json", "unmet")
        self.assertEqual([need["expected"]["classId"] for need in result["requirements"]], ["B" * 32, "C" * 32])
        self.assertEqual(result["requirements"][1]["recipe"], ref(self.base))
        self.assertEqual(result["requirements"][1]["stages"], ["shared-stage"])
        inventory = json.loads((INVENTORIES / "synthetic-new-amp.json").read_text())
        inventory["entries"].append(dict(classId="C" * 32, version="1.0.0", verified=True, source="factory-class-info"))
        path = self.directory / "synthetic-new-and-shared.json"
        path.write_text(json.dumps(inventory) + "\n")
        self.resolve("replacement", path, "met")

    def test_replacement_uses_known_preset_type_and_ordered_later_edit(self):
        data = b'{"format":"tonepak-gain-preset-draft-1","gainMilliDb":-9000}\n'
        (self.directory / "presets/amp-b.json").write_bytes(data)
        self.adaptation["files"][0].update(bytes=len(data), fingerprint=profile.file_fingerprint(data))
        self.adaptation.pop("dependencies")
        stage = self.adaptation["edits"][0]["stage"]
        stage.pop("roles")
        stage.update(name="Replacement gain", bypass=True)
        stage["implementation"] = dict(type="org.tonepak.gain-preset", version="0.1-draft.1", settings=dict(presetKey="amp-preset"))
        self.adaptation["edits"].append(dict(op="set-parameter", stageId="amp", parameter="gainMilliDb", value=-4500))
        self.write()
        loaded = profile.load_directory(self.directory)
        result = profile.validate(loaded)[profile.recipe_key(self.adaptation)]["stages"][1]
        self.assertEqual(result["implementation"]["settings"]["gainMilliDb"], -4500)
        self.assertEqual(result["presetSource"]["recipe"], ref(self.adaptation))
        self.assertNotIn("roles", result)
        self.assertNotIn("fileSources", result)
        self.assertNotIn("dependencySources", result)
        self.assertEqual((result["name"], result["bypass"]), ("Replacement gain", True))
        self.assertEqual(self.cli().returncode, 0)

    def test_bad_targets_and_malformed_standard_replacement_fail(self):
        initial = copy.deepcopy(self.document)
        for failure in ("missing", "conflicting", "malformed"):
            with self.subTest(failure=failure):
                self.document = copy.deepcopy(initial)
                edit = self.document["recipes"][1]["edits"][0]
                if failure == "missing":
                    edit["stageId"] = edit["stage"]["id"] = "absent"
                elif failure == "conflicting":
                    edit["stage"]["id"] = "renamed-amp"
                else:
                    edit["stage"]["implementation"]["type"] = "org.tonepak.gain"
                self.write()
                result = self.cli()
                self.assertEqual(result.returncode, 1)
                expected = {"missing": b"edit target missing", "conflicting": b"replacement stage ID must equal", "malformed": b"schema"}[failure]
                self.assertIn(expected, result.stderr)

    def test_replacement_cannot_borrow_base_keys_and_verifies_new_bytes(self):
        original = copy.deepcopy(self.document)
        for field in ("files", "dependencies"):
            with self.subTest(field=field):
                self.document = copy.deepcopy(original)
                self.document["recipes"][1].pop(field)
                if field == "files":
                    self.document["resources"] = self.document["resources"][:1]
                self.write()
                result = self.cli()
                self.assertEqual(result.returncode, 1)
                self.assertIn(b"declarations disagree", result.stderr)
        self.document = original
        self.write()
        path = self.directory / "presets/amp-b.json"
        path.write_bytes(path.read_bytes() + b"\n")
        result = self.cli()
        self.assertEqual(result.returncode, 1)
        self.assertIn(b"authored file fingerprint mismatch", result.stderr)


if __name__ == "__main__":
    unittest.main()
