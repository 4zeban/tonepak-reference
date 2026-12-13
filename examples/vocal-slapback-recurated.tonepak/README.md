# Re-curated vocal slapback

Rowan starts a separately curated pak with a new ID and keeps the exact recipes
and credits from [Sam's original](../vocal-slapback.tonepak/README.md).
The vocal recipe's `slap-preset` moves from `presets/vocal-slapback.json` to
`assets/moved-vocal-preset.json`; recipe objects are separate JSON files.

The vocal recipe fingerprint remains
`sha256:e979a280adcbf57d3a5ebfc4a1477ffee83c9b99ca578ea1c4e0c864ab85ff45`.
The preset bytes remain
`sha256:5090456e33584f7a0e58b0022c3bce0505c18a46f1ba77a1f59d1a03db999f46`.

```sh
python3 tools/validate.py examples/vocal-slapback-recurated.tonepak
python3 tools/validate.py examples/vocal-slapback-recurated.tonepak --check-types --tone vocal --supported-type org.tonepak.gain 0.1-draft.1
```

Run from the repository root. The common reader verifies and preserves the
unknown instructions and authored bytes; the declared player still reports the
unsupported required type. No extension DSP is implemented or executed.
See [the common extension contract](https://github.com/4zeban/tonepak-spec/blob/main/spec/extension-types.md).
