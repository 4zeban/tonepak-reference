# Preferred and manual amp choices

Rowan offers `amp-tone` with Amp A preferred and Amp B as an explicitly selected
manual alternative. These are the exact recipes, credits, and original preset
bytes from the [amp replacement pak](../amp-replacement.tonepak/README.md).
Only the new pak's identity and curation differ.

Use `--list-tones` to discover names and exact editions, then `--tone amp-tone
--alternative urn:example:recipe:amp-b-swap first-edition` with the desired
selected check. The preferred choice never automatically switches when unmet.
See the [curation contract and runnable commands](https://github.com/4zeban/tonepak-spec/blob/main/spec/manual-alternatives.md).

Amp types and [inventory assertions](../amp-replacement-inventories/README.md)
are fictional fixtures. No plugin, DSP, or audio operation is performed.
