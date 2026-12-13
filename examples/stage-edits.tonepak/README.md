# Sequential stage edits fixture

A valid base and adaptation demonstrate add, remove, and move, with exact
resulting order `shared-stage → input-gain → new-amp → output-gain`.
The base stays intact. Its shared dependency survives through the moved stage;
its old-only amp dependency is absent from the adaptation's requirements.

The foreign types, plugin class IDs, preset semantics, and
[synthetic inventories](../stage-edits-inventories/README.md) are fictional.
No plugin/audio operation is performed. See the
[contract, commands, and checks](https://github.com/4zeban/tonepak-spec/blob/main/spec/stage-edits.md).
