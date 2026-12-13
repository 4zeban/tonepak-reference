"""Exchange behavior, integrity failures, and a few decoder/resource boundaries."""

import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tools import validate as profile

ROOT = Path(__file__).resolve().parent.parent


def seal(document):
    """Recalculate deliberately edited fixtures in base-first order."""
    known = {}
    for recipe in document["recipes"]:
        if recipe["kind"] == "adaptation":
            base = known.get(profile.recipe_key(recipe["base"]))
            if base:
                recipe["base"]["fingerprint"] = base["fingerprint"]
        recipe["fingerprint"] = profile.fingerprint(recipe)
        known[profile.recipe_key(recipe)] = recipe
    for tone in document["tones"]:
        target = known.get(profile.recipe_key(tone["preferred"]))
        if target:
            tone["preferred"]["fingerprint"] = target["fingerprint"]
    document["fingerprint"] = profile.fingerprint(document)


class ExchangeTests(unittest.TestCase):
    def setUp(self):
        self.pak = profile.load_directory(ROOT / "examples/night-signal.tonepak")

    def test_schema_is_valid_and_examples_exchange(self):
        profile.Draft202012Validator.check_schema(profile.SCHEMA)
        chains = profile.validate(self.pak)
        base, child = self.pak["recipes"]
        base_chain = chains[profile.recipe_key(base)]["stages"]
        child_result = chains[profile.recipe_key(child)]
        self.assertEqual(base_chain[0]["implementation"]["settings"]["gainMilliDb"], -6000)
        self.assertEqual(child_result["stages"][0]["implementation"]["settings"]["gainMilliDb"], -3000)
        self.assertEqual(child_result["stages"][0]["id"], base_chain[0]["id"])
        self.assertEqual(child_result["ancestry"], [profile.recipe_key(base), profile.recipe_key(child)])
        self.assertEqual([base["toners"][0]["name"], child["toners"][0]["name"]], ["Jules", "Mira"])

    def test_outline_only_and_unoffered_base_are_valid(self):
        outline = profile.load_directory(ROOT / "examples/minimal.tonepak")
        self.assertEqual(len(profile.validate(outline)), 1)
        self.assertEqual(outline["tones"], [])
        self.pak["tones"] = self.pak["tones"][1:]
        seal(self.pak)
        self.assertEqual(len(profile.validate(self.pak)), 2)

    def test_adaptation_can_be_a_base(self):
        child = copy.deepcopy(self.pak["recipes"][1])
        child["id"] = "urn:example:recipe:quieter-chorus"
        child["base"] = {key: self.pak["recipes"][1][key] for key in ("id", "revision", "fingerprint")}
        child["edits"][0]["value"] = -9000
        self.pak["recipes"].append(child)
        seal(self.pak)
        result = profile.validate(self.pak)[profile.recipe_key(child)]
        self.assertEqual(len(result["ancestry"]), 3)
        self.assertEqual(result["stages"][0]["implementation"]["settings"]["gainMilliDb"], -9000)

    def test_reformatting_and_directory_move_preserve_fingerprints(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "tonepak.json"
            path.write_text(json.dumps(self.pak, sort_keys=True, ensure_ascii=True), encoding="utf-8")
            moved = profile.load_directory(temporary)
            profile.validate(moved)
            self.assertEqual(profile.fingerprint(moved), self.pak["fingerprint"])

    def test_canonical_vector_and_recipe_identity_independent_of_pak(self):
        self.assertEqual(profile.canonical_bytes({"z": "é/\n", "a": -2}), b'{"a":-2,"z":"\xc3\xa9/\\n"}')
        self.assertEqual(profile.fingerprint({}), "sha256:44136fa355b3678a1146ad16f7e8649e94fb4fc21fe77e8310c060f61caaff8a")
        before = self.pak["recipes"][0]["fingerprint"]
        self.pak["name"] = "Another curation"
        self.assertEqual(profile.fingerprint(self.pak["recipes"][0]), before)
        self.assertNotEqual(profile.fingerprint(self.pak), self.pak["fingerprint"])

    def test_changed_authored_content_fails_integrity(self):
        self.pak["recipes"][0]["stages"][0]["implementation"]["settings"]["gainMilliDb"] = -7000
        with self.assertRaisesRegex(profile.InvalidPak, "recipe fingerprint mismatch"):
            profile.validate(self.pak)

    def test_missing_base_is_not_filled_by_a_pointer(self):
        self.pak["recipes"] = self.pak["recipes"][1:]
        self.pak["tones"] = self.pak["tones"][1:]
        seal(self.pak)
        with self.assertRaisesRegex(profile.InvalidPak, "missing exact recipe"):
            profile.validate(self.pak)

    def test_exact_reference_mismatch_and_missing_tone_target(self):
        self.pak["tones"][0]["preferred"]["fingerprint"] = self.pak["recipes"][1]["fingerprint"]
        self.pak["fingerprint"] = profile.fingerprint(self.pak)
        with self.assertRaisesRegex(profile.InvalidPak, "conflicting recipe fingerprint"):
            profile.validate(self.pak)
        self.pak["tones"][0]["preferred"]["id"] = "urn:example:recipe:absent"
        self.pak["fingerprint"] = profile.fingerprint(self.pak)
        with self.assertRaisesRegex(profile.InvalidPak, "missing exact recipe"):
            profile.validate(self.pak)

    def test_edit_target_must_exist(self):
        self.pak["recipes"][1]["edits"][0]["stageId"] = "missing-stage"
        seal(self.pak)
        with self.assertRaisesRegex(profile.InvalidPak, "edit target missing"):
            profile.validate(self.pak)

    def test_duplicate_logical_ids_are_rejected(self):
        for kind in ("recipe", "tone", "stage"):
            with self.subTest(kind=kind):
                pak = copy.deepcopy(self.pak)
                if kind == "recipe":
                    pak["recipes"].append(copy.deepcopy(pak["recipes"][0]))
                elif kind == "tone":
                    pak["tones"].append(copy.deepcopy(pak["tones"][0]))
                else:
                    pak["recipes"][0]["stages"].append(copy.deepcopy(pak["recipes"][0]["stages"][0]))
                seal(pak)
                with self.assertRaisesRegex(profile.InvalidPak, "duplicate"):
                    profile.validate(pak)

    def test_cycle_is_rejected_by_semantic_layer(self):
        # A cyclic exact-hash graph cannot normally be authored with SHA-256.
        # Exercise reconstruction directly with deliberately inconsistent hashes.
        child = self.pak["recipes"][1]
        child["base"] = {key: child[key] for key in ("id", "revision", "fingerprint")}
        with self.assertRaisesRegex(profile.InvalidPak, "ancestry cycle"):
            profile.reconstruct(self.pak)

    def test_unsupported_types_and_incomplete_complete_recipes_fail_schema(self):
        for mutation in ("type", "completeness"):
            with self.subTest(mutation=mutation):
                pak = copy.deepcopy(self.pak)
                if mutation == "type":
                    pak["recipes"][0]["stages"][0]["implementation"]["type"] = "org.example.unknown"
                else:
                    del pak["recipes"][0]["stages"][0]["implementation"]
                with self.assertRaisesRegex(profile.InvalidPak, "schema"):
                    profile.validate(pak)

    def test_decoder_and_manifest_boundaries(self):
        bad_documents = ['{"a":1,"a":2}', '{"a":1.0}', '{"a":1e0}', '{"a":NaN}', '{"a":"\\ud800"}', '[' * 34 + '0' + ']' * 34]
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "tonepak.json"
            for text in bad_documents:
                with self.subTest(text=text):
                    path.write_text(text, encoding="utf-8")
                    with self.assertRaises(profile.InvalidPak):
                        profile.load_directory(temporary)
            path.write_bytes(b" " * (profile.MAX_BYTES + 1))
            with self.assertRaisesRegex(profile.InvalidPak, "1 MiB"):
                profile.load_directory(temporary)
            path.unlink()
            path.symlink_to(ROOT / "examples/night-signal.tonepak/tonepak.json")
            with self.assertRaisesRegex(profile.InvalidPak, "symlink"):
                profile.load_directory(temporary)


if __name__ == "__main__":
    unittest.main()
