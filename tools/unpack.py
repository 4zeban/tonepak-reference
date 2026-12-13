#!/usr/bin/env python3
"""Unpack a validated ZIP Tonepak's indexed files into a new editable folder."""

import argparse
import json
import os
from pathlib import Path
import stat
import sys

if __package__:
    from . import validate as profile
    from .bundled_files import windows_device_component
else:
    import validate as profile
    from bundled_files import windows_device_component

WINDOWS_PATHS = os.name == "nt"


def identity(info):
    return info.st_dev, info.st_ino, stat.S_IFMT(info.st_mode)


def check_owned(destination, owned, relative=""):
    """Check the reserved root and every created parent before a write/cleanup."""
    prefixes = [""]
    if relative:
        parts = relative.split("/")
        prefixes += ["/".join(parts[:index]) for index in range(1, len(parts) + 1)]
    for prefix in prefixes:
        path = destination / prefix
        info = path.lstat()
        if prefix not in owned or profile.linklike(info) or identity(info) != owned[prefix]:
            raise ValueError(f"created output path changed: {path}")


def cleanup_created(destination, owned):
    """Remove only recorded creations, never recursively delete a directory tree."""
    try:
        check_owned(destination, owned)
    except (OSError, ValueError):
        return not destination.exists() and not destination.is_symlink()
    for relative in sorted((name for name in owned if name), key=lambda name: (name.count("/"), name), reverse=True):
        path = destination / relative
        try:
            check_owned(destination, owned, relative)
            if stat.S_ISDIR(owned[relative][2]):
                path.rmdir()
            else:
                path.unlink()
        except FileNotFoundError:
            pass
        except (OSError, ValueError):
            # A replacement or unexpected user entry is retained, not removed.
            continue
    try:
        check_owned(destination, owned)
        destination.rmdir()
        return True
    except (OSError, ValueError):
        return False


def unpack_archive(source, output):
    """Validate indexed archive snapshots before reserving a new output directory."""
    requested = Path(output).expanduser().absolute()
    destination = requested.parent.resolve(strict=True) / requested.name
    if not destination.parent.is_dir():
        raise ValueError("output parent must be an existing directory")
    if destination.exists() or destination.is_symlink():
        raise ValueError("output folder must not already exist")
    document = profile.load_intake(profile.ZipIntake(Path(source).expanduser()), capture_indexed=True)
    reconstructed = profile.validate(document)
    snapshot = document.indexed_files
    if WINDOWS_PATHS:
        for relative in snapshot:
            if windows_device_component(relative) is not None:
                raise ValueError(f"Windows device name cannot be materialized: {relative}")

    owned = {}
    reserved = False
    try:
        destination.mkdir()  # Exclusive reservation: an existing/racing destination wins.
        reserved = True
        owned[""] = identity(destination.lstat())
        for relative, data in sorted(snapshot.items()):
            parts = relative.split("/")
            for index in range(1, len(parts)):
                parent = "/".join(parts[:index])
                if parent not in owned:
                    check_owned(destination, owned, "/".join(parts[:index - 1]))
                    (destination / parent).mkdir()
                    owned[parent] = identity((destination / parent).lstat())
            check_owned(destination, owned, "/".join(parts[:-1]))
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
            descriptor = os.open(destination / relative, flags, 0o666)
            with os.fdopen(descriptor, "wb") as stream:
                owned[relative] = identity(os.fstat(stream.fileno()))
                if profile.linklike(os.fstat(stream.fileno())) or not stat.S_ISREG(owned[relative][2]):
                    raise ValueError(f"output must be a regular file: {relative}")
                stream.write(data)
        check_owned(destination, owned)
        reopened = profile.load_directory(destination, capture_indexed=True)
        if (profile.validate(reopened) != reconstructed or reopened != document
                or reopened.authored_files != document.authored_files or reopened.indexed_files != snapshot):
            raise ValueError("editable folder differs from the validated archive snapshot")
    except Exception as error:
        if reserved and not cleanup_created(destination, owned):
            raise ValueError(f"{error}; output retained at {destination}: cleanup could not safely remove every created path") from error
        raise
    return {"scope": "tonepak-indexed-unpacking", "status": "unpacked", "output": str(destination),
            "pak": {key: document[key] for key in ("id", "revision", "fingerprint")},
            "recipes": [{key: recipe[key] for key in ("id", "revision", "fingerprint")} for recipe in document["recipes"]],
            "entries": sorted(snapshot)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", help="existing ZIP .tonepak; single-file or split layout")
    parser.add_argument("output", help="new editable folder path in an existing directory")
    args = parser.parse_args()
    try:
        receipt = unpack_archive(args.source, args.output)
    except (ValueError, OSError, RuntimeError) as error:
        print(f"NOT UNPACKED: {error}", file=sys.stderr)
        return 1
    print(json.dumps(receipt, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
