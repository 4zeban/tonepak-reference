#!/usr/bin/env python3
"""Package a valid Tonepak folder's indexed files into a new ZIP .tonepak."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import tempfile
import sys
import zipfile

if __package__:
    from . import validate as profile
    from .privacy import require_public_paths
else:
    import validate as profile
    from privacy import require_public_paths


def pack_directory(source, output, *, for_distribution=False):
    """Validate exact source snapshots, verify a staged archive, publish exclusively."""
    source = Path(source).expanduser().resolve(strict=True)
    requested = Path(output).expanduser().absolute()
    destination = requested.parent.resolve(strict=True) / requested.name
    if not destination.parent.is_dir():
        raise ValueError("output parent must be an existing directory")
    if destination.suffix != ".tonepak":
        raise ValueError("output must use the .tonepak suffix")
    if destination.exists() or destination.is_symlink():
        raise ValueError("output must not already exist")

    document = profile.load_directory(source, capture_indexed=True)
    reconstructed = profile.validate(document)
    snapshot = document.indexed_files
    if for_distribution:
        require_public_paths(snapshot)
    with tempfile.TemporaryDirectory(prefix=".tonepak-pack-", dir=destination.parent) as temporary:
        staged = Path(temporary) / "verified.tonepak"
        with zipfile.ZipFile(staged, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for name, data in sorted(snapshot.items()):
                archive.writestr(name, data)
        reopened = profile.load_intake(profile.ZipIntake(staged), capture_indexed=True)
        if (profile.validate(reopened) != reconstructed or reopened != document
                or reopened.authored_files != document.authored_files or reopened.indexed_files != snapshot):
            raise ValueError("staged archive differs from the validated source snapshot")
        digest = hashlib.sha256(staged.read_bytes()).hexdigest()
        archive_bytes = staged.stat().st_size
        # Same-filesystem hard-link publication is atomic and refuses an existing
        # path, including one created after the early check. No partial-copy fallback.
        os.link(staged, destination)
    return {"scope": "tonepak-folder-packaging", "status": "packaged", "output": str(destination),
            "pak": {key: document[key] for key in ("id", "revision", "fingerprint")},
            "recipes": [{key: recipe[key] for key in ("id", "revision", "fingerprint")} for recipe in document["recipes"]],
            "entries": sorted(snapshot), "archiveBytes": archive_bytes, "archiveSha256": digest}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", help="valid Tonepak folder; single-file or split layout")
    parser.add_argument("output", help="new .tonepak ZIP path in an existing directory")
    parser.add_argument("--for-distribution", action="store_true", help="reject recognized creator-local paths without changing bytes")
    args = parser.parse_args()
    try:
        receipt = pack_directory(args.source, args.output, for_distribution=args.for_distribution)
    except (ValueError, OSError, zipfile.BadZipFile, zipfile.LargeZipFile, RuntimeError) as error:
        print(f"NOT PACKAGED: {error}", file=sys.stderr)
        return 1
    print(json.dumps(receipt, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
