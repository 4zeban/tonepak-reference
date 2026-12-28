#!/usr/bin/env python3
"""Retrieve a verified recipe preview without loading plugins or an audio device."""

import argparse
import json
import os
from pathlib import Path
import sys
import tempfile

if __package__:
    from . import validate as profile
else:
    import validate as profile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", help="folder or ZIP .tonepak")
    selection = parser.add_mutually_exclusive_group(required=True)
    selection.add_argument("--tone", help="package-local tone ID, selecting its preferred recipe")
    selection.add_argument("--recipe", nargs=2, metavar=("ID", "REVISION"), help="included recipe edition")
    parser.add_argument("--output", help="new file for original verified Ogg Opus or WAV bytes; omit to inspect only")
    args = parser.parse_args()
    try:
        document = profile.load_pak(args.package)
        profile.validate_structure(document)
        selected = profile.select_recipe(document, tone_id=args.tone, recipe=args.recipe)
        recipe = next(item for item in document["recipes"] if profile.recipe_key(item) == selected)
        reference = {key: recipe[key] for key in ("id", "revision", "fingerprint")}
        data = profile.preview_bytes(document, reference)
        if data is None:
            print(json.dumps(dict(status="absent", recipe=reference)))
            return 3
        descriptor = profile.preview_bindings(document)[profile.preview_key(reference)]
        suffix = descriptor["mediaType"].split("/")[1]
        receipt = dict(status="available", recipe=reference, preview=descriptor)
        receipt[suffix] = profile.preview_shape(data, descriptor["mediaType"])
        if args.output:
            requested = Path(args.output).expanduser().absolute()
            output = requested.parent.resolve(strict=True) / requested.name
            if output.exists() or output.is_symlink():
                raise ValueError("preview output must not already exist")
            with tempfile.TemporaryDirectory(prefix=".tonepak-preview-", dir=output.parent) as temporary:
                staged = Path(temporary) / ("verified." + suffix)
                staged.write_bytes(data)
                os.link(staged, output)  # Same-filesystem, complete, exclusive publication.
            receipt["output"] = str(output)
        print(json.dumps(receipt, ensure_ascii=False, indent=2))
        return 0
    except (ValueError, OSError, RuntimeError) as error:
        print(f"PREVIEW UNAVAILABLE: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
