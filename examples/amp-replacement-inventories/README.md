# Synthetic amp inventories

These are **simulated trusted-host metadata assertions**, not observations of
installed plugins. `verified: true` and `source: factory-class-info` exercise
the normal inventory reader's trusted-input contract. Neither invents an
attestation or proves a binary exists. The A/B class IDs and versions are
fictional, independent identities used only for the
[amp replacement exchange](../amp-replacement.tonepak/README.md).

| Inventory | Only asserted class/version | Expected selection |
| --- | --- | --- |
| [synthetic-old-amp.json](synthetic-old-amp.json) | `AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA @ 1.0.0` | Base met; replacement unmet. |
| [synthetic-new-amp.json](synthetic-new-amp.json) | `BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB @ 1.0.0` | Replacement met; base unmet. |

No discovery, plugin loading, playback, or sound equivalence is performed.
