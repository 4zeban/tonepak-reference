# Authored preset exchange

Jules's *Studio Input* recipe declares local file key `input-preset` and its
exact byte fingerprint. Its preset-backed gain stage restores -6000 milli-dB.
Mira's *Studio Chorus* adaptation pins that base and changes the gain to -3000.
Sam offers the adaptation while retaining Jules's exact base and authored file.

```text
preset-gain.tonepak/
├── tonepak.json
└── presets/
    └── studio-gain.json
```

The pak's `resources` array maps Jules's exact recipe and local key to the
stored file. The recipe includes the key and byte identity, not this path.
The [re-curated split example](../preset-gain-recurated.tonepak/README.md)
copies both recipes into a new collection and moves those same bytes.

From the repository root:

```sh
python3 tools/validate.py examples/preset-gain.tonepak
python3 tools/validate.py examples/preset-gain.tonepak --fingerprints
```

See the [authored-file specification and focused check](https://github.com/4zeban/tonepak-spec/blob/main/spec/authored-files.md).
Names and credits are fictional. No content license is declared; redistribution
terms are unspecified.
