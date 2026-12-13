# Synthetic ordered-fallback inventories

These are **simulated trusted-host assertions**, not observations of installed
plugins. A/B/C class IDs are repeated uppercase letters (32 hexadecimal digits);
authored version is `1.0.0`. `verified` and `factory-class-info` exercise the
existing reader contract. No binary attestation or native probe is implied.

| Inventory | Assertions | Expected automatic result with explicit type support |
| --- | --- | --- |
| [synthetic-all-met.json](synthetic-all-met.json) | A/B/C exact and verified. | Prefer A. |
| [synthetic-fallbacks-met.json](synthetic-fallbacks-met.json) | A unverified; B/C exact and verified. | A unknown; choose first fallback B. |
| [synthetic-second-met.json](synthetic-second-met.json) | A/B at incompatible `2.0.0`; C exact and verified. | Choose second fallback C. |

See the [pak](../ordered-fallbacks.tonepak/README.md) and
[selection contract](https://github.com/4zeban/tonepak-spec/blob/main/spec/ordered-fallbacks.md). Missing player type
evidence cannot be replaced by these dependency assertions.
