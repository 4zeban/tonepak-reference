#!/usr/bin/env python3
"""Build and check detached Tonepak plug-in requirements before download."""

import argparse
import copy
import json
import os
from pathlib import Path
import stat
import sys

if __package__:
    from . import validate as profile
else:
    import validate as profile

if __package__:
    from .schema_source import load_schema
    from .vst3 import authored_policy, expected_inventory_class, module_check, version_check
else:
    from schema_source import load_schema
    from vst3 import authored_policy, expected_inventory_class, module_check, version_check

SCHEMA = load_schema("tonepak-plugin-compatibility-draft-1.schema.json")
REGISTRY = profile.REGISTRY.with_resource(SCHEMA["$id"], profile.Resource.from_contents(SCHEMA))
VALIDATORS = {
    kind: profile.Draft202012Validator({"$ref": f"{SCHEMA['$id']}#/$defs/{kind}"}, registry=REGISTRY)
    for kind in ("summary", "featureEvidence", "inventory")
}
SUMMARY_FORMAT = "tonepak-compatibility-summary-draft-1"
EVIDENCE_FORMAT = "tonepak-feature-evidence-draft-1"
UNBOUNDED_TAIL_SAMPLES = 4294967295
MAX_COMPARISONS = 32768
PROCESSING_FIELDS = ("mode", "sampleRate", "sampleFormat", "inputChannels", "outputChannels",
                     "eventInputBuses", "eventOutputBuses", "auxiliaryBuses", "eventBuses")


def reference(item):
    return {field: item[field] for field in ("id", "revision", "fingerprint")}


def choices(tone):
    return (tone["preferred"], *tone["fallbacks"], *tone["alternatives"])


def stage_requirements(stage, dependencies, files):
    """Project reconstructed, active stages using each binding's exact declaring recipe."""
    if stage.get("bypass", False):
        return
    implementation = stage.get("implementation", {})
    kind = implementation.get("type")
    settings = implementation.get("settings", {})
    sources = stage.get("dependencySources", [])
    if "dependencySource" in stage:
        sources = [stage["dependencySource"], *sources]
    for source in sources:
        dependency = dependencies[profile.file_binding(source["recipe"], source["key"])]
        if dependency["kind"] != "plugin":
            continue
        policy = authored_policy(implementation)
        requirement = {
            "stageId": stage["id"], "dependency": copy.deepcopy(dependency),
            "versionPolicy": policy["versionPolicy"],
            "features": {"coverage": "unknown", "required": []},
        }
        if "moduleSha256" in policy:
            requirement["moduleSha256"] = policy["moduleSha256"]
        if "gearRequirements" in stage:
            requirement["authoredGear"] = copy.deepcopy(stage["gearRequirements"])
        if implementation:
            requirement["implementation"] = {field: implementation[field] for field in ("type", "version")}
        if kind in profile.STATE_TYPES:
            state = stage["stateSource"]
            requirement["stateFingerprint"] = files[profile.file_binding(state["recipe"], state["key"])]
            requirement["processing"] = copy.deepcopy(settings["processing"])
        elif kind == profile.LIVE_PARAMETERS_TYPE:
            requirement["processing"] = {
                "mode": "realtime", "sampleRate": 48000, "sampleFormat": "float32",
                "inputChannels": 2, "outputChannels": 2, "latencySamples": 0,
                **copy.deepcopy(settings.get("processing", {})),
            }
        yield requirement


def attach_feature_evidence(recipes, evidence):
    profile.validate_structure(evidence, VALIDATORS["featureEvidence"])
    by_stage = {}
    for recipe in recipes:
        for plugin in recipe["plugins"]:
            key = profile.file_binding(recipe["recipe"], plugin["stageId"])
            by_stage.setdefault(key, []).append(plugin)
    seen = set()
    for entry in evidence["stages"]:
        key = profile.file_binding(entry["recipe"], entry["stageId"])
        matching = by_stage.get(key, [])
        if key in seen or len(matching) != 1:
            raise profile.InvalidPak("feature evidence must name one active plug-in stage in an exact offered recipe, once")
        seen.add(key)
        matching[0]["features"] = {**entry["features"], "required": sorted(entry["features"]["required"])}


def summarize(document, evidence=None):
    """Create portable requirements from a pak validated against its authored bytes."""
    return summarize_validated(document, profile.validate(document), evidence)


