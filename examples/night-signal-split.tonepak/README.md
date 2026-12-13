# Night Signal: split-file exchange

This directory carries exactly the same logical edition as
[the single-file example](../night-signal.tonepak/README.md). Its YAML index
lists two recipe JSON files. File paths and the `layout` discriminator describe
storage; they do not replace logical IDs or participate in the draft-1 hash.

From the repository root:

```sh
python3 tools/validate.py examples/night-signal-split.tonepak
python3 tools/validate.py examples/night-signal-split.tonepak --fingerprints
```

Both layouts yield the same Jules and Mira recipe fingerprints and pak
fingerprint:

```text
Album Level:  sha256:d2f050d0b5031bd1a2cd814bee8e3fac01fec657abf91e9b0b0b0399ae701f14
Chorus Level: sha256:45d164129f680d2394f96f9b6e21897665ca09bf294ca6b5f4e7e76d8e1d0d4d
Pak:          sha256:92cf53d8cfc3876c4c504f19f1feb4dcfe83a4d4f45e4c980c75c9cecf2cd871
```

To compare complete logical bytes after full validation:

```sh
python3 tools/validate.py examples/night-signal.tonepak --canonical > /tmp/tonepak-single.json
python3 tools/validate.py examples/night-signal-split.tonepak --canonical > /tmp/tonepak-split.json
cmp /tmp/tonepak-single.json /tmp/tonepak-split.json
```

The comparison outputs include all logical fields and fingerprints, without
storage paths, indentation, or a final newline. See the
[split-layout rules](https://github.com/4zeban/tonepak-spec/blob/main/spec/manifest-layout.md) and
[hand-editing guide](https://github.com/4zeban/tonepak-spec/blob/main/spec/hand-editing.md) before changing content.
