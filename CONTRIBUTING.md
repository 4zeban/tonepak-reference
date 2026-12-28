# Contributing to the Tonepak reference tools

Propose changes to the format in the [Tonepak specification](https://github.com/4zeban/tonepak-spec).
This repository demonstrates and tests the published rules; it does not add
requirements that other implementations must follow.

Keep examples synthetic or independently redistributable, self-contained, and
free of personal paths, private recordings, and installation-specific evidence.
Label format-only fixtures that are not meant to play. Keep existing published
identities unless a documented revision change is intended. Preserve asset
notices and document the terms of any contribution that is not original.

Run `python3 -m unittest discover -s tests -v` from the checkout. The default
tests never load a plug-in; native conformance checks are an explicit opt-in.
When updating the spec pin, record its full revision and schema hashes, then
run the tests against those schemas. Never copy the schemas into this repo.

For projection changes, assert the expected fields as well as running a
round trip: a producer and verifier can otherwise share the same omission.
A refusal test should say which boundary rejected the input and what did
not happen (for example, no processor started or no output was published).
Keep synthetic native receipts visibly distinct from real DSP results.

Original contributions are licensed under the [Apache License 2.0](LICENSE).
Only submit material you have the right to contribute under those terms.
Preserve separate third-party and asset notices and terms.
