"""Bounded, device-free matching of explicitly supplied local cabinet IR files."""

import hashlib
import os
from pathlib import Path
import stat
import struct

if __package__:
    from . import bundled_ir, bundled_nam
    from .vst3 import authored_policy, inspect_metadata, match_plugin
else:
    import bundled_ir
    import bundled_nam
    from vst3 import authored_policy, inspect_metadata, match_plugin

MAX_CANDIDATES = 64
MAX_IR_BYTES = 16 * 1024 * 1024
MAX_INVENTORY_BYTES = 64 * 1024 * 1024


class UnsupportedWav(ValueError):
    pass


def wav_shape(data):
    """Inspect RIFF/WAVE PCM16/24/32 or IEEE float32, without rendering samples."""
    if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise UnsupportedWav("only RIFF/WAVE is supported")
    if struct.unpack_from("<I", data, 4)[0] + 8 != len(data):
        raise UnsupportedWav("RIFF extent disagrees with file length")
    offset, count = 12, 0
    fmt, sample_bytes = None, None
    while offset < len(data):
        count += 1
        if count > 1024 or offset + 8 > len(data):
            raise UnsupportedWav("excessive or incomplete WAV chunks")
        kind, size = struct.unpack_from("<4sI", data, offset)
        start, end = offset + 8, offset + 8 + size
        if end + size % 2 > len(data):
            raise UnsupportedWav("WAV chunk exceeds RIFF extent")
        if kind == b"fmt ":
            if fmt is not None or size < 16:
                raise UnsupportedWav("ambiguous or incomplete WAV format")
            fmt = struct.unpack_from("<HHIIHH", data, start)
        elif kind == b"data":
            if sample_bytes is not None:
                raise UnsupportedWav("multiple WAV data chunks are unsupported")
            sample_bytes = size
        offset = end + size % 2
    if fmt is None or sample_bytes is None:
        raise UnsupportedWav("WAV requires format and data chunks")
    encoding, channels, rate, byte_rate, block, bits = fmt
    if not ((encoding == 1 and bits in (16, 24, 32)) or (encoding == 3 and bits == 32)):
        raise UnsupportedWav("unsupported WAV encoding or sample width")
    if not 1 <= channels <= 8 or not 8000 <= rate <= 384000:
        raise UnsupportedWav("unsupported WAV channel count or sample rate")
    if block != channels * (bits // 8) or byte_rate != rate * block or not sample_bytes or sample_bytes % block:
        raise UnsupportedWav("inconsistent WAV frame layout")
    return {"encoding": "pcm" if encoding == 1 else "ieee-float", "channels": channels,
            "sampleRate": rate, "bitsPerSample": bits, "frames": sample_bytes // block}


def inspect_inventory(candidates, *, inspect_wav=True):
    """The caller supplies authority to read these paths; package hints supply none."""
    if len(candidates) > MAX_CANDIDATES:
        raise ValueError("at most 64 explicit candidate files are supported")
    inventory, total = [], 0
    for supplied in candidates:
        item = {"path": str(supplied)}
        try:
            path = Path(supplied).expanduser().resolve(strict=True)
            if not stat.S_ISREG(path.stat().st_mode):
                raise OSError("candidate is not a regular file")
            descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0))
            with os.fdopen(descriptor, "rb") as stream:
                info = os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode):
                    raise OSError("candidate is not a regular file")
                if info.st_size > MAX_IR_BYTES or total + info.st_size > MAX_INVENTORY_BYTES:
                    raise OSError("candidate or inventory byte limit exceeded")
                data = stream.read(min(MAX_IR_BYTES, MAX_INVENTORY_BYTES - total) + 1)
                if len(data) > MAX_IR_BYTES or total + len(data) > MAX_INVENTORY_BYTES:
                    raise OSError("candidate or inventory byte limit exceeded")
            total += len(data)
            item.update({"fingerprint": "sha256:" + hashlib.sha256(data).hexdigest(), "bytes": len(data)})
            if inspect_wav:
                try:
                    item["wav"] = wav_shape(data)
                except UnsupportedWav as error:
                    item["unsupported"] = str(error)
        except FileNotFoundError:
            item["missing"] = True
        except (OSError, RuntimeError, ValueError) as error:
            item["unknown"] = str(error)
        inventory.append(item)
    return inventory


def match_requirement(dependency, inventory):
    receipts = []
    cabinet = dependency["kind"] == "cabinet-ir"
    for candidate in inventory:
        receipt = dict(candidate)
        if not cabinet:
            receipt.pop("wav", None)
            receipt.pop("unsupported", None)
        if candidate.get("missing"):
            receipt.update(status="unmet", reason="missing")
        elif "unknown" in candidate:
            receipt.update(status="unknown", reason="unreadable-or-bounded")
        elif candidate["fingerprint"] != dependency["fingerprint"] or candidate["bytes"] != dependency["bytes"]:
            receipt.update(status="unmet", reason="mismatched-bytes")
        elif cabinet and "unsupported" in candidate:
            receipt.update(status="unknown", reason="unsupported-wav")
        elif cabinet and candidate["wav"] != dependency["wav"]:
            receipt.update(status="unmet", reason="mismatched-shape")
        else:
            receipt.update(status="met", reason="exact-local-match")
        receipts.append(receipt)
    if any(item["status"] == "met" for item in receipts):
        status, reason = "met", "exact-local-match"
    elif any(item["status"] == "unknown" for item in receipts):
        status, reason = "unknown", "inventory-incomplete-or-unsupported"
    elif any(item["reason"].startswith("mismatched") for item in receipts):
        status, reason = "unmet", "mismatched-in-supplied-inventory"
    else:
        status, reason = "unmet", "missing-from-supplied-inventory"
    return {"status": status, "reason": reason, "candidates": receipts}