def summarize_validated(document, reconstructed, evidence=None):
    """Project requirements from this document and its existing validate() result."""
    tones = [{"id": tone["id"], "name": tone["name"], "preferred": reference(tone["preferred"]),
              "fallbacks": [reference(item) for item in tone.get("fallbacks", [])],
              "alternatives": [reference(item) for item in tone.get("alternatives", [])]}
             for tone in document["tones"]]
    offered = {profile.recipe_key(item) for tone in tones for item in choices(tone)}
    dependencies = {profile.file_binding(recipe, item["key"]): item
                    for recipe in document["recipes"] for item in recipe.get("dependencies", [])}
    files = {profile.file_binding(recipe, item["key"]): item["fingerprint"]
             for recipe in document["recipes"] for item in recipe.get("files", [])}
    recipes = []
    for recipe in document["recipes"]:
        key = profile.recipe_key(recipe)
        if key in offered:
            recipes.append({"recipe": reference(recipe), "completeness": recipe["completeness"],
                            **({"designedFor": copy.deepcopy(recipe["designedFor"])} if "designedFor" in recipe else {}),
                            "plugins": [item for stage in reconstructed[key]["stages"]
                                        for item in stage_requirements(stage, dependencies, files)]})
    if evidence is not None:
        attach_feature_evidence(recipes, evidence)
    return {"format": SUMMARY_FORMAT, "pak": reference(document), "tones": tones, "recipes": recipes}


def validate_summary(summary):
    profile.validate_structure(summary, VALIDATORS["summary"])
    recipes = {profile.recipe_key(item["recipe"]): item["recipe"] for item in summary["recipes"]}
    if len(recipes) != len(summary["recipes"]) or len({tone["id"] for tone in summary["tones"]}) != len(summary["tones"]):
        raise profile.InvalidPak("duplicate recipe or tone in compatibility summary")
    used = set()
    for tone in summary["tones"]:
        seen = set()
        for offer in choices(tone):
            key = profile.recipe_key(offer)
            if key in seen or recipes.get(key) != offer:
                raise profile.InvalidPak("compatibility offer must name a distinct exact recipe in the summary")
            seen.add(key)
        used.update(seen)
    if used != recipes.keys():
        raise profile.InvalidPak("compatibility summary contains an unoffered recipe")
    for recipe in summary["recipes"]:
        seen = set()
        for plugin in recipe["plugins"]:
            key = (plugin["stageId"], plugin["dependency"]["key"])
            if key in seen:
                raise profile.InvalidPak("duplicate stage dependency in compatibility summary")
            seen.add(key)
            profile.validate_block_choices(plugin.get("processing", {}), "compatibility summary")


def verify_summary(document, summary, *, reconstructed=None):
    """Verify archive-derived facts and the scope of any detached feature claims."""
    validate_summary(summary)
    evidence = {"format": EVIDENCE_FORMAT, "stages": [
        {"recipe": recipe["recipe"], "stageId": plugin["stageId"], "features": plugin["features"]}
        for recipe in summary["recipes"] for plugin in recipe["plugins"]
        if plugin["features"]["coverage"] != "unknown"
    ]}
    if reconstructed is None:
        reconstructed = profile.validate(document)
    if summarize_validated(document, reconstructed, evidence) != summary:
        raise profile.InvalidPak("compatibility summary does not match the downloaded pak")


def result(status, reason, **details):
    return {"status": status, "reason": reason, **details}


def combined_status(checks):
    statuses = {item["status"] for item in checks}
    if "unmet" in statuses:
        return "unmet"
    if "unknown" in statuses:
        return "unknown"
    return "met"


def check_version(requirement, version):
    return version_check(requirement["dependency"], requirement["versionPolicy"], version)


def check_features(requirement, availability):
    if requirement["coverage"] == "unknown":
        return result("unknown", "feature-requirements-unknown")
    available = set(availability.get("available", []))
    unavailable = set(availability.get("unavailable", []))
    features = []
    for identifier in requirement["required"]:
        if identifier in available:
            check = result("met", "feature-available")
        elif identifier in unavailable or availability.get("coverage") == "complete":
            check = result("unmet", "feature-unavailable")
        else:
            check = result("unknown", "feature-availability-unknown")
        features.append({"id": identifier, **check})
    status = combined_status(features)
    if status == "unmet":
        return result(status, "required-features-unavailable", features=features)
    if requirement["coverage"] == "partial":
        return result("unknown", "feature-requirements-incomplete", features=features)
    return result(status, "feature-availability-unknown" if status == "unknown" else "required-features-met",
                  features=features)


