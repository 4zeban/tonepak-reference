# Synthetic stage-edit inventories

These are **simulated trusted-host assertions**, not installed-plugin
observations. The `verified` and `factory-class-info` fields exercise the
normal trusted-input contract. All class IDs and versions are fictional.
No binary attestation, discovery, plugin loading, or audio execution is implied.

| Inventory | Asserted classes, all version `1.0.0` |
| --- | --- |
| [synthetic-base.json](synthetic-base.json) | A (`AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA`) and C (`CCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCC`). |
| [synthetic-adapted.json](synthetic-adapted.json) | B (`BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB`) and C. |
| [synthetic-new-only.json](synthetic-new-only.json) | B only; deliberately missing retained shared requirement C. |

See the [exchange fixture](../stage-edits.tonepak/README.md) and
[stage-edit contract](https://github.com/4zeban/tonepak-spec/blob/main/spec/stage-edits.md) for expected selected receipts.
