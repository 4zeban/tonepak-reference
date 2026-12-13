"""Portable discovery and gear claims follow the exact authored edition."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from examples.validation_depth import run as demo
from tools import compatibility as compat, validate as spec
from tools.pack import pack_directory
from tools.unpack import unpack_archive
from vst3_fixtures import make_fixture, reference


GEAR = {"coverage": "complete", "required": ["amp:extended"]}
DESIGNED = [{"publisher": "Example Studio", "family": "Unrelated Suite", "variant": "Max"}]


def seal(document):
    refs = {}
    for recipe in document["recipes"]:
        if "base" in recipe:
            recipe["base"] = refs[spec.recipe_key(recipe["base"])]
        recipe["fingerprint"] = spec.fingerprint(recipe)
        refs[spec.recipe_key(recipe)] = reference(recipe)
    for tone in document["tones"]:
        tone["preferred"] = refs[spec.recipe_key(tone["preferred"])]
        for field in ("fallbacks", "alternatives"):
            if field in tone:
                tone[field] = [refs[spec.recipe_key(r)] for r in tone[field]]
    for resource in document.get("resources", []):
        resource["recipe"] = refs[spec.recipe_key(resource["recipe"])]
    document["fingerprint"] = spec.fingerprint(document)
    return document


class AuthoredCompatibilityTests(unittest.TestCase):
    def setUp(self):
        self.document = json.loads((demo.PAK / "tonepak.json").read_text())
        self.base = self.document["recipes"][0]
        self.base["designedFor"] = copy.deepcopy(DESIGNED)
        self.stage = self.base["stages"][0]
        self.stage["gearRequirements"] = copy.deepcopy(GEAR)
        self.inventory = demo.inventory(demo.AMPS)
        self.inventory["entries"][0]["features"] = dict(coverage="complete", available=["amp:extended"],
                                                       unavailable=[], source="fictional-inventory")

    def test_labels_are_fingerprinted_but_never_used_for_matching(self):
        seal(self.document)
        rebuilt = spec.validate(self.document)
        summary = compat.summarize_validated(self.document, rebuilt)
        row = summary["recipes"][0]
        self.assertEqual(row["designedFor"], DESIGNED)
        self.assertEqual(row["plugins"][0]["authoredGear"], GEAR)
        self.assertEqual(spec.catalog_view(self.document, rebuilt)["recipes"][0]["authoredMetadata"]["designedFor"], DESIGNED)
        checked = compat.check_summary(summary, self.inventory)
        self.assertEqual(checked["recipes"][0]["status"], "met")
        self.assertEqual(checked["recipes"][1]["status"], "unknown")
        renamed = copy.deepcopy(summary)
        renamed["recipes"][0]["designedFor"] = [{"publisher": "Anything", "family": "Different"}]
        self.assertEqual(compat.check_summary(renamed, self.inventory), checked)
        with self.assertRaisesRegex(spec.InvalidPak, "does not match"):
            compat.verify_summary(self.document, renamed)
        self.base["designedFor"] = renamed["recipes"][0]["designedFor"]
        with self.assertRaisesRegex(spec.InvalidPak, "fingerprint mismatch"):
            spec.validate(self.document)

    def test_detached_claim_cannot_clear_authored_requirement(self):
        seal(self.document)
        evidence = {"format": compat.EVIDENCE_FORMAT, "stages": [{
            "recipe": reference(self.base), "stageId": "amp",
            "features": {"coverage": "complete", "required": [], "source": "external-test"}}]}
        self.inventory["entries"][0]["features"]["available"] = []
        for coverage in ("complete", "partial"):
            with self.subTest(coverage=coverage):
                self.stage["gearRequirements"]["coverage"] = coverage
                seal(self.document)
                evidence["stages"][0]["recipe"] = reference(self.base)
                summary = compat.summarize(self.document, evidence)
                compat.verify_summary(self.document, summary)
                self.assertEqual(compat.check_summary(summary, self.inventory)["recipes"][0]["status"], "unmet")
                expected = {} if coverage == "complete" else {"coverage": "partial"}
                merged = compat.effective_gear(summary["recipes"][0]["plugins"][0])
                self.assertEqual(merged, {"required": ["amp:extended"], "coverage": "complete", **expected})
        summary["recipes"][0]["plugins"][0]["authoredGear"]["required"] = []
        with self.assertRaisesRegex(spec.InvalidPak, "does not match"):
            compat.verify_summary(self.document, summary)

    def test_explicit_empty_is_distinct_from_unknown_and_gear_needs_a_plugin(self):
        self.stage["gearRequirements"] = {"coverage": "complete", "required": []}
        self.assertEqual(compat.check_summary(compat.summarize(seal(self.document)), self.inventory)["recipes"][0]["status"], "met")
        self.base.pop("dependencies")
        self.stage["implementation"] = dict(type="org.tonepak.gain", version="0.1-draft.1", settings={"gainMilliDb": 0})
        with self.assertRaisesRegex(spec.InvalidPak, "exactly one plug-in"):
            spec.validate(seal(self.document))

    def test_archive_roundtrip_preserves_requirements_and_identity(self):
        seal(self.document)
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            source = root / "source"
            source.mkdir()
            (source / "tonepak.json").write_text(json.dumps(self.document))
            archive = root / "fixture.tonepak"
            pack_directory(source, archive)
            unpack_archive(archive, root / "unpacked")
            loaded = spec.load_pak(root / "unpacked")
            self.assertEqual(compat.summarize(loaded), compat.summarize(self.document))
            self.assertEqual(loaded["fingerprint"], self.document["fingerprint"])

    def test_native_edit_clears_or_reaffirms_gear_without_rewriting_base(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            document = make_fixture(root, b"synthetic component state")
            base = document["recipes"][0]
            base["stages"][0]["gearRequirements"] = copy.deepcopy(GEAR)
            base["designedFor"] = copy.deepcopy(DESIGNED)
            edit = dict(op="set-vst3-parameter", stageId="processor", nativeId=42,
                        domain="normalized-millionths", value=1000000)
            adaptation = dict(kind="adaptation", id="urn:example:recipe:gear-edit", revision="1",
                              name="Changed model", toners=[], completeness="complete", base=reference(base), edits=[edit])
            document["recipes"].append(adaptation)
            seal(document)
            document["tones"][0]["fallbacks"] = [reference(adaptation)]
            for declaration in (None, {"coverage": "complete", "required": ["amp:new-model"]}):
                with self.subTest(declaration=declaration):
                    if declaration is not None:
                        edit["gearRequirements"] = declaration
                    seal(document)
                    (root / "tonepak.json").write_text(json.dumps(document))
                    loaded = spec.load_pak(root)
                    rebuilt = spec.validate(loaded)
                    self.assertEqual(rebuilt[spec.recipe_key(base)]["stages"][0]["gearRequirements"], GEAR)
                    self.assertEqual(rebuilt[spec.recipe_key(adaptation)]["stages"][0].get("gearRequirements"), declaration)
                    row = compat.summarize_validated(loaded, rebuilt)["recipes"][1]
                    self.assertEqual(row["plugins"][0].get("authoredGear"), declaration)
                    self.assertNotIn("designedFor", row)

    def test_move_retains_gear_replace_drops_it_and_bypass_does_not_report_it(self):
        tone = self.document["tones"][0]
        self.base["stages"].append(dict(id="gain", name="Gain", bypass=False,
                                        implementation=dict(type="org.tonepak.gain", version="0.1-draft.1",
                                                            settings={"gainMilliDb": 0})))
        seal(self.document)
        moved = dict(kind="adaptation", id="urn:example:recipe:moved-gear", revision="1",
                     name="Moved amp", toners=[], completeness="complete", base=reference(self.base),
                     edits=[dict(op="move-stage", stageId="amp", position={"after": "gain"})])
        replacement = dict(kind="adaptation", id="urn:example:recipe:replaced-gear", revision="1",
                           name="Replaced amp", toners=[], completeness="complete", base=reference(self.base),
                           edits=[dict(op="replace-stage", stageId="amp", stage={
                               **copy.deepcopy(self.base["stages"][1]), "id": "amp"})])
        for recipe in (moved, replacement):
            recipe["fingerprint"] = spec.fingerprint(recipe)
            self.document["recipes"].append(recipe)
            tone["fallbacks"].append(reference(recipe))
        seal(self.document)
        rebuilt = spec.validate(self.document)
        self.assertEqual(rebuilt[spec.recipe_key(moved)]["stages"][-1]["gearRequirements"], GEAR)
        self.assertNotIn("gearRequirements", rebuilt[spec.recipe_key(replacement)]["stages"][0])
        self.stage["bypass"] = True
        summary = compat.summarize(seal(self.document))
        self.assertEqual(summary["recipes"][0]["plugins"], [])
        self.assertEqual(summary["recipes"][2]["plugins"], [])

    def test_unavailable_authored_gear_blocks_preparation_without_a_sidecar(self):
        self.inventory["entries"][0]["features"]["available"] = []
        with tempfile.TemporaryDirectory() as work:
            pak = Path(work)
            (pak / "tonepak.json").write_text(json.dumps(seal(self.document)))
            with mock.patch.object(demo, "inventory", return_value=self.inventory), mock.patch.object(
                demo, "prepare", wraps=demo.prepare
            ) as prepare:
                report = demo.run("deep", pak)
            preferred, fallback = report["preparation"]
            self.assertEqual(preferred, {"recipe": self.base["id"], "status": "not-prepared",
                                         "reason": "declared-requirement-unmet"})
            assessment = report["declaredCompatibility"]["recipes"][0]["plugins"][0]["candidates"][0]
            self.assertEqual(assessment["checks"]["features"]["reason"], "required-features-unavailable")
            prepare.assert_called_once()
            self.assertEqual(prepare.call_args.args[0], spec.recipe_key(self.document["tones"][0]["fallbacks"][0]))
            self.assertEqual(fallback["status"], "prepared")
            self.assertEqual(report["selected"], self.document["tones"][0]["fallbacks"][0])
