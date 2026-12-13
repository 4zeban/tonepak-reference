#!/usr/bin/env python3
"""Explicitly render one validated state stage in a caller-trusted native host."""

import argparse
import json
import subprocess
import sys

if __package__:
    from . import validate as profile
    from .state_render import render_bundled_offline, render_offline
else:
    import validate as profile
    from state_render import render_bundled_offline, render_offline


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", help="folder or ZIP .tonepak")
    selector = parser.add_mutually_exclusive_group(required=True)
    selector.add_argument("--tone", help="package-local tone ID")
    selector.add_argument("--recipe", nargs=2, metavar=("ID", "REVISION"))
    parser.add_argument("--alternative", nargs=2, metavar=("ID", "REVISION"))
    parser.add_argument("--host", required=True, help="trusted native host executable")
    provider = parser.add_mutually_exclusive_group(required=True)
    provider.add_argument("--plugin-bundle", help="trusted installed VST3 bundle")
    provider.add_argument("--bundled-vst3", action="store_true",
                          help="explicitly authorize executing native code from the selected pak")
    parser.add_argument("--vst3-moduleinfo", action="append", help="trusted installed moduleinfo JSON")
    parser.add_argument("--plugin-inventory", action="append", help="trusted VST3 class inventory")
    parser.add_argument("--input", required=True, help="controlled stereo Float32 input file")
    parser.add_argument("--output", required=True, help="new private stereo Float32 output file")
    args = parser.parse_args()
    if args.alternative and not args.tone:
        parser.error("--alternative requires --tone")
    if len(args.vst3_moduleinfo or []) + len(args.plugin_inventory or []) > 16:
        parser.error("at most 16 plugin metadata inputs are supported")
    if args.bundled_vst3 and (args.vst3_moduleinfo or args.plugin_inventory):
        parser.error("--bundled-vst3 cannot use external inventory")
    try:
        document = profile.load_pak(args.package)
        reconstructed = profile.validate(document)
        selected = profile.select_recipe(document, tone_id=args.tone, recipe=args.recipe,
                                         alternative=args.alternative)
        status = 0
        if args.bundled_vst3:
            receipt = render_bundled_offline(document, reconstructed, selected, args.host, args.input, args.output)
        else:
            receipt = profile.resolve_dependencies(document, reconstructed, selected, moduleinfo=args.vst3_moduleinfo,
                                                   plugin_inventories=args.plugin_inventory)
            if receipt["status"] == "met":
                receipt = render_offline(document, reconstructed, selected, receipt, args.host, args.plugin_bundle,
                                         args.input, args.output)
            else:
                status = {"unmet": 1, "unknown": 3}[receipt["status"]]
                receipt["renderStarted"] = False
        print(json.dumps(receipt, ensure_ascii=False, indent=2))
        return status
    except (ValueError, OSError, RecursionError, subprocess.TimeoutExpired) as error:
        print(f"RENDER REFUSED: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
