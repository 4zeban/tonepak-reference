"""Device-free matching of explicitly trusted VST3 class metadata, never binaries."""

import hashlib
if __package__:
    from .bundled_vst3 import canonical_class_id
else:
    from bundled_vst3 import canonical_class_id

import json
import os
from pathlib import Path
import re
import stat

from jsonschema import Draft202012Validator

MAX_METADATA_BYTES = 1024 * 1024
MAX_TOTAL_METADATA_BYTES = 4 * MAX_METADATA_BYTES
MAX_METADATA_FILES = 16
if __package__:
    from .schema_source import load_schema
else:
    from schema_source import load_schema

SCHEMA = load_schema("tonepak-vst3-inventory-draft-1.schema.json")
VALIDATOR = Draft202012Validator(SCHEMA)
CID = re.compile(r"[0-9a-fA-F]{32}\Z")


def remove_trailing_commas(text):
    """Accommodate Steinberg-generated moduleinfo JSON without altering strings."""
    result, quoted, escaped = [], False, False
    for index, char in enumerate(text):
        if quoted:
            result.append(char)
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                quoted = False
        elif char == '"':
            quoted = True
            result.append(char)
        elif char == ",":
            following = index + 1
            while following < len(text) and text[following] in " \t\r\n":
                following += 1
            if following == len(text) or text[following] not in "]}":
                result.append(char)
        else:
            result.append(char)
    return "".join(result)


def unique_object(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("duplicate metadata key")
        value[key] = item
    return value


def check_tree(value, depth=0):
    if depth > 32:
        raise ValueError("metadata nesting exceeds 32 levels")
    if isinstance(value, str) and any(0xD800 <= ord(char) <= 0xDFFF for char in value):
        raise ValueError("surrogate code point in metadata")
    if isinstance(value, dict):
        for key, item in value.items():
            check_tree(key, depth + 1)
            check_tree(item, depth + 1)
    elif isinstance(value, list):
        for item in value:
            check_tree(item, depth + 1)


def reject_constant(token):
    raise ValueError(f"non-finite metadata value: {token}")


def module_classes(document):
    if not isinstance(document, dict) or not isinstance(document.get("Classes"), list) or len(document["Classes"]) > 256:
        raise ValueError("moduleinfo requires a bounded Classes array")
    result, seen = [], set()
    for entry in document["Classes"]:
        if not isinstance(entry, dict) or not isinstance(entry.get("Category"), str):
            raise ValueError("unverified module class category")
        if entry["Category"] != "Audio Module Class":
            continue
        identifier, version = entry.get("CID"), entry.get("Version")
        if not isinstance(identifier, str) or not CID.fullmatch(identifier):
            raise ValueError("unverified audio class ID")
        identifier = identifier.upper()
        if identifier in seen:
            raise ValueError("ambiguous duplicate audio class ID")
        seen.add(identifier)
        verified = isinstance(version, str) and 0 < len(version) <= 80
        result.append({"classId": identifier, "version": version if verified else None,
                       "verified": verified, "source": "vst3-moduleinfo"})
    return result


def inspect_metadata(moduleinfo=None, inventories=None):
    """Read only caller-supplied metadata, with raw provenance hashes and bounds."""
    inputs = [(path, "vst3-moduleinfo") for path in moduleinfo or []]
    inputs += [(path, "host-inventory") for path in inventories or []]
    if len(inputs) > MAX_METADATA_FILES:
        raise ValueError("at most 16 plugin metadata inputs are supported")
    result, total = [], 0
    for supplied, kind in inputs:
        receipt = {"path": str(supplied), "metadataKind": kind}
        try:
            path = Path(supplied).expanduser().resolve(strict=True)
            if not stat.S_ISREG(path.stat().st_mode):
                raise ValueError("metadata is not a regular file")
            descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0))
            with os.fdopen(descriptor, "rb") as stream:
                info = os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_METADATA_BYTES or total + info.st_size > MAX_TOTAL_METADATA_BYTES:
                    raise ValueError("metadata file or aggregate bound exceeded")
                data = stream.read(min(MAX_METADATA_BYTES, MAX_TOTAL_METADATA_BYTES - total) + 1)
            total += len(data)
            if len(data) > MAX_METADATA_BYTES or total > MAX_TOTAL_METADATA_BYTES:
                raise ValueError("metadata file or aggregate bound exceeded")
            receipt["metadataFingerprint"] = "sha256:" + hashlib.sha256(data).hexdigest()
            text = data.decode("utf-8")
            document = json.loads(remove_trailing_commas(text) if kind == "vst3-moduleinfo" else text,
                                  object_pairs_hook=unique_object, parse_constant=reject_constant)
            check_tree(document)
            if kind == "vst3-moduleinfo":
                receipt["classes"] = module_classes(document)
            else:
                error = next(VALIDATOR.iter_errors(document), None)
                if error:
                    raise ValueError(f"unverified host inventory: {error.message}")
                classes = document["entries"]
                if len({entry["classId"] for entry in classes}) != len(classes):
                    raise ValueError("ambiguous duplicate inventory class ID")
                receipt["classes"] = classes
                if "classIdContext" in document:
                    receipt["classIdContext"] = document["classIdContext"]
        except FileNotFoundError:
            receipt["missing"] = True
        except (OSError, RuntimeError, ValueError, RecursionError) as error:
            receipt["unknown"] = str(error)
        result.append(receipt)
    return result


