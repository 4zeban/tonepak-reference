"""Bounded bundle declarations, exact-byte snapshots, and explicit preparation."""

from contextlib import contextmanager
from pathlib import Path
import platform
import re
import sys
import sysconfig
import tempfile

if __package__:
    from . import bundled_files
else:
    import bundled_files


MAX_BUNDLE_FILE_BYTES = 8 * 1024 * 1024
PORTABLE_PATH = re.compile(r"[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*\Z")


PORTABLE_PARAMETERS = ("org.tonepak.vst3-live-parameters", "0.2-draft.1")


def canonical_class_id(raw_class_id, target):
    """Convert published Windows factory bytes into VST3 GUID text order."""
    if target != "windows-x86_64":
        return raw_class_id
    raw = bytes.fromhex(raw_class_id)
    return (raw[:4][::-1] + raw[4:6][::-1] + raw[6:8][::-1] + raw[8:]).hex().upper()


def module_path(variant):
    name = Path(variant["bundle"]).stem
    if variant["target"].startswith("macos-"):
        return f"Contents/MacOS/{name}"
    return f"Contents/x86_64-win/{name}.vst3"


def portable_variant_matches(dependency, variant):
    if variant["version"] != dependency["authoredVersion"]:
        return False
    if variant["target"] == "windows-x86_64" and "windowsRawClassId" in dependency:
        return variant["classId"] == dependency["windowsRawClassId"]
    return canonical_class_id(variant["classId"], variant["target"]) == dependency["classId"]


def indexed_assets(document):
    variants = document.get("bundledVst3", [])
    if not variants:
        return {}
    requirements, portable_requirements = set(), []
    for recipe in document["recipes"]:
        stages = recipe.get("stages", []) + [edit["stage"] for edit in recipe.get("edits", [])
                                             if edit["op"] in ("replace-stage", "add-stage")]
        portable_keys = {impl["settings"]["dependencyKey"] for stage in stages if
                         (impl := stage.get("implementation") or {}) and
                         (impl.get("type"), impl.get("version")) == PORTABLE_PARAMETERS}
        for dep in recipe.get("dependencies", []):
            if dep["kind"] != "plugin":
                continue
            if dep["key"] in portable_keys or "windowsRawClassId" in dep:
                portable_requirements.append(dep)
            else:
                requirements.update((dep["classId"], version) for version in
                                    (dep["authoredVersion"], *dep.get("acceptedVersions", ())))
    assets, bundles, identities = {}, {}, set()
    prefixes, directory_paths, file_paths = {}, set(), set()
    for variant in variants:
        target, bundle = variant["target"], variant["bundle"]
        if not bundle.startswith(f"plugins/{target}/"):
            raise ValueError(f"bundled VST3 path must name its target: {bundle}")
        identity = (variant["classId"], variant["version"], target)
        if identity in identities or (identity[:2] not in requirements and not any(
                portable_variant_matches(dep, variant) for dep in portable_requirements)):
            raise ValueError("bundled VST3 variant must uniquely match an included class/version requirement")
        identities.add(identity)
        files = {entry["path"]: entry for entry in variant["files"]}
        notices = {entry["path"]: entry for entry in variant["notices"]}
        if len(files) != len(variant["files"]) or len(notices) != len(variant["notices"]):
            raise ValueError("duplicate bundled VST3 file or notice")
        if bundle in bundles and bundles[bundle] != (files, notices):
            raise ValueError(f"conflicting bundled VST3 snapshots: {bundle}")
        bundles[bundle] = (files, notices)
        required = [module_path(variant)]
        if target.startswith("macos-"):
            required.append("Contents/Info.plist")
        if any(path not in files or not files[path]["bytes"] for path in required):
            raise ValueError(f"bundled VST3 lacks a nonempty native entry or bundle metadata: {bundle}")
        for path, entry in notices.items():
            if not bundled_files.NOTICE_PATH.fullmatch(path) or not 1 <= entry["bytes"] <= bundled_files.MAX_NOTICE_BYTES:
                raise ValueError(f"invalid bundled VST3 license notice: {path}")
        for path, entry in {**{f"{bundle}/{path}": entry for path, entry in files.items()}, **notices}.items():
            parts = path.split("/")
            if (len(path) > 240 or not PORTABLE_PATH.fullmatch(path) or bundled_files.windows_device_component(path)
                    or any(part.endswith(".") for part in parts)):
                raise ValueError(f"unsafe bundled VST3 path: {path}")
            for index in range(1, len(parts) + 1):
                prefix = "/".join(parts[:index])
                existing = prefixes.setdefault(prefix.lower(), prefix)
                is_directory = index < len(parts)
                if prefix != existing or prefix in (file_paths if is_directory else directory_paths):
                    raise ValueError(f"colliding bundled VST3 path: {path}")
                (directory_paths if is_directory else file_paths).add(prefix)
            if assets.setdefault(path, entry) != entry:
                raise ValueError(f"conflicting bundled VST3 file declarations: {path}")
    return assets


def verify_file(path, entry, data):
    bundled_files.verify_file(path, entry, data, asset_type="VST3")


def current_targets():
    machine = platform.machine().lower()
    architecture = {"arm64": "arm64", "aarch64": "arm64", "x86_64": "x86_64", "amd64": "x86_64"}.get(machine)
    if sys.platform == "darwin" and architecture:
        return (f"macos-{architecture}", "macos-universal")
    if sys.platform == "win32" and sysconfig.get_platform() == "win-amd64":
        return ("windows-x86_64",)
    return ()


def select_variant(document, requirement):
    targets = current_targets()
    for version in (requirement["authoredVersion"], *requirement.get("acceptedVersions", [])):
        for target in targets:
            for variant in document.get("bundledVst3", []):
                if (variant["target"], variant["classId"], variant["version"]) == (target, requirement["classId"], version):
                    return variant
    raise ValueError("selected VST3 has no bundled variant for this host and accepted class/version")


@contextmanager
def prepare_bundle(document, variant):
    """Materialize selected, validated bytes privately for an explicit host invocation."""
    if variant not in document.get("bundledVst3", []):
        raise ValueError("selected bundle is not declared in this pak")
    indexed_assets(document)
    with tempfile.TemporaryDirectory(prefix="tonepak-vst3-") as temporary:
        bundle = Path(temporary) / Path(variant["bundle"]).name
        for entry in variant["files"]:
            path = f"{variant['bundle']}/{entry['path']}"
            data = document.bundled_files.get(path)
            verify_file(path, entry, data)
            destination = bundle / entry["path"]
            destination.parent.mkdir(parents=True, exist_ok=True)
            with destination.open("xb") as stream:
                stream.write(data)
        if variant["target"].startswith("macos-"):
            (bundle / module_path(variant)).chmod(0o700)
        yield bundle
