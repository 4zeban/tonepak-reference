# Tonepak reference tools and examples

These tools demonstrate how to validate, package and inspect Tonepaks.
The [Tonepak specification](https://github.com/4zeban/tonepak-spec) defines
the format. You can use the tools independently of any audio engine or host.

Keep `tonepak-spec` next to this checkout, or set
`TONEPAK_SPECIFICATION_ROOT` to its absolute path. `spec.lock.json` records the
tested source revision and hashes of its schemas, which are loaded directly
from the spec checkout. A later checkout is compatible with this pin if its
schema bytes (apart from checkout line endings) match. Do not copy the schemas
into this repository or silently update the pin.

| Task | Entry point |
| --- | --- |
| Integrate a Tonepak reader into an app | [Host integration guide](docs/host-integration.md) and `tools/consumer.py` (Python API or JSON command line) |
| Validate, inspect or resolve declared inventory | `tools/validate.py` (never executes plug-ins) |
| Pack, unpack, inspect or extract an existing preview | `tools/pack.py`, `tools/unpack.py`, `tools/preview.py` |
| Build and compare detached compatibility metadata | `tools/compatibility.py` |
| Compare fast, inventory-only, and deep validation | [Three ways to check one Tonepak](examples/validation_depth/) |
| Run a bounded native conformance render | [Optional offline harness](docs/offline-harness.md) |
| Try a worked example | [Example packs](examples/) and [commands](docs/commands.md) |

Use Python 3.10+ and install `requirements.txt` into your selected environment.
The standard suite uses synthetic/redistributable resources and does not
execute native plug-ins.

```sh
python3 tools/validate.py examples/minimal.tonepak
python3 tools/validate.py examples/night-signal-split.tonepak
python3 -m unittest discover -s tests -v
```

Original code and documentation are Apache-2.0; separate asset notices
keep their existing terms, including the CC0 synthetic cabinet IR fixture.

## Integrating Tonepak into an application

Start with the [host integration guide](docs/host-integration.md). The reference
can be used as a Python API or from another language through JSON commands:

```sh
python3 tools/consumer.py examples/night-signal-split.tonepak catalog
python3 tools/consumer.py examples/night-signal-split.tonepak match rhythm
python3 tools/consumer.py examples/night-signal-split.tonepak chain --tone verse-rhythm
```

These entry points validate and reconstruct the exact recipes and expose
verified package resources and declared requirements. They are equally useful
for a catalog, an editor, or an audio application. They do not execute
plug-ins, discover devices, decide trust, or manage live audio. The consuming
application remains responsible for those choices and verifying that its own
runtime can prepare the sound. The guide provides a small acceptance example
and describes how to build on the existing inventory and conformance tools.

## What a pak looks like

The single-file layout embeds its recipes in one JSON manifest:

```text
night-signal.tonepak/
└── tonepak.json       # pak identity, curation, recipes, exact references
```

An outline-only pak is a valid collaboration starting point with no offered
tones. In the worked example, Jules authors a base gain chain, Mira records
one edit against Jules's exact revision, and Sam offers both as named tones.
Their real logical fingerprints verify the embedded content. The example uses
gain to demonstrate how to exchange a recipe and its adaptations.

The implemented [split layout](https://github.com/4zeban/tonepak-spec/blob/main/spec/manifest-layout.md) stores the same logical
content in a YAML index and separate recipe JSON files:

```text
night-signal-split.tonepak/
├── manifest.yaml
└── recipes/
    ├── album-level.json
    └── chorus-level.json
```

Both layouts are accepted and have identical logical fingerprint rules. A
directory containing both entry points is rejected as ambiguous. The
[original proposal](https://github.com/4zeban/tonepak-spec/blob/main/spec/proposals/manifest-and-recipe-files.md) explains the
design rationale.

## Quick start

Use Python 3.10+, `jsonschema` 4.x, and PyYAML 6.x. In a Python environment of
your choice:

```sh
python3 -m pip install -r requirements.txt
python3 tools/validate.py examples/minimal.tonepak
python3 tools/validate.py examples/night-signal.tonepak
python3 tools/validate.py examples/night-signal-split.tonepak
```

If dependencies are already available, skip the installation command. The
validator itself uses no network services, executes no package contents, and
opens no audio devices. A successful run prints reconstructed chains and
ancestral credits. A rejected pak prints `INVALID` and exits with status 1.
Both layouts use the same logical validation. The portable intake path assumes
a stable directory during reading; see the [concurrency limits](https://github.com/4zeban/tonepak-spec/blob/main/spec/manifest-layout.md#4-indexed-file-intake).
Schema checks and semantic checks are distinguished in
[profile §8](https://github.com/4zeban/tonepak-spec/blob/main/spec/directory-profile.md#8-validation-and-errors).

## Authored files

The [authored-file slice](https://github.com/4zeban/tonepak-spec/blob/main/spec/authored-files.md) binds a preset's exact bytes
and local key to its recipe, while the pak maps that key to physical storage.
Copying the recipe into another pak or moving its preset preserves the recipe
fingerprint. [Sam's original](examples/preset-gain.tonepak/README.md) and
[Rowan's re-curated split pak](examples/preset-gain-recurated.tonepak/README.md)
demonstrate this with the same two recipes at different stored paths:

```sh
python3 tools/validate.py examples/preset-gain.tonepak
python3 tools/validate.py examples/preset-gain-recurated.tonepak
```

The original inline-gain type and both Night Signal fingerprints are unchanged.
The [external cabinet IR slice](https://github.com/4zeban/tonepak-spec/blob/main/spec/external-cabinet-ir.md) adds explicit local
matching for a selected recipe. Ordinary validation and canonical export do not
search the host or require an external IR; use the documented `--resolve` flow
for exact, missing, mismatched, or unknown inventory receipts.

You can inspect and extract optional [Ogg Opus and WAV recipe previews](https://github.com/4zeban/tonepak-spec/blob/main/spec/recipe-previews.md)
with `tools/preview.py` without loading plug-ins. See the [preview commands](docs/commands.md#recipe-previews).

The [editable source example](examples/authoring-source.tonepak/) carries
an opaque authoring attachment alongside a playable recipe. Use `--catalog`
to inspect it. To get files ready to open in an editor, export only the
authoring sources into a new folder:

```sh
python3 tools/export_sources.py examples/authoring-source.tonepak editable-files
```

This saves `gain-example.project` with its exact original bytes. It neither
launches an editor nor installs files into one. Use `--tone` with a tone ID
or `--recipe ID REVISION` to narrow the export when recipes reuse a filename.
Ordinary pack and unpack still preserve the internal storage paths.

## Hand editing and identity

Copy an example and follow the [hand-editing guide](docs/hand-editing.md).
Published pak and recipe revisions are immutable. Keep the continuing ID,
choose a new revision label, calculate the recipe fingerprint, update exact
references, then calculate the pak fingerprint. A new adaptation gets its own
recipe ID. Curation-only changes need a new pak revision without changing
recipe editions.

```sh
python3 tools/validate.py examples/night-signal.tonepak --fingerprints
```

This diagnostic prints calculated values without modifying anything. It does
not validate stored hashes or semantic relationships. Hash propagation and
common errors are explained in the guide.

## Repository layout

| Path | Contents |
| --- | --- |
| [`spec.lock.json`](spec.lock.json) | Pinned specification revision and schema hashes |
| [`examples/`](examples/) | Example Tonepaks, inventories and assets |
| [`tools/`](tools/) | Python consumer API, validation, packaging, inspection and rendering |
| [`native/`](native/) | Optional VST3 hosts for offline rendering |
| [`tests/`](tests/) | Conformance tests and synthetic fixtures |
| [`docs/`](docs/) | Host integration, commands, hand editing and offline rendering instructions |

See [CONTRIBUTING.md](CONTRIBUTING.md) for contribution guidelines.

## License

Unless a file or bundled resource says otherwise, the original reference
code, documentation, tests, and examples are licensed under the
[Apache License 2.0](LICENSE) (`Apache-2.0`). They may be reused in
open-source and proprietary applications under those terms. The companion
specification and schemas have the same license. This does not assign a
license to Tonepaks produced by users, grant rights to third-party plug-ins
or assets, or change separately declared terms.

The synthetic cabinet impulse response remains CC0 1.0. The synthetic bundled
NAM fixture's new pak edition updates its own redistribution notice to Apache
2.0; previously published editions retain their original bytes and terms.
