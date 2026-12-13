"""Portable paths and exact-byte checks shared by bundled assets."""

import hashlib
import re


MAX_NOTICE_BYTES = 1024 * 1024
WINDOWS_DEVICES = {"CON", "PRN", "AUX", "NUL", *[f"COM{i}" for i in range(1, 10)], *[f"LPT{i}" for i in range(1, 10)]}
NOTICE_PATH = re.compile(r"licenses/(?:[a-z0-9_-]+/)*[a-z0-9_-]+\.txt\Z")


def windows_device_component(relative):
    return next((part for part in relative.split("/") if part.split(".", 1)[0].upper() in WINDOWS_DEVICES), None)


def verify_file(path, entry, data, *, asset_type):
    if data is None or len(data) != entry["bytes"] or "sha256:" + hashlib.sha256(data).hexdigest() != entry["fingerprint"]:
        raise ValueError(f"bundled {asset_type} file fingerprint or length mismatch: {path}")
    if path.startswith("licenses/"):
        if b"\0" in data or not data.decode("utf-8").strip():
            raise ValueError(f"bundled {asset_type} license notice must contain UTF-8 text: {path}")
