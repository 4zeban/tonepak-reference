# Reference commands

Run these from the reference checkout unless noted. The linked spec sections explain the expected outcome and placeholders.

## authored-files

[Format rules](https://github.com/4zeban/tonepak-spec/blob/main/spec/authored-files.md)

```sh
python3 tools/validate.py examples/preset-gain.tonepak
python3 tools/validate.py examples/preset-gain-recurated.tonepak
python3 tools/validate.py examples/preset-gain.tonepak --fingerprints
python3 tools/validate.py examples/preset-gain-recurated.tonepak --fingerprints
python3 -m unittest discover -s tests -p 'test_authored_files.py' -v
```

## catalog-metadata

[Format rules](https://github.com/4zeban/tonepak-spec/blob/main/spec/catalog-metadata.md)

```sh
python3 tools/validate.py examples/catalog-metadata.tonepak --catalog
python3 tools/validate.py examples/catalog-metadata-recurated.tonepak --catalog
```

```sh
python3 -m unittest discover -s tests -p test_catalog_metadata.py -v
```

## extension-types

[Format rules](https://github.com/4zeban/tonepak-spec/blob/main/spec/extension-types.md)

```sh
python3 tools/validate.py examples/vocal-slapback.tonepak
python3 tools/validate.py examples/vocal-slapback.tonepak --check-types --tone vocal \
  --supported-type org.tonepak.gain 0.1-draft.1
python3 tools/validate.py examples/vocal-slapback.tonepak --check-types --tone dry \
  --supported-type org.tonepak.gain 0.1-draft.1
```

```sh
python3 -m unittest discover -s tests -p 'test_extensions.py' -v
```

## external-cabinet-ir

[Format rules](https://github.com/4zeban/tonepak-spec/blob/main/spec/external-cabinet-ir.md)

```sh
python3 tools/validate.py examples/external-cabinet.tonepak
python3 tools/validate.py examples/external-cabinet.tonepak --resolve --tone cabinet \
  --candidate examples/bundled-cabinet.tonepak/irs/synthetic-cabinet.wav
```

```sh
python3 tools/validate.py examples/bundled-cabinet.tonepak --resolve --tone cabinet
```

## manual-alternatives

[Format rules](https://github.com/4zeban/tonepak-spec/blob/main/spec/manual-alternatives.md)

```sh
python3 tools/validate.py examples/manual-alternatives.tonepak --list-tones
python3 tools/validate.py examples/manual-alternatives.tonepak --resolve --tone amp-tone \
  --plugin-inventory examples/amp-replacement-inventories/synthetic-new-amp.json
python3 tools/validate.py examples/manual-alternatives.tonepak --resolve --tone amp-tone \
  --alternative urn:example:recipe:amp-b-swap first-edition \
  --plugin-inventory examples/amp-replacement-inventories/synthetic-new-amp.json
python3 tools/validate.py examples/manual-alternatives.tonepak --check-types --tone amp-tone \
  --alternative urn:example:recipe:amp-b-swap first-edition \
  --supported-type org.tonepak.gain 0.1-draft.1 --supported-type org.example.amp-b 1
python3 -m unittest discover -s tests -p test_curation.py -v
```

## ordered-fallbacks

[Format rules](https://github.com/4zeban/tonepak-spec/blob/main/spec/ordered-fallbacks.md)

```sh
python3 tools/validate.py examples/ordered-fallbacks.tonepak --list-tones
python3 tools/validate.py examples/ordered-fallbacks.tonepak --auto-select --tone amp-tone \
  --supported-type org.example.inventory-amp 1 --supported-type org.tonepak.gain 0.1-draft.1 \
  --plugin-inventory examples/ordered-fallback-inventories/synthetic-fallbacks-met.json
python3 -m unittest discover -s tests -p test_fallbacks.py -v
```

## outline-completion

[Format rules](https://github.com/4zeban/tonepak-spec/blob/main/spec/outline-completion.md)

```sh
python3 tools/validate.py examples/outline-completion.tonepak
python3 tools/validate.py examples/outline-completion.tonepak --resolve --tone completed \
  --plugin-inventory examples/outline-completion-inventory/synthetic-completed-amp.json
python3 tools/validate.py examples/outline-completion.tonepak --check-types --tone completed \
  --supported-type org.example.completed-amp 1 \
  --supported-type org.tonepak.gain 0.1-draft.1
python3 -m unittest discover -s tests -p test_outline_completion.py -v
```

## plugin-compatibility

[Format rules](https://github.com/4zeban/tonepak-spec/blob/main/spec/plugin-compatibility.md)

```sh
python3 tools/compatibility.py summarize examples/ordered-fallbacks.tonepak \
  --evidence examples/plugin-compatibility/feature-evidence.json > summary.json
python3 tools/compatibility.py check summary.json \
  --inventory examples/plugin-compatibility/stock-inventory.json
python3 tools/compatibility.py verify examples/ordered-fallbacks.tonepak summary.json
```

```sh
python3 tools/compatibility.py edition summary.json \
  --inventory examples/plugin-compatibility/stock-inventory.json
```

## recipe-previews

Inspect the catalog before extracting a clip. An `audio/ogg` declaration
describes Ogg Opus, and `audio/wav` describes WAV. Use the corresponding
`.ogg` or `.wav` extension. The command copies the original verified bytes.
Its JSON result includes either `ogg` or `wav` with the playable frame count,
sample rate and channels. Reading either format requires no decoder.


[Format rules](https://github.com/4zeban/tonepak-spec/blob/main/spec/recipe-previews.md)

```sh
python3 tools/validate.py /absolute/pak.tonepak --catalog
python3 tools/preview.py /absolute/pak.tonepak --tone mixed \
  --output /absolute/new-preview.ogg
python3 tools/preview.py /absolute/pak.tonepak \
  --recipe urn:example:recipe:album-level first-edition
```

```sh
python3 tools/unpack.py /absolute/original.tonepak /absolute/new-editable
```

```sh
python3 tools/validate.py /absolute/new-editable --catalog
python3 tools/pack.py /absolute/new-editable /absolute/with-preview.tonepak
python3 tools/preview.py /absolute/with-preview.tonepak --tone mixed \
  --output /absolute/new-copy.wav
```

## stage-edits

[Format rules](https://github.com/4zeban/tonepak-spec/blob/main/spec/stage-edits.md)

```sh
python3 tools/validate.py examples/stage-edits.tonepak
python3 tools/validate.py examples/stage-edits.tonepak --resolve --tone adapted \
  --plugin-inventory examples/stage-edits-inventories/synthetic-adapted.json
python3 tools/validate.py examples/stage-edits.tonepak --resolve --tone base \
  --plugin-inventory examples/stage-edits-inventories/synthetic-adapted.json
python3 -m unittest discover -s tests -p test_stage_edits.py -v
```

## stage-replacement

[Format rules](https://github.com/4zeban/tonepak-spec/blob/main/spec/stage-replacement.md)

```sh
python3 tools/validate.py examples/amp-replacement.tonepak
python3 tools/validate.py examples/amp-replacement.tonepak --resolve --tone replacement \
  --plugin-inventory examples/amp-replacement-inventories/synthetic-new-amp.json
python3 tools/validate.py examples/amp-replacement.tonepak --resolve --tone base \
  --plugin-inventory examples/amp-replacement-inventories/synthetic-new-amp.json
python3 -m unittest discover -s tests -p test_stage_replacement.py -v
```

## vst3-dependencies

[Format rules](https://github.com/4zeban/tonepak-spec/blob/main/spec/vst3-dependencies.md)

```sh
python3 tools/validate.py examples/vst3-dependencies.tonepak --resolve --tone exact --vst3-moduleinfo examples/synthetic-vst3-moduleinfo.json
python3 tools/validate.py examples/vst3-dependencies.tonepak --resolve --tone incompatible --vst3-moduleinfo examples/synthetic-vst3-moduleinfo.json
python3 tools/validate.py examples/vst3-dependencies.tonepak --resolve --tone compatible --vst3-moduleinfo examples/synthetic-vst3-moduleinfo.json
```

## vst3-initial-live-state

[Format rules](https://github.com/4zeban/tonepak-spec/blob/main/spec/vst3-initial-live-state.md)

```sh
python3 tools/validate.py "$LIVE_PAK"
python3 tools/validate.py "$LIVE_PAK" --check-types --tone live \
  --supported-type org.tonepak.vst3-initial-live-state 0.1-draft.1
```

## zip-layout

[Format rules](https://github.com/4zeban/tonepak-spec/blob/main/spec/zip-layout.md)

```sh
python3 tools/unpack.py /tmp/night-signal-export.tonepak /tmp/night-signal-editable
python3 tools/validate.py /tmp/night-signal-editable --list-tones
python3 tools/pack.py /tmp/night-signal-editable /tmp/night-signal-repacked.tonepak
```

```sh
python3 -m unittest discover -s tests -p test_unpack.py -v
```

```sh
python3 tools/pack.py examples/night-signal.tonepak /tmp/night-signal-export.tonepak
python3 tools/pack.py examples/night-signal-split.tonepak /tmp/night-signal-split-export.tonepak
python3 tools/validate.py /tmp/night-signal-export.tonepak --list-tones
```

```sh
python3 -m unittest discover -s tests -p test_pack.py -v
python3 -m unittest discover -s tests -p test_zip_layout.py -v
```
