"""Index NAM models by the exact original bytes required by recipes."""

import re

if __package__:
    from .bundled_files import MAX_NOTICE_BYTES, NOTICE_PATH, windows_device_component
else:
    from bundled_files import MAX_NOTICE_BYTES, NOTICE_PATH, windows_device_component


MAX_MODEL_BYTES = 2 * 1024 * 1024
MODEL_PATH = re.compile(r"models/(?:[a-z0-9_-]+/)*[a-z0-9_-]+\.nam\Z")


def identity(entry):
    return entry["fingerprint"], entry["bytes"]


def find(document, dependency):
    return next((entry for entry in document.get("bundledNam", []) if identity(entry) == identity(dependency)), None)


def indexed_assets(document):
    models = document.get("bundledNam", [])
    if not models:
        return {}
    required = {identity(dep) for recipe in document["recipes"] for dep in recipe.get("dependencies", [])
                if dep["kind"] == "nam-model"}
    assets, fingerprints = {}, set()
    for model in models:
        path = model["path"]
        if len(path) > 240 or not MODEL_PATH.fullmatch(path) or windows_device_component(path):
            raise ValueError(f"unsafe bundled NAM path: {path}")
        if path in assets or model["fingerprint"] in fingerprints or identity(model) not in required:
            raise ValueError(f"bundled NAM model must uniquely match an included exact NAM dependency: {path}")
        fingerprints.add(model["fingerprint"])
        assets[path] = model
        paths = set()
        for notice in model["notices"]:
            relative = notice["path"]
            if (len(relative) > 240 or not NOTICE_PATH.fullmatch(relative) or windows_device_component(relative)
                    or not 1 <= notice["bytes"] <= MAX_NOTICE_BYTES):
                raise ValueError(f"invalid bundled NAM license notice: {relative}")
            if relative in paths or assets.setdefault(relative, notice) != notice:
                raise ValueError(f"duplicate or conflicting bundled NAM license notice: {relative}")
            paths.add(relative)
    return assets
