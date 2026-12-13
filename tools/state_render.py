"""Explicit, bounded bridge from a selected validated state recipe to a trusted host."""

import hashlib
import json
from pathlib import Path
import struct
import math
import subprocess
import tempfile

if __package__:
    from .bundled_vst3 import module_path, prepare_bundle, select_variant
else:
    from bundled_vst3 import module_path, prepare_bundle, select_variant


def selected_stage(reconstructed, selected):
    chain = reconstructed[selected]["stages"]
    types = ("org.tonepak.vst3-component-state", "org.tonepak.vst3-component-state-parameter")
    if len(chain) != 1 or chain[0].get("implementation", {}).get("type") not in types or chain[0]["bypass"]:
        raise ValueError("offline adapter requires exactly one nonbypassed component-state stage")
    return chain[0]


def render_bundled_offline(document, reconstructed, selected, host, stimulus, output):
    stage = selected_stage(reconstructed, selected)
    source = stage["dependencySource"]
    owner = next(recipe for recipe in document["recipes"] if
                 (recipe["id"], recipe["revision"]) == (source["recipe"]["id"], source["recipe"]["revision"]))
    dependency = next(item for item in owner["dependencies"] if item["key"] == source["key"])
    variant = select_variant(document, dependency)
    identity = {key: variant[key] for key in ("classId", "version")}
    recipe = next(recipe for recipe in document["recipes"] if (recipe["id"], recipe["revision"]) == selected)
    resolution = {
        "status": "met",
        "recipe": {key: recipe[key] for key in ("id", "revision", "fingerprint")},
        "requirements": [{**source, "candidates": [{"status": "met",
                          "reason": "exact-plugin-version" if variant["version"] == dependency["authoredVersion"] else "accepted-plugin-version",
                          "matchedClass": identity}]}],
    }
    with prepare_bundle(document, variant) as bundle:
        receipt = render_offline(document, reconstructed, selected, resolution, host, bundle, stimulus, output)
    entry = next(entry for entry in variant["files"] if entry["path"] == module_path(variant))
    receipt["pak"] = {key: document[key] for key in ("id", "revision", "fingerprint")}
    receipt["plugin"] = {"source": "pak", "target": variant["target"], "bundle": variant["bundle"],
                         "moduleFingerprint": entry["fingerprint"], **identity}
    return receipt