def check_processing(requirement, offered):
    if not requirement:
        return result("met", "no-declared-processing-profile")
    constraints = {key: requirement[key] for key in PROCESSING_FIELDS if key in requirement}
    missing = [key for key in constraints if key not in offered]
    mismatched = [key for key, value in constraints.items() if key in offered and offered[key] != value]
    if "blockFrames" in requirement:
        if "pluginBlockFrames" not in offered:
            missing.append("pluginBlockFrames")
        elif not any(profile.song_state_allows_block_size(requirement["blockFrames"], size)
                     for size in offered["pluginBlockFrames"]):
            mismatched.append("pluginBlockFrames")
    if requirement.get("latencySamples", 0) > 0:
        if "maximumLatencySamples" not in offered:
            missing.append("maximumLatencySamples")
        elif requirement["latencySamples"] > offered["maximumLatencySamples"]:
            mismatched.append("maximumLatencySamples")
    if requirement.get("tailSamples") == UNBOUNDED_TAIL_SAMPLES:
        if "acceptsUnboundedTail" not in offered:
            missing.append("acceptsUnboundedTail")
        elif not offered["acceptsUnboundedTail"]:
            mismatched.append("acceptsUnboundedTail")
    if mismatched:
        return result("unmet", "processing-profile-mismatch", mismatched=mismatched, missing=missing)
    if missing:
        return result("unknown", "processing-profile-incomplete", missing=missing)
    return result("met", "declared-processing-profile-met")


def effective_gear(requirement):
    """Use optional caller-supplied evidence without weakening authored requirements."""
    detached = requirement["features"]
    authored = requirement.get("authoredGear")
    if authored is None:
        return detached
    if authored["coverage"] == "complete" or detached["coverage"] == "unknown":
        return authored
    # Evidence that omits an authored requirement cannot claim complete coverage.
    required = set(authored["required"])
    supplied = set(detached["required"])
    coverage = "complete" if detached["coverage"] == "complete" and required <= supplied else "partial"
    return {"required": sorted(required | supplied), "coverage": coverage}


def assess_candidate(requirement, index, candidate):
    if not candidate["verified"]:
        return result("unknown", "class-metadata-unverified", index=index)
    checks = {
        "version": check_version(requirement, candidate.get("version")),
        "features": check_features(effective_gear(requirement), candidate.get("features", {})),
    }
    if "moduleSha256" in requirement:
        checks["module"] = module_check(requirement["moduleSha256"], candidate.get("moduleSha256"))
    return {"index": index, "status": combined_status(checks.values()), "checks": checks}


def inventory_class(requirement, inventory):
    return expected_inventory_class(requirement["dependency"],
                                    authored_policy(requirement.get("implementation", {}))["portable"],
                                    inventory.get("classIdContext"))


def assess_plugin(requirement, inventory, installed):
    class_id = requirement["dependency"]["classId"]
    match_id = inventory_class(requirement, inventory)
    entries = installed.get(match_id, [])
    complete = inventory.get("coverage") == "complete"
    candidates = [assess_candidate(requirement, index, entry) for index, entry in entries]
    if match_id is None:
        identity = result("unknown", "class-id-context-unknown")
    elif any(entry["verified"] for _, entry in entries):
        identity = result("met", "class-id-matched")
    elif entries:
        identity = result("unknown", "class-metadata-unverified")
    elif complete:
        identity = result("unmet", "class-not-installed")
    else:
        identity = result("unknown", "class-inventory-incomplete")
    statuses = {candidate["status"] for candidate in candidates}
    if "met" in statuses:
        availability = result("met", "candidate-requirements-met")
    elif match_id is None or "unknown" in statuses or not complete:
        availability = result("unknown", "candidate-compatibility-unknown")
    else:
        availability = result("unmet", "no-matching-candidate")
    processing = check_processing(requirement.get("processing", {}), inventory.get("processing", {}))
    return {"stageId": requirement["stageId"], "classId": class_id, "identity": identity,
            "processing": processing, "availability": availability, "candidates": candidates,
            "status": combined_status((identity, processing, availability))}


