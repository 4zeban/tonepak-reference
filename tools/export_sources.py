#!/usr/bin/env python3
"""Export a Tonepak's editable authoring files with their declared filenames."""

import argparse
import json
import os
from pathlib import Path
import re
import sys

if __package__:
    from . import validate as profile
    from .bundled_files import windows_device_component
    from .unpack import check_owned, cleanup_created, identity
else:
    import validate as profile
    from bundled_files import windows_device_component
    from unpack import check_owned, cleanup_created, identity

BASENAME = re.compile(r"[a-z0-9][a-z0-9_-]*(?:\.[a-z0-9][a-z0-9_-]*)+")


def export_sources(source, output, *, tone_id=None, recipe=None):
    """Validate first, then export exact opaque bytes without overwriting."""
    document = profile.load_pak(Path(source).expanduser())
    profile.validate(document)
    selected = None
    if tone_id is not None or recipe is not None:
        selected = profile.select_recipe(document, tone_id=tone_id, recipe=recipe)
    entries = {}
    for item in document["recipes"]:
        if selected is not None and profile.recipe_key(item) != selected:
            continue
        for attachment in item.get("authoringSources", []):
            name = attachment["filename"]
            if not BASENAME.fullmatch(name) or windows_device_component(name) is not None:
                raise ValueError(f"unsafe authoring filename: {name!r}")
            if name in entries:
                raise ValueError(f"duplicate authoring filename {name!r}; select one tone or exact recipe")
            binding = profile.file_binding(item, attachment["fileKey"])
            entries[name] = document.authored_files[binding]
    if not entries:
        raise ValueError("no authoring sources in the selection")

    requested = Path(output).expanduser().absolute()
    destination = requested.parent.resolve(strict=True) / requested.name
    destination.mkdir(mode=0o700)
    owned = {"": identity(destination.lstat())}
    try:
        for name, data in sorted(entries.items()):
            check_owned(destination, owned)
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
            descriptor = os.open(destination / name, flags, 0o600)
            with os.fdopen(descriptor, "wb") as stream:
                owned[name] = identity(os.fstat(stream.fileno()))
                stream.write(data)
        for name in entries:
            check_owned(destination, owned, name)
    except Exception as error:
        if not cleanup_created(destination, owned):
            raise ValueError(f"{error}; output retained at {destination}: cleanup could not safely remove it") from error
        raise
    return {"output": str(destination), "files": sorted(entries)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", help="existing .tonepak archive or folder")
    parser.add_argument("output", help="new output folder inside an existing directory")
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--tone", help="offered tone ID; export its preferred recipe")
    selection.add_argument("--recipe", nargs=2, metavar=("ID", "REVISION"), help="select an exact included recipe")
    args = parser.parse_args()
    try:
        result = export_sources(args.source, args.output, tone_id=args.tone, recipe=args.recipe)
    except (OSError, ValueError, RuntimeError) as error:
        print(f"Cannot export authoring sources: {error}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
