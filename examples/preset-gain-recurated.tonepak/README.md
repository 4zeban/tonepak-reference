# Re-curated authored preset exchange

Rowan curates a separate pak with a new ID, retaining the exact two recipes,
credits, and authored bytes from [Sam's pak](../preset-gain.tonepak/README.md).
The original preset moves from `presets/studio-gain.json` to
`assets/moved-gain.json`. The collection uses the split layout:

```text
preset-gain-recurated.tonepak/
├── manifest.yaml
├── recipes/
│   ├── studio-input.json
│   └── studio-chorus.json
└── assets/
    └── moved-gain.json
```

The new collection has its own fingerprint; both recipe fingerprints remain:

```text
Studio Input:  sha256:5459a20e61c24175ac365fed7fa2fb385d4a006b7526a365904e8ed07693b495
Studio Chorus: sha256:919fc51ffd08c3ab5d9b00bb305855f9d083336ae8249ea0d5b2c0130a5bcff3
Preset bytes:  sha256:186632ccf11553ef3886b23552310408c361c59e94bb3b5d54f7321da285b5bf
```

From the repository root:

```sh
python3 tools/validate.py examples/preset-gain-recurated.tonepak
python3 tools/validate.py examples/preset-gain-recurated.tonepak --fingerprints
```

Follow the [authored-file specification](https://github.com/4zeban/tonepak-spec/blob/main/spec/authored-files.md) for the
exact logical projection, common file checks, and reproducible copy/relocation
test. Names and credits are fictional; redistribution terms are unspecified.
