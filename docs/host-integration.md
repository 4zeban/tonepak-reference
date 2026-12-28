# Integrate Tonepak in a host

Tonepak is a format, not a playback engine. You can use this reference reader
for format intake or independently implement the published rules. No particular
audio engine, plug-in SDK, chart format, or user interface is required.

Start with a catalog integration if you only need to show or exchange tones.
You do not need to load native plug-ins to discover what a Tonepak contains.
If your application already has a processor/plug-in host, the reconstructed
chain is the handoff from the format to that host.

## 1. Read and select

Clone [tonepak-spec](https://github.com/4zeban/tonepak-spec) and this repository
side by side, run the commands below from the reference repository, and install
the Python 3.10+ requirements in your chosen environment. You can also set
`TONEPAK_SPECIFICATION_ROOT` to an absolute, trusted spec checkout matching
`spec.lock.json`. Both directory layouts and ZIP packages use the same
validated snapshot reader. All examples below are synthetic.

```sh
python3 -m pip install -r requirements.txt
python3 tools/consumer.py examples/preset-gain-recurated.tonepak catalog
python3 tools/consumer.py examples/preset-gain-recurated.tonepak match heavy
python3 tools/consumer.py examples/preset-gain-recurated.tonepak chain --tone chorus
```

All successful CLI operations emit JSON. `catalog` includes the pak identity,
tone IDs, names, aliases when present, curation, and the exact preferred,
optional manual and ordered fallback recipe references. Recipe metadata and
credits have their own owners. The `match` example tries exact IDs first, then
case-sensitive names and aliases; a query can be `matched`, `missing`, or
`ambiguous`. Even a missing or ambiguous match is a successful query (exit 0);
don't treat exit status as match status. The host can choose its own matching
policy and save an explicit choice. Do not silently select an ambiguous match.

`chain --tone ID` returns the preferred recipe even when unavailable. Use
`--tone ID --alternative RECIPE_ID REVISION` for an explicitly chosen manual
alternative. Use `--recipe RECIPE_ID REVISION` for a known exact edition in
the pak (including one chosen by a separate compatibility check). Match and
selection are different operations; the chain command takes a tone ID, not an
alias. Invalid packages, selections, or resource pairs return exit 1 and a
diagnostic JSON object on stderr; invalid CLI syntax uses argparse exit 2.
There is no partial result for an invalid pak.

The Python entry point keeps one bounded verified snapshot for multiple
queries; external hosts can instead invoke the JSON CLI. Run the snippet
from the repository root or add the reference checkout to Python's import path:

```python
from tools.consumer import Tonepak

pak = Tonepak("examples/preset-gain-recurated.tonepak")
match = pak.match("heavy")
assert match["status"] == "matched"
chain = pak.chain(tone_id=match["matches"][0]["id"])
assert chain["nativePreparation"] == "not-assessed"
```

## 2. Understand the selected chain

The chain projection is reference JSON, not a new Tonepak wire format.
It includes:

- `pak` and `recipe`: ID, revision and logical fingerprint; `ancestry` is the
  ordered list of exact included base and adaptation references.
- `completeness`: outlines are descriptions, not playable chains.
- `stages`: reconstructed, ordered stages after applying the adaptation edits.
  Known preset-backed settings are materialized. Unknown extensions remain
  opaque and may be displayed without being supported by your host.
- `authoredFiles` and `dependencies`: the selected chain's exact recipe-local
  bindings with original declarations, and the stage IDs using each binding.
  Several stages may refer to different owners with the same local key. Use
  the owner reference, not the key alone.
- `declaredTypeRequirements` and `declaredDependencyRequirements`: reports
  from the existing reference checks, here without a local inventory.
  `activePluginRequirements` adds per-stage plugin declarations, processing
  profile, gear declarations and state fingerprint when available.
- `pakBundledResources`: package-wide bundled data and native variant
  declarations, **not** a list of compatible/approved installed processors.
- `nativePreparation`: always `not-assessed` in this reader.

The resource API provides exact validated original bytes without re-reading
paths from disk. For example, the gain preset above was written by its base
recipe and subsequently modified by an adaptation:

```python
file = chain["authoredFiles"][0]
data = pak.read_resource(file["path"], file["declaration"]["fingerprint"])
assert len(data) == file["bytes"]
```

The equivalent CLI uses an exact indexed path and content fingerprint copied
from the report and returns JSON containing the verified pak identity, byte count and base64 data:

```sh
python3 tools/consumer.py examples/preset-gain-recurated.tonepak resource \
  assets/moved-gain.json sha256:186632ccf11553ef3886b23552310408c361c59e94bb3b5d54f7321da285b5bf
```

This applies to authored files, previews, bundled NAM/cabinet data, and
bundled notice/native files. A bundled VST3 file's indexed path is its variant
`bundle` plus the file's relative `path`; notices have their own pak-relative
paths. Only matching validated indexed payloads can be read. The CLI revalidates
on each invocation; a changed package may be rejected or provide a different
logical identity. If the application requires repeatable selection across
processes, compare the `pak` identity returned by each operation against
the selection's identity and retain the exact recipe and resource fingerprints. The in-process reader keeps the original validated snapshot.
Neither API makes a plug-in safe, copies it into an installation, grants
permission to load it, nor interprets opaque authoring sources. For exporting
editable authoring attachments see `tools/export_sources.py`.

## 3. Assess declarations separately from execution

Use [the existing validation commands](commands.md) for a concrete host-provided
inventory: `--check-types`, `--resolve`, and `--auto-select`. You can supply
exact supported type/version pairs, trusted local metadata or candidate asset
files. For inventory/feature evidence and processing requirements, use
`tools/compatibility.py` and see the
[validation-depth scenarios](../examples/validation_depth/README.md).
The format can report a declared requirement as `met`, `unmet`, or `unknown`.
A valid pak is not necessarily a compatible or playable pak. In particular:

- `met` for an indexed asset means the bytes match the declaration, not that
  a processor can load them or that their redistribution has been authorized.
- `unknown` is not silently treated as `met`; an absent inventory is
  different from a verified mismatch. Names and family/variant metadata are
  discovery hints, not proof of identity.
- Manual alternatives are never auto-selected by the reference. The existing
  `--auto-select` command illustrates selection using known supported types
  and declared external requirements; it does not assert runtime readiness.

### Positive and negative integration checks

The gain-only example above is sufficient for a first playback smoke test
without a plug-in or audio device. The host implementation must recognize
the exact type/version before calculating the authored gain. This example
deliberately supports only the two gain types in this draft and refuses all
other stages, rather than doing the wrong thing silently:

```python
import math
from tools.consumer import Tonepak

SUPPORTED = {("org.tonepak.gain", "0.1-draft.1"),
             ("org.tonepak.gain-preset", "0.1-draft.1")}

def process_test_samples(chain, samples):
    if chain["completeness"] != "complete":
        raise ValueError("outline is not a playable chain")
    if any((stage["implementation"]["type"], stage["implementation"]["version"])
           not in SUPPORTED for stage in chain["stages"]):
        raise ValueError("unsupported stage")
    for stage in chain["stages"]:
        if not stage["bypass"]:
            db = stage["implementation"]["settings"]["gainMilliDb"]
            samples = [sample * 10 ** (db / 20000) for sample in samples]
    return samples

pak = Tonepak("examples/preset-gain-recurated.tonepak")
chain = pak.chain(tone_id="chorus")
result = process_test_samples(chain, [0.0, 0.5, -0.5])
assert result[0] == 0.0
assert math.isclose(result[1], 0.35397289219206896)
assert math.isclose(result[2], -result[1])

unsupported = Tonepak("examples/vocal-slapback.tonepak")
try:
    process_test_samples(unsupported.chain(tone_id="vocal"), [0.5])
except ValueError as error:
    assert str(error) == "unsupported stage"
else:
    raise AssertionError("an unsupported stage must not be silently skipped")
```

To see the same negative declaration result in the command-line validator
(exit 1 with a JSON `unmet` report):

```sh
python3 tools/validate.py examples/vocal-slapback.tonepak --check-types --tone vocal \
  --supported-type org.tonepak.gain 0.1-draft.1 \
  --supported-type org.tonepak.gain-preset 0.1-draft.1
```

## 4. Prepare and run in your own host

For native effects, the reference is not a scanner or a runtime. A host should
choose its trusted local inventory and supported type versions, and resolve
the exact dependency. For VST3, verify the local class ID and version rather
than guessing by plug-in name, including explicit Windows factory ID rules
where the specific stage type defines them. See
[VST3 dependencies](https://github.com/4zeban/tonepak-spec/blob/main/spec/vst3-dependencies.md),
[live chains](https://github.com/4zeban/tonepak-spec/blob/main/spec/live-chains.md),
and [song-state profiles](https://github.com/4zeban/tonepak-spec/blob/main/spec/vst3-song-state.md).
Do not execute a bundled binary simply because its fingerprint matches.
Native-code trust and resource entitlements belong to the host and user.

Restore the verified authored state or apply the authored writable parameter
IDs as required by the type. Check channel layout, sample rate, processing
precision, setup block size, latency and tail against that type's contract.
The processing block maximum is not the hardware device buffer. Prepare an
ordered chain, check the selected configuration and refuse incompatible or
failed stages instead of silently dropping them. A supported/native preparation
result is separate from the format or inventory result. A short successful
probe does not guarantee real-time stability, gear availability or auditory
equivalence.

For one **optional** limited VST3 offline state-conformance example, see
[the offline harness](offline-harness.md). It requires a trusted local native
host and supported plug-in explicitly supplied by the caller. It is not a
general real-time host. Audio graph management, scheduling, device routing,
performance caches, plug-in discovery policy, user interaction and transition
behavior remain outside this reference reader.