def render_offline(document, reconstructed, selected, resolution, host, bundle, stimulus, output):
    stage = selected_stage(reconstructed, selected)
    if resolution["status"] != "met":
        raise ValueError("selected plugin inventory requirement is not met")
    source = stage["stateSource"]
    owner = next(recipe for recipe in document["recipes"] if (recipe["id"], recipe["revision"]) == (source["recipe"]["id"], source["recipe"]["revision"]))
    declaration = next(item for item in owner["files"] if item["key"] == source["key"])
    binding = (owner["id"], owner["revision"], owner["fingerprint"], source["key"])
    state = document.authored_files[binding]
    if len(state) != declaration["bytes"] or "sha256:" + hashlib.sha256(state).hexdigest() != declaration["fingerprint"]:
        raise ValueError("selected state bytes no longer match their declaration")
    requirement = next(item for item in resolution["requirements"] if item["key"] == stage["dependencySource"]["key"] and item["recipe"] == stage["dependencySource"]["recipe"])
    matches = [item for item in requirement["candidates"] if item["status"] == "met"]
    match = next((item for item in matches if item["reason"] == "exact-plugin-version"), matches[0])
    identity = {**match["matchedClass"]}
    if "factoryClassId" in match:
        identity["classId"] = match["factoryClassId"]
    helper = Path(host).expanduser().resolve(strict=True)
    plugin = Path(bundle).expanduser().resolve(strict=True)
    input_path = Path(stimulus).expanduser().resolve(strict=True)
    output_path = Path(output).expanduser().absolute()
    if not helper.is_file() or not plugin.is_dir() or not input_path.is_file() or input_path.stat().st_size != 131072:
        raise ValueError("trusted helper, plugin bundle and exactly 16384 stereo Float32 input frames are required")
    if output_path.exists() or output_path.is_symlink():
        raise ValueError("output must not already exist")
    data = input_path.read_bytes()
    if len(data) != 131072 or not all(math.isfinite(value) for value in struct.unpack("<32768f", data)):
        raise ValueError("stimulus must contain exactly 16384 finite stereo Float32 frames")
    stereo_profile = stage["implementation"]["version"] == "0.3-draft.1"
    processing = stage["implementation"]["settings"]["processing"]
    with tempfile.TemporaryDirectory(prefix="tonepak-state-") as temporary:
        temporary = Path(temporary)
        state_path = temporary / "component.bin"
        input_snapshot = temporary / "input.bin"
        state_path.write_bytes(state)
        input_snapshot.write_bytes(data)
        plan = {"protocol": "tonepak-vst3-offline-state-1", "mode": "restore", "bundle": str(plugin),
                "classId": identity["classId"], "version": identity["version"],
                "statePath": str(state_path), "stateBytes": len(state), "stateSha256": hashlib.sha256(state).hexdigest(),
                "inputPath": str(input_snapshot), "inputSha256": hashlib.sha256(data).hexdigest(), "outputPath": str(temporary / "rendered.raw")}
        if stage["implementation"]["type"] == "org.tonepak.vst3-component-state-parameter":
            plan["protocol"] = "tonepak-vst3-offline-state-parameter-1"
            plan["parameter"] = stage["implementation"]["settings"]["parameter"]
        if stage["implementation"]["version"] == "0.2-draft.1":
            plan["protocol"] = "tonepak-vst3-offline-state-parameter-zero-1" if "parameter" in plan else "tonepak-vst3-offline-state-zero-1"
        if stereo_profile:
            plan["protocol"] = "tonepak-vst3-offline-stereo-1"
            command = [str(helper), "render", plan["bundle"], plan["classId"], plan["version"],
                       plan["statePath"], plan["stateSha256"], plan["inputPath"], plan["inputSha256"],
                       plan["outputPath"], str(processing["latencySamples"]), str(processing["tailSamples"])]
        else:
            path = temporary / "plan.json"
            path.write_text(json.dumps(plan), encoding="utf-8")
            command = [str(helper), str(path)]
        stdout = temporary / "stdout.json"
        stderr = temporary / "stderr.txt"
        with stdout.open("wb") as out, stderr.open("wb") as err:
            result = subprocess.run(command, stdout=out, stderr=err, timeout=45)
        if stdout.stat().st_size > 1024 * 1024 or stderr.stat().st_size > 1024 * 1024:
            raise ValueError("native report exceeded bounds")
        facts = json.loads(stdout.read_text(encoding="utf-8"))
        if result.returncode or facts.get("outcome") != "passed":
            raise ValueError(f"native state render failed: {facts}")
        staged = temporary / "rendered.raw"
        if not staged.is_file() or staged.stat().st_size != 131072:
            raise ValueError("native output length differs")
        rendered = staged.read_bytes()
    if facts.get("protocol") != plan["protocol"] or facts.get("classId") != identity["classId"] or facts.get("version") != identity["version"]:
        raise ValueError("native class/version or protocol differs")
    if facts.get("stateRestored") is not True or facts.get("cleanupSucceeded") is not True or facts.get("deviceAccess") is not False or facts.get("editorCreated") is not False:
        raise ValueError("native restoration/cleanup/device-free evidence is incomplete")
    if facts.get("stateSha256") != plan["stateSha256"] or facts.get("inputSha256") != plan["inputSha256"] or facts.get("warmupBlocks") != 32 or facts.get("signalBlocks") != 128:
        raise ValueError("native bindings or finite processing profile differ")
    zero_profile = stage["implementation"]["version"] == "0.2-draft.1"
    if (facts.get("postActivationLatencySamples") != processing["latencySamples"]
            or facts.get("postActivationTailSamples") != processing["tailSamples"]
            or facts.get("processCallsCompleted") != 160 or facts.get("allProcessedSamplesFinite") is not True):
        raise ValueError("native processing observations differ")
    if stereo_profile and (facts.get("auxiliaryBusesInactive") is not True or facts.get("eventBusesInactive") is not True):
        raise ValueError("native inactive auxiliary/event bus evidence is incomplete")
    if zero_profile and (facts.get("eventInputBusCount") != 0 or facts.get("eventOutputBusCount") != 0):
        raise ValueError("native zero-event topology differs")
    if "parameter" in plan:
        observed = facts.get("parameter", {})
        if any(observed.get(key) != value for key, value in plan["parameter"].items()) or facts.get("parameterPointReads", 0) < 1 or facts.get("parameterOrdering") != "component-state-before-first-process-point":
            raise ValueError("native parameter identity, value, consumption or ordering differs")
        if observed.get("flags", 0) & 2 or not observed.get("flags", 0) & 1 or observed.get("normalizedValue") != plan["parameter"]["value"] / 1000000:
            raise ValueError("native parameter is not writable/automatable in the authored domain")
    samples = struct.unpack("<32768f", rendered)
    if not all(math.isfinite(value) for value in samples):
        raise ValueError("native output is nonfinite")
    if hashlib.sha256(rendered).hexdigest() != facts.get("outputSha256"):
        raise ValueError("native output hash differs")
    # Publish only after verification; native errors/timeouts never create this path.
    with output_path.open("xb") as stream:
        stream.write(rendered)
    return {"scope": "device-free-offline-state-render", "outcome": "passed",
            "recipe": resolution["recipe"], "state": {"key": source["key"], "bytes": len(state), "fingerprint": declaration["fingerprint"]},
            "hostFingerprint": "sha256:" + hashlib.sha256(helper.read_bytes()).hexdigest(),
            "output": str(output_path), "native": facts}
