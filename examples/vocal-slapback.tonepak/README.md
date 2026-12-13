# Vocal slapback exchange

Jules authors one 90 ms echo at -12 dB under fictional independent type
`org.example.vocal-slapback`, version `1`. Sam offers that vocal recipe and
Mira's independent inline-gain recipe. The [public definition](https://github.com/4zeban/tonepak-spec/blob/main/spec/extension-types.md)
explains the sound; the common reader does not need its preset format.

```sh
python3 tools/validate.py examples/vocal-slapback.tonepak
python3 tools/validate.py examples/vocal-slapback.tonepak --check-types --tone vocal --supported-type org.tonepak.gain 0.1-draft.1
python3 tools/validate.py examples/vocal-slapback.tonepak --check-types --tone dry --supported-type org.tonepak.gain 0.1-draft.1
```

Run from the repository root. Common validation succeeds; the declared player's
vocal type check reports unsupported exact type/version, and its dry type check
passes. No effect is rendered. [Rowan's re-curated copy](../vocal-slapback-recurated.tonepak/README.md)
retains the exact vocal recipe and preset at a different stored path.
Names and credits are fictional; redistribution terms are unspecified.
