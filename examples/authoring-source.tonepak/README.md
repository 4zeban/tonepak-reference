# Editable gain example

The tone plays at −3 dB using its inline gain stage. The optional text project
is stored at `sources/example.bin` and described by `authoringSources`; the
suggested editor filename is `gain-example.project`. This is a fictional
preset format to show that a host doesn't need to recognize or load it.

From the reference repository root:

```sh
python3 tools/validate.py examples/authoring-source.tonepak --catalog
python3 tools/pack.py examples/authoring-source.tonepak example.tonepak --for-distribution
```

The catalog lists the source and credit separately from the chain. Archive
pack/unpack preserves its exact bytes. The sample text project is CC0-1.0.
