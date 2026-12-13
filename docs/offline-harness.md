# Optional native VST3 conformance harness

The offline renderer loads an installed VST3 plug-in only when you request a render.
Ordinary validation never loads plug-ins.
For processing profiles, consult the [specification](https://github.com/4zeban/tonepak-spec/blob/main/spec/vst3-component-state.md).
The bounded runner covers the single-stage component-state profiles, not arbitrary
live chains. Run these commands from the reference checkout.

The optional native operation must be requested explicitly:

```sh
python3 tools/render_offline.py "$PRIVATE_PAK" --tone example-state \
  --vst3-moduleinfo "$MODULEINFO_PATH" \
  --host "$TRUSTED_HOST" --plugin-bundle "$VST3_BUNDLE" \
  --input "$CONTROLLED_INPUT" --output "$NEW_PRIVATE_OUTPUT"
```

`--recipe ID REVISION` can replace the local tone selector. This adapter accepts
exactly one nonbypassed state stage, matching the declared profile, and exactly
16384 stereo interleaved little-endian Float32 input frames. A different chain
is refused without partially rendering it. The input must be finite; silence
is allowed. The receipt proves the selected recipe/state binding, not a claim
that every input will produce nonzero audio.

The caller explicitly supplies authority to execute the trusted host and load
the installed bundle. Neither executable paths nor bundle locations come from
the pak. Plugin inventory must be met first. The native host independently
selects the requested audio class and checks that class's exact accepted version
before instantiation. It rechecks the same state bytes through one file
descriptor, restores those bytes, and reports state/input/output hashes,
processing observations, and ordered cleanup. A native failure, timeout, wrong
hash/profile, or nonfinite output prevents publication of the caller's output.
Output is staged privately and published exclusively after validation; existing
caller files are never overwritten.

## Build the native host

Set `VST3_SDK_ROOT` to an existing VST3 SDK checkout with the public Steinberg
headers. On macOS, the state host also uses Foundation and CoreFoundation.

```sh
cmake -S native -B .local/native -DTONEPAK_VST3_SDK_ROOT="$VST3_SDK_ROOT"
cmake --build .local/native --parallel 2
```

On macOS, use `.local/native/tonepak-vst3-state` for the state and
parameter profiles. For the stereo `0.3-draft.1` profile, use
`tonepak-vst3-stereo` on macOS or Windows. On Windows, include the build
configuration directory and `.exe` suffix in the host path where applicable.

The adapter supplies the selected recipe’s verified state to the host.
Rendering stops if the plug-in cannot restore that state. Keep local builds,
component state and rendered audio in the ignored `.local/` directory or
another private location.

## Compare a frequency-selective change

`python3 tools/measure_eq_bands.py BASE ADAPTED` compares Hann-weighted
amplitudes over the final 8192 left-channel frames of each bounded stereo
Float32 render. It performs no alignment, resampling, or gain fitting.
