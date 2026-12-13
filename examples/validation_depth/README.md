# Three ways to check the same Tonepak

From the repository root, after installing the [reference dependencies](../../README.md):

```sh
python3 -m examples.validation_depth.run fast
python3 -m examples.validation_depth.run explain
python3 -m examples.validation_depth.run deep
```

All three read [the same Tonepak](two-amps.tonepak/tonepak.json) and use the same
synthetic installation. The Chorus tone prefers Amp A and offers Amp B as an
ordered fallback. Both report the exact class and version the recipe expects.
Amp A no longer exposes authored parameter 20; Amp B does. The pack makes no
claim about additional required gear, so this stays unknown. No compatibility
sidecar is needed: the richer examples generate the summary and supply their
fictional inventory in memory.

| Policy | Work done | Result for Chorus |
| --- | --- | --- |
| Fast load | Validate and reconstruct the pak, resolve and prepare only the preferred stage. No inventory-wide compatibility assessment or extra audio probe. | Amp A fails at stage `amp`: parameter 20 is missing. This example stops rather than trying a fallback. |
| Explain before loading | Validate the pak, project the offered recipes, and compare them with the same inventory. No preparation. | Shows exact identity/version matches and unknown gear, but cannot detect the missing control from the inventory. No recipe is selected. |
| Deep check | Add preparation for eligible offers and a bounded stereo block probe for each that prepares, rather than stopping at the first successful one. | Amp A fails preparation; Amp B applies its 0.5 gain setting and produces the expected 0.25 peak from 0.5 input. Amp B is selected for this demonstration, not activated on an audio device. Gear is still unknown. |

**These are example policies, not conformance levels.** A host could add a
lazy fallback to Fast, offer Explain for library browsing, or run the Deep
check when troubleshooting. The policies all validate the pak first. The
prepared build and processing context are reported separately from declared
compatibility; a successful probe doesn't establish entitlement, real-time
reliability, or similarity to the authored sound.

The pack uses the existing portable VST3 parameter profile, but there are no
plug-in binaries behind the fictional class IDs. The runner operates only on
its two trusted test doubles and uses toy gain math, not a native plug-in,
device, account, or network service. This makes the failure deterministic on
any machine and does not model native trust decisions. See the [optional
offline harness](../../docs/offline-harness.md) for a separate, opt-in native
path with a narrower supported scope.

## Optional: audition a version mismatch

Run `python3 -m examples.validation_depth.run override`. This counterfactual
inventory has Amp A 1.1 with the expected control restored. The same recipe
still requires 1.0, so its declared report remains `unmet`. Explicitly choosing
this example prepares and probes the fictional 1.1 build; the result offers an
audition under a local override. It neither activates a route nor records a
user decision. A real host would record acceptance separately after listening,
and scope it to the exact recipe, stage, and verified build.