def authored_policy(implementation):
    """The stage, not just its dependency, decides what constitutes a match."""
    kind = implementation.get("type")
    settings = implementation.get("settings", {})
    portable = (kind, implementation.get("version")) == ("org.tonepak.vst3-live-parameters", "0.2-draft.1")
    exact = portable or kind in ("org.tonepak.vst3-initial-live-state", "org.tonepak.vst3-song-state")
    return {"versionPolicy": "authored-version-only" if exact else "declared-compatibility",
            "portable": portable,
            **({"moduleSha256": settings["moduleSha256"]}
               if kind == "org.tonepak.vst3-live-parameters" and "moduleSha256" in settings else {})}


def version_check(dependency, policy, version):
    if version is None:
        return {"status": "unknown", "reason": "class-version-unknown"}
    if version == dependency["authoredVersion"]:
        return {"status": "met", "reason": "authored-version"}
    if policy == "authored-version-only":
        return {"status": "unmet", "reason": "authored-version-required"}
    if version in dependency.get("acceptedVersions", []):
        return {"status": "met", "reason": "explicitly-compatible-version"}
    return {"status": "unmet", "reason": "version-outside-declared-set"}


def module_check(expected, actual):
    if actual is None:
        return {"status": "unknown", "reason": "module-fingerprint-unknown"}
    if expected == actual:
        return {"status": "met", "reason": "module-fingerprint-matched"}
    return {"status": "unmet", "reason": "module-fingerprint-mismatch"}


def expected_inventory_class(dependency, portable, context):
    """Return one expected ID, or None if choosing an ID would guess the platform."""
    class_id = dependency["classId"]
    if context is None:
        return None if portable and "windowsRawClassId" in dependency else class_id
    if context["platform"] != "windows":
        return class_id
    factory_bytes = context["encoding"] == "factory-bytes"
    # This conversion is its own inverse.
    swap = lambda value: canonical_class_id(value, "windows-x86_64")
    if portable:
        if "windowsRawClassId" in dependency:
            override = dependency["windowsRawClassId"]
            return override if factory_bytes else swap(override)
        return swap(class_id) if factory_bytes else class_id
    return class_id if factory_bytes else swap(class_id)


def match_plugin(dependency, inventory, *, policy=None):
    if policy is None:
        policy = authored_policy({})
    if inventory is None:
        return {"status": "unknown", "reason": "no-plugin-inventory-supplied", "candidates": []}
    candidates = []
    for source in inventory:
        candidate = dict(source)
        context = source.get("classIdContext")
        if source.get("missing"):
            candidate.update(status="unmet", reason="missing-plugin-metadata")
        elif "unknown" in source:
            candidate.update(status="unknown", reason="unverified-plugin-metadata")
        else:
            class_id = expected_inventory_class(dependency, policy["portable"], context)
            matching = next((entry for entry in source["classes"] if entry["classId"] == class_id), None)
            if class_id is None:
                candidate.update(status="unknown", reason="class-id-context-unknown")
            elif matching and matching["verified"]:
                version = version_check(dependency, policy["versionPolicy"], matching["version"])
                candidate["checks"] = {"version": version}
                candidate["matchedClass"] = matching
                if context == {"platform": "windows", "encoding": "canonical-guid"}:
                    candidate["factoryClassId"] = canonical_class_id(matching["classId"], "windows-x86_64")
                reason = {
                    "authored-version": "exact-plugin-version",
                    "explicitly-compatible-version": "explicitly-compatible-plugin-version",
                    "version-outside-declared-set": "incompatible-plugin-version",
                }.get(version["reason"], version["reason"])
                candidate.update(status=version["status"], reason=reason)
                if version["status"] == "met" and "moduleSha256" in policy:
                    module = module_check(policy["moduleSha256"], matching.get("moduleSha256"))
                    candidate["checks"]["module"] = module
                    if module["status"] != "met":
                        candidate.update(module)
            elif matching or (source["metadataKind"] != "vst3-moduleinfo" and any(not entry["verified"] for entry in source["classes"])):
                candidate.update(status="unknown", reason="unverified-plugin-metadata")
            elif source["classes"]:
                candidate.update(status="unmet", reason="plugin-identity-mismatch")
            else:
                candidate.update(status="unmet", reason="missing-from-supplied-plugin-inventory")
        candidates.append(candidate)
    met = next((candidate for candidate in candidates if candidate["reason"] == "exact-plugin-version"), None)
    met = met or next((candidate for candidate in candidates if candidate["status"] == "met"), None)
    unknown = next((candidate for candidate in candidates if candidate["status"] == "unknown"), None)
    incompatible = next((candidate for candidate in candidates if candidate["reason"] in ("incompatible-plugin-version", "authored-version-required", "module-fingerprint-mismatch")), None)
    mismatch = next((candidate for candidate in candidates if candidate["reason"] == "plugin-identity-mismatch"), None)
    selected = met or unknown or incompatible or mismatch
    return {"status": selected["status"] if selected else "unmet",
            "reason": selected["reason"] if selected else "missing-from-supplied-plugin-inventory",
            "candidates": candidates}
