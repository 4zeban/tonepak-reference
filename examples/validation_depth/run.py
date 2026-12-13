"""Compare three host policies and an optional override with fictional processors."""
import argparse
import json
from pathlib import Path

from tools import compatibility as compat, validate as spec

PAK = Path(__file__).with_name("two-amps.tonepak")
PROCESSING = dict(mode="realtime", sampleRate=48000, sampleFormat="float32",
                  inputChannels=2, outputChannels=2, pluginBlockFrames=[64])
AMPS = {
    # The current Amp A still reports the expected class/version but lacks control 20.
    "A" * 32: dict(version="1.0", build="demo-amp-a-101", controls={21}),
    "B" * 32: dict(version="1.0", build="demo-amp-b-201", controls={20}),
}


def inventory(amps):
    return dict(format="tonepak-compatibility-inventory-draft-1", coverage="complete",
                processing=PROCESSING, entries=[
                    dict(classId=class_id, version=amp["version"], verified=True,
                         source="factory-class-info") for class_id, amp in amps.items()
                ])


def prepare(key, rebuilt, document, amps, *, allow_version_mismatch=False):
    """Simulated preparation: no native binaries, device calls, or licensing API."""
    stage, = rebuilt[key]["stages"]
    impl = stage["implementation"]
    info = {"stage": stage["id"], "recipe": key[0]}
    if impl["type"] != spec.LIVE_PARAMETERS_TYPE:
        return {**info, "status": "not-prepared", "reason": "unsupported-stage"}
    source = stage["dependencySource"]
    dep, = (dep for recipe in document["recipes"] if spec.recipe_key(recipe) == spec.recipe_key(source["recipe"])
            for dep in recipe["dependencies"] if dep["key"] == source["key"])
    amp = amps.get(dep["classId"])
    if amp is None or (not allow_version_mismatch and amp["version"] != dep["authoredVersion"]):
        return {**info, "status": "not-prepared", "reason": "no-declared-match"}
    # Only the two built-in, trusted test doubles can run. No executable can be
    # injected by a pak. The fixture's portable profile supplies the stereo contract.
    info.update(build=amp["build"], classId=dep["classId"], version=amp["version"])
    settings = impl["settings"]
    if settings["initialState"] != "factory-default":
        return {**info, "status": "not-prepared", "reason": "unsupported-starting-state"}
    for assignment in settings["parameters"]:
        if assignment["id"] not in amp["controls"]:
            return {**info, "status": "failed", "reason": "parameter-not-present",
                    "parameterId": assignment["id"]}
    return {**info, "status": "prepared"}


def probe(prepared, rebuilt, key):
    """Process a bounded synthetic stereo block through the toy gain model."""
    stage, = rebuilt[key]["stages"]
    assignment = stage["implementation"]["settings"]["parameters"][0]
    gain = float(assignment["normalizedValue"])
    frames = PROCESSING["pluginBlockFrames"][0]
    block = [(.5, -.25)] + [(0., 0.)] * (frames - 1)
    output = [(left * gain, right * gain) for left, right in block]
    return {**prepared, "probe": {"frames": len(output), "peak": max(abs(x) for frame in output for x in frame)}}


def run(mode, path=PAK):
    amps = AMPS
    document = spec.load_pak(path)
    rebuilt = spec.validate(document)
    tone, = document["tones"]
    choices = [tone["preferred"], *tone.get("fallbacks", [])]
    report = {"mode": mode, "backend": "synthetic-only", "pakIntegrity": "valid",
              "pak": compat.reference(document), "preparation": [], "selected": None}
    if mode == "override":
        # Separate hypothetical install: the newer build implements the old control.
        # Choosing this mode opts into the synthetic trial, not native execution.
        amps = {**amps, "A" * 32: dict(version="1.1", build="demo-amp-a-110", controls={20})}
    if mode == "fast":
        key = spec.recipe_key(choices[0])
        outcome = prepare(key, rebuilt, document, amps)
        report["preparation"] = [outcome]
        if outcome["status"] == "prepared":
            report["selected"] = compat.reference(choices[0])
        return report

    summary = compat.summarize_validated(document, rebuilt)
    report["declaredCompatibility"] = compat.check_summary(summary, inventory(amps))
    if mode == "explain":
        return report
    if mode == "override":
        reference = choices[0]
        key = spec.recipe_key(reference)
        outcome = prepare(key, rebuilt, document, amps, allow_version_mismatch=True)
        report["processing"] = PROCESSING
        if outcome["status"] == "prepared":
            outcome = probe(outcome, rebuilt, key)
            report["audition"] = {"status": "available-under-local-override",
                                  "recipe": compat.reference(reference), "stage": outcome["stage"],
                                  "build": outcome["build"], "userAcceptance": "not-recorded"}
        report["preparation"] = [outcome]
        return report
    if mode != "deep":
        raise ValueError(f"unknown example mode: {mode}")

    assessments = {spec.recipe_key(row["recipe"]): row for row in report["declaredCompatibility"]["recipes"]}
    report["processing"] = PROCESSING
    for reference in choices:
        key = spec.recipe_key(reference)
        assessment = assessments[key]
        # Unknown gear is not positive authorization. This lab intentionally
        # permits audition of its trusted doubles only, without clearing unknowns.
        if assessment["status"] == "unmet":
            report["preparation"].append({"recipe": key[0], "status": "not-prepared",
                                          "reason": "declared-requirement-unmet"})
            continue
        outcome = prepare(key, rebuilt, document, amps)
        if outcome["status"] == "prepared":
            outcome = probe(outcome, rebuilt, key)
            if report["selected"] is None:
                report["selected"] = compat.reference(reference)
        report["preparation"].append(outcome)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("fast", "explain", "deep", "override"))
    args = parser.parse_args()
    print(json.dumps(run(args.mode), indent=2))


if __name__ == "__main__":
    main()