def resolve_dependencies(document, reconstructed, selected, candidates=None, *, moduleinfo=None, plugin_inventories=None):
    """Match selected requirements to validated bundled assets or explicit local inventory."""
    recipes = {(recipe["id"], recipe["revision"]): recipe for recipe in document["recipes"]}
    recipe = recipes[selected]
    result = {"scope": "external-dependency-inventory", "recipe": {
        key: recipe[key] for key in ("id", "revision", "fingerprint")},
        "inventoryScope": "not-supplied" if candidates is None else "explicit-candidates",
        "status": "met", "requirements": [],
        "notAssessed": ["gear-availability", "processing-profile", "native-trust", "native-preparation"]}
    required = {}
    for stage in reconstructed[selected]["stages"]:
        sources = stage.get("dependencySources", [])
        if "dependencySource" in stage:
            sources = [*sources, stage["dependencySource"]]
        for source in sources:
            owner = source["recipe"]
            binding = (owner["id"], owner["revision"], source["key"])
            policy = authored_policy(stage.get("implementation", {}))
            group = (*binding, tuple(policy.items()))
            required.setdefault(group, []).append(stage["id"])
    # No external requirement means no reason or authority to inspect host files.
    if recipe["completeness"] == "outline":
        result["recipeCompleteness"] = "outline"
        if not required:
            result.update(status="unknown", reason="outline-has-no-complete-chain")
            return result
    dependencies = {(owner_id, revision, key): next(dep for dep in
                    recipes[(owner_id, revision)].get("dependencies", []) if dep["key"] == key)
                    for owner_id, revision, key, _policy in required}
    kinds = {dep["kind"] for dep in dependencies.values()}
    bundle_readers = {"cabinet-ir": bundled_ir, "nam-model": bundled_nam}
    assets = {binding: bundle_readers[dep["kind"]].find(document, dep)
              for binding, dep in dependencies.items() if dep["kind"] in bundle_readers}
    local_kinds = {dependencies[binding]["kind"] for binding, entry in assets.items() if entry is None}
    inventory = (inspect_inventory(candidates, inspect_wav="cabinet-ir" in local_kinds)
                 if local_kinds and candidates is not None else None)
    plugins = inspect_metadata(moduleinfo, plugin_inventories) if "plugin" in kinds and (moduleinfo is not None or plugin_inventories is not None) else None
    if "plugin" in kinds:
        result["pluginInventoryScope"] = "not-supplied" if plugins is None else "explicit-trusted-metadata"
    for (owner_id, revision, key, policy_items), stages in required.items():
        owner = recipes[(owner_id, revision)]
        dependency = dependencies[(owner_id, revision, key)]
        kind = dependency["kind"]
        fields = {
            "plugin": ("format", "classId", "authoredVersion"),
            "cabinet-ir": ("fingerprint", "bytes", "wav"),
            "nam-model": ("fingerprint", "bytes", "sampleRate"),
        }[kind]
        receipt = {"recipe": {field: owner[field] for field in ("id", "revision", "fingerprint")},
                   "key": key, "stages": stages,
                   "expected": {field: dependency[field] for field in fields}}
        if kind == "plugin":
            receipt["kind"] = "plugin"
            policy = dict(policy_items)
            receipt["expected"]["versionPolicy"] = policy["versionPolicy"]
            receipt["expected"]["acceptedVersions"] = (dependency.get("acceptedVersions", [])
                                                       if policy["versionPolicy"] != "authored-version-only" else [])
            if "windowsRawClassId" in dependency:
                receipt["expected"]["windowsRawClassId"] = dependency["windowsRawClassId"]
            if "moduleSha256" in policy:
                receipt["expected"]["moduleSha256"] = policy["moduleSha256"]
            receipt.update(match_plugin(dependency, plugins, policy=policy))
        else:
            bundled = assets[(owner_id, revision, key)]
            if kind == "nam-model":
                receipt["kind"] = kind
                reason = "matched-bundled-nam"
            else:
                reason = "matched-bundled-ir"
            if bundled is not None:
                receipt.update(status="met", reason=reason, source="pak", path=bundled["path"], candidates=[])
            else:
                receipt.update(match_requirement(dependency, inventory) if inventory is not None else
                               {"status": "unknown", "reason": "no-local-inventory-supplied", "candidates": []})
        result["requirements"].append(receipt)
    statuses = {requirement["status"] for requirement in result["requirements"]}
    result["status"] = "unmet" if "unmet" in statuses else "unknown" if "unknown" in statuses else "met"
    return result


# Preserve the existing host-facing IR entry point while sharing selection logic.
resolve_external_ir = resolve_dependencies