def check_summary(summary, inventory=None):
    """Compare declarations with a caller's snapshot without scanning or loading plug-ins."""
    validate_summary(summary)
    installed = {}
    if inventory is None:
        inventory = {}
    else:
        profile.validate_structure(inventory, VALIDATORS["inventory"])
        for index, entry in enumerate(inventory["entries"]):
            features = entry.get("features", {})
            if set(features.get("available", [])) & set(features.get("unavailable", [])):
                raise profile.InvalidPak("inventory contradicts itself about feature availability")
            installed.setdefault(entry["classId"], []).append((index, entry))
    comparisons = sum(
        max(1, len(installed.get(inventory_class(plugin, inventory), []))) * (1 + len(effective_gear(plugin)["required"]))
        for recipe in summary["recipes"] for plugin in recipe["plugins"]
    )
    if comparisons > MAX_COMPARISONS:
        raise profile.InvalidPak("compatibility assessment exceeds the candidate and feature comparison limit")
    assessments = []
    for recipe in summary["recipes"]:
        plugins = [assess_plugin(plugin, inventory, installed) for plugin in recipe["plugins"]]
        status = combined_status(plugins)
        assessment = {"recipe": recipe["recipe"], "status": status, "plugins": plugins}
        if recipe["completeness"] != "complete" and status == "met":
            assessment.update(status="unknown", reason="outline-has-no-complete-chain")
        assessments.append(assessment)
    return {"scope": "declared-plugin-compatibility", "pak": summary["pak"],
            "tones": summary["tones"], "recipes": assessments}


def stock_edition_view(summary, inventory):
    """Compare gear against one named stock snapshot, independently of playback."""
    checked = check_summary(summary, inventory)
    entries = inventory["entries"]
    if len({item["classId"] for item in entries}) != len(entries):
        raise profile.InvalidPak("a stock edition inventory must contain at most one entry per class")
    recipes = []
    for recipe, assessment in zip(summary["recipes"], checked["recipes"], strict=True):
        plugins = []
        for plugin in assessment["plugins"]:
            features = result("unknown", "stock-class-or-version-unknown")
            for candidate in plugin["candidates"]:
                checks = candidate.get("checks", {})
                if checks.get("version", {}).get("status") == "met":
                    features = checks["features"]
            plugins.append({"stageId": plugin["stageId"], "classId": plugin["classId"], **features})
        status = combined_status(plugins)
        if status == "unmet":
            label = "additional-gear-required"
        elif recipe["completeness"] != "complete" or status == "unknown":
            label = "unknown"
        elif not plugins:
            label = "no-plugin-requirements"
        else:
            label = "stock-tier-match"
        recipes.append({"recipe": recipe["recipe"], "status": label, "plugins": plugins})
    return {**checked, "scope": "stock-edition-gear", "recipes": recipes}


def load_json(path):
    descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0))
    with os.fdopen(descriptor, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise profile.InvalidPak("compatibility input must be a regular file")
        data = stream.read(profile.MAX_TOTAL_BYTES + 1)
    if len(data) > profile.MAX_TOTAL_BYTES:
        raise profile.InvalidPak("compatibility input exceeds 8 MiB")
    return profile.parse_json(data)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("summarize", help="derive declared plug-in requirements from a pak")
    build.add_argument("pak", type=Path)
    build.add_argument("--evidence", type=Path, help="exact stage feature evidence from the authoring workflow")
    check = commands.add_parser("check", help="compare a summary with a trusted host inventory")
    check.add_argument("summary", type=Path)
    check.add_argument("--inventory", type=Path)
    edition = commands.add_parser("edition", help="compare the declared gear against a stock edition snapshot")
    edition.add_argument("summary", type=Path)
    edition.add_argument("--inventory", type=Path, required=True)
    verify = commands.add_parser("verify", help="verify a summary's archive-derived facts after download")
    verify.add_argument("pak", type=Path)
    verify.add_argument("summary", type=Path)
    args = parser.parse_args()
    try:
        if args.command == "verify":
            verify_summary(profile.load_pak(args.pak), load_json(args.summary))
            return 0
        if args.command == "summarize":
            evidence = load_json(args.evidence) if args.evidence else None
            document = summarize(profile.load_pak(args.pak), evidence)
            validate_summary(document)
        else:
            inventory = load_json(args.inventory) if args.inventory else None
            compare = stock_edition_view if args.command == "edition" else check_summary
            document = compare(load_json(args.summary), inventory)
        data = json.dumps(document, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n"
        if len(data) > profile.MAX_TOTAL_BYTES:
            raise profile.InvalidPak("compatibility output exceeds 8 MiB")
        sys.stdout.buffer.write(data)
    except (OSError, profile.InvalidPak) as error:
        print(f"INVALID: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
