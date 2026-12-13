"""Synthetic component-state fixture shared by reference-tool tests."""

import json
from pathlib import Path

from tools.validate import fingerprint, file_fingerprint


def reference(recipe):
    return {key: recipe[key] for key in ("id", "revision", "fingerprint")}


def make_fixture(root, state, class_id="0123456789ABCDEF0011223344556677", version="2.1.0"):
    root = Path(root)
    (root / "states").mkdir(parents=True)
    (root / "states/component.bin").write_bytes(state)
    profile = dict(mode="offline", sampleRate=48000, blockFrames=128, sampleFormat="float32", inputChannels=2, outputChannels=2, latencySamples=7, tailSamples=0, warmupFrames=4096)
    recipe = dict(kind="recipe", id="urn:example:recipe:example-state-state", revision="first-edition", name="Example captured component state", toners=[], completeness="complete",
                  dependencies=[dict(key="processor", kind="plugin", format="vst3", name="Example Processor", classId=class_id, authoredVersion=version)],
                  files=[dict(key="component", bytes=len(state), fingerprint=file_fingerprint(state))],
                  stages=[dict(id="processor", name="Captured component state", bypass=False, implementation=dict(type="org.tonepak.vst3-component-state", version="0.1-draft.1", settings=dict(dependencyKey="processor", componentStateKey="component", processing=profile)))])
    recipe["fingerprint"] = fingerprint(recipe)
    pak = dict(format="tonepak-directory-draft-1", id="urn:example:pak:example-state-state", revision="first-edition", name="Synthetic component-state test fixture", curators=[], recipes=[recipe],
               tones=[dict(id="example-state", name="Example", preferred=reference(recipe))], resources=[dict(recipe=reference(recipe), key="component", path="states/component.bin")])
    pak["fingerprint"] = fingerprint(pak)
    (root / "tonepak.json").write_text(json.dumps(pak, indent=2) + "\n", encoding="utf-8")
    return pak
