# Night Signal: gain exchange

This fictional directory is a complete, resource-free instance of
[directory profile draft 1](https://github.com/4zeban/tonepak-spec/blob/main/spec/directory-profile.md).

Jules authored *Album Level* at -6 dB. Mira authored *Chorus Level* as a separate
recipe, pinning Jules's exact revision and fingerprint and recording one edit
to -3 dB. Sam includes both once, credits them separately, and offers two local
tones with the chart-discovery aliases `rhythm` and `heavy`. All three names
are fictional credits. No chart identifiers, cue times, plugins, or IRs are
needed. This illustrates the draft's collaboration model using gain; it does
not claim to synthesize the amp/cabinet example in the semantic draft.

```sh
python3 tools/validate.py examples/night-signal.tonepak
```

Run that command from the repository root. The reconstructed base remains
-6000 milli-dB; the child is -3000 milli-dB and retains `input-gain` as its stage
ID. Its ancestry retains Jules's credit alongside Mira's. Sam's curation has
its own pak identity, independent of either recipe. Copying this directory or
reformatting the JSON preserves all logical fingerprints.

This example deliberately has no resource files: gain needs none. There are no
pretend preset hashes, absent IRs, or empty resource placeholders. No content
license is declared; redistribution terms are unspecified.
