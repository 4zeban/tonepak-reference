"""Index cabinet IRs by exact dependency bytes without changing recipe identity."""
import re

if __package__:
    from .bundled_files import MAX_NOTICE_BYTES, NOTICE_PATH, windows_device_component
else:
    from bundled_files import MAX_NOTICE_BYTES, NOTICE_PATH, windows_device_component

MAX_IR_BYTES = 4 * 1024 * 1024
IR_PATH = re.compile(r"irs/(?:[a-z0-9_-]+/)*[a-z0-9_-]+\.wav\Z")


def identity(entry):
    return entry["fingerprint"], entry["bytes"]


def find(document, dependency):
    return next((entry for entry in document.get("bundledIr", []) if identity(entry) == identity(dependency)), None)


def indexed_assets(document):
    irs = document.get("bundledIr", [])
    if not irs:
        return {}
    required = {identity(dep) for recipe in document["recipes"] for dep in recipe.get("dependencies", [])
                if dep["kind"] == "cabinet-ir"}
    assets, fingerprints = {}, set()
    for ir in irs:
        path = ir["path"]
        if not IR_PATH.fullmatch(path) or len(path) > 240 or windows_device_component(path):
            raise ValueError(f"unsafe bundled cabinet IR path: {path}")
        if path in assets or ir["fingerprint"] in fingerprints or identity(ir) not in required:
            raise ValueError(f"bundled cabinet IR must uniquely match an included exact IR dependency: {path}")
        fingerprints.add(ir["fingerprint"])
        assets[path] = ir
        notices = set()
        for notice in ir["notices"]:
            relative = notice["path"]
            if (not NOTICE_PATH.fullmatch(relative) or len(relative) > 240 or windows_device_component(relative)
                    or not 1 <= notice["bytes"] <= MAX_NOTICE_BYTES):
                raise ValueError(f"invalid bundled cabinet IR license notice: {relative}")
            if relative in notices or assets.setdefault(relative, notice) != notice:
                raise ValueError(f"duplicate or conflicting bundled cabinet IR license notice: {relative}")
            notices.add(relative)
    return assets


def verify_shapes(document, files, wav_shape):
    entries = {identity(entry): entry["path"] for entry in document.get("bundledIr", [])}
    if not entries:
        return
    shapes = {path: wav_shape(files[path]) for path in entries.values()}
    for recipe in document["recipes"]:
        for dep in recipe.get("dependencies", []):
            if dep["kind"] != "cabinet-ir":
                continue
            path = entries.get(identity(dep))
            if path is not None and shapes[path] != dep["wav"]:
                raise ValueError(f"bundled cabinet IR WAV shape differs from its recipe declaration: {path}")
