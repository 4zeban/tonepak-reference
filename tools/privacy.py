"""Best-effort private-path audit of the exact bounded indexed bytes."""
import re

PATH = re.compile(
    r"(?i)(?:"
    r"(?:/(?:Users|home)/|/(?:private/)?var/folders/)[^\x00\s<>\"'/]+"
    r"|/Volumes/[^\x00\r\n<>\"'/]+/"
    r"|[a-z]:[\\/]+(?:Users|Documents and Settings)[\\/]+[^\x00\s<>\"'\\/]+"
    r"|file:(?:/|%2f){3}[^\x00\s<>\"']+"
    r")"
)


def private_path_members(indexed_files):
    """Report member names only, never the detected path or username."""
    hits = []
    for member, data in sorted(indexed_files.items()):
        texts = [data.decode("utf-8", errors="ignore")]
        if b"\0" in data:
            texts += [data[offset:].decode(encoding, errors="ignore")
                      for encoding in ("utf-16-le", "utf-16-be") for offset in (0, 1)]
        if any(PATH.search(text.replace(r"\/", "/")) for text in texts):
            hits.append(member)
    return hits


def require_public_paths(indexed_files):
    hits = private_path_members(indexed_files)
    if hits:
        raise ValueError("possible creator-local paths in indexed members: " + ", ".join(hits))
