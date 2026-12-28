#!/usr/bin/env python3
"""Validate the provisional Tonepak directory profile and authored gain presets."""

import argparse
import copy
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import sys
import struct
import zipfile
import zlib

if __package__:
    from . import bundled_files, bundled_ir, bundled_nam, bundled_vst3
    from .external_ir import resolve_dependencies, wav_shape
    from .schema_source import SCHEMA_DIRECTORY, load_schema
    from .player_types import check_types
    from .privacy import require_public_paths
    from .preview_ogg import opus_shape
    from .preview_wav import MAX_PREVIEW_BYTES, preview_shape as preview_wav_shape
else:
    import bundled_files
    import bundled_ir
    import bundled_nam
    import bundled_vst3
    from external_ir import resolve_dependencies, wav_shape
    from schema_source import SCHEMA_DIRECTORY, load_schema
    from player_types import check_types
    from privacy import require_public_paths
    from preview_ogg import opus_shape
    from preview_wav import MAX_PREVIEW_BYTES, preview_shape as preview_wav_shape

try:
    from jsonschema import Draft202012Validator
    from referencing import Registry, Resource
    import yaml
except ImportError:
    sys.exit("Install the dependencies in requirements.txt in your Python environment.")

LIVE_STATE_TYPE = "org.tonepak.vst3-initial-live-state"
SONG_STATE_TYPE = "org.tonepak.vst3-song-state"
FLEXIBLE_SONG_STATE_VERSION = "0.2-draft.1"
STATE_TYPES = ("org.tonepak.vst3-component-state", "org.tonepak.vst3-component-state-parameter", LIVE_STATE_TYPE, SONG_STATE_TYPE)
LIVE_PARAMETERS_TYPE = "org.tonepak.vst3-live-parameters"
PORTABLE_PARAMETERS_VERSION = "0.2-draft.1"
NAM_MODEL_TYPE = "org.tonepak.nam-model"
CHANNEL_MAP_TYPE = "org.tonepak.channel-map"
LINEAR_GAIN_VERSIONS = ("0.2-draft.1", "0.3-draft.1")
NORMALIZED_IR_VERSIONS = ("0.2-draft.1", "0.3-draft.1")
DEPENDENCY_TYPES = {
    **dict.fromkeys((*STATE_TYPES, LIVE_PARAMETERS_TYPE), "plugin"),
    "org.tonepak.cabinet-ir": "cabinet-ir",
    NAM_MODEL_TYPE: "nam-model",
}
MAX_BYTES = 1024 * 1024
MAX_TOTAL_BYTES = 8 * MAX_BYTES
MAX_ARCHIVE_BYTES = 16 * MAX_BYTES
MAX_ZIP_MEMBERS = 1024
MAX_YAML_EVENTS = 100000
MAX_DEPTH = 32
MAX_ANCESTRY = 64
SCHEMA_PATH = SCHEMA_DIRECTORY / "tonepak-directory-draft-1.schema.json"
SCHEMA = load_schema(SCHEMA_PATH.name)
MANIFEST_SCHEMA = load_schema("tonepak-manifest-draft-1.schema.json")
RECIPE_SCHEMA = load_schema("tonepak-recipe-draft-1.schema.json")
PRESET_SCHEMA = load_schema("tonepak-gain-preset-draft-1.schema.json")
REGISTRY = Registry().with_resources(
    (schema["$id"], Resource.from_contents(schema))
    for schema in (SCHEMA, MANIFEST_SCHEMA, RECIPE_SCHEMA, PRESET_SCHEMA)
)
VALIDATOR = Draft202012Validator(SCHEMA, registry=REGISTRY)
MANIFEST_VALIDATOR = Draft202012Validator(MANIFEST_SCHEMA, registry=REGISTRY)
RECIPE_VALIDATOR = Draft202012Validator(RECIPE_SCHEMA, registry=REGISTRY)
PRESET_VALIDATOR = Draft202012Validator(PRESET_SCHEMA, registry=REGISTRY)
POSIX_INTAKE = all(hasattr(os, flag) for flag in ("O_DIRECTORY", "O_NOFOLLOW", "O_NONBLOCK")) and os.open in os.supports_dir_fd
RECIPE_PATH = re.compile(r"(?:[a-z0-9_-]+/)*[a-z0-9_-]+\.json\Z")
PREVIEW_PATH = re.compile(r"(?:[a-z0-9_-]+/)*[a-z0-9_-]+\.(?:wav|ogg)\Z")
RESOURCE_PATH = re.compile(r"(?:[a-z0-9_-]+/)*[a-z0-9_-]+\.(?:json|bin)\Z")


class InvalidPak(ValueError):
    pass


class LoadedPak(dict):
    """Manifest data plus bounded snapshots of indexed payloads."""

    def __init__(self, document, authored_files, indexed_files=None, *, preview_files=None, bundled_files=None):
        super().__init__(document)
        self.authored_files = authored_files
        self.preview_files = preview_files or {}
        self.bundled_files = bundled_files or {}
        if indexed_files is not None:
            self.indexed_files = indexed_files


def check_values(value, depth=0):
    if depth > MAX_DEPTH:
        raise InvalidPak("JSON nesting exceeds 32 levels")
    if isinstance(value, str):
        if any(0xD800 <= ord(char) <= 0xDFFF for char in value):
            raise InvalidPak("surrogate code point in JSON string")
    elif isinstance(value, bool):
        pass
    elif isinstance(value, int):
        if abs(value) > 9007199254740991:
            raise InvalidPak("integer exceeds the canonical profile range")
    elif isinstance(value, list):
        for item in value:
            check_values(item, depth + 1)
    elif isinstance(value, dict):
        for key, item in value.items():
            check_values(key, depth + 1)
            check_values(item, depth + 1)
    else:
        raise InvalidPak("only strings, integers, booleans, arrays and objects are supported")


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise InvalidPak(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def reject_number(token):
    raise InvalidPak(f"unsupported JSON number token: {token}")


def parse_json(data):
    try:
        document = json.loads(
            data.decode("utf-8"), object_pairs_hook=unique_object,
            parse_float=reject_number, parse_constant=reject_number,
        )
        check_values(document)
    except (UnicodeError, json.JSONDecodeError, RecursionError, ValueError) as error:
        raise InvalidPak(str(error)) from error
    return document


def parse_yaml(data):
    """Compose bounded nodes, then construct only this profile's JSON values."""
    try:
        text = data.decode("utf-8")
        if text.startswith("\ufeff"):
            raise InvalidPak("YAML byte-order mark is not supported")
        depth = 0
        for count, event in enumerate(yaml.parse(text, Loader=yaml.SafeLoader), 1):
            if count > MAX_YAML_EVENTS:
                raise InvalidPak("YAML exceeds 100000 parser events")
            if isinstance(event, yaml.AliasEvent) or getattr(event, "anchor", None):
                raise InvalidPak("YAML anchors and aliases are prohibited")
            if getattr(event, "tag", None) is not None:
                raise InvalidPak("explicit YAML tags are prohibited")
            if isinstance(event, yaml.DocumentStartEvent) and (event.version or event.tags):
                raise InvalidPak("YAML directives are prohibited")
            if isinstance(event, (yaml.MappingStartEvent, yaml.SequenceStartEvent)):
                depth += 1
                if depth > MAX_DEPTH:
                    raise InvalidPak("YAML nesting exceeds 32 levels")
            elif isinstance(event, (yaml.MappingEndEvent, yaml.SequenceEndEvent)):
                depth -= 1

        def construct(node):
            if isinstance(node, yaml.MappingNode):
                pairs = []
                for key, value in node.value:
                    if not isinstance(key, yaml.ScalarNode) or key.tag != "tag:yaml.org,2002:str":
                        raise InvalidPak("YAML mapping keys must be strings; merges are prohibited")
                    pairs.append((key.value, construct(value)))
                return unique_object(pairs)
            if isinstance(node, yaml.SequenceNode):
                return [construct(value) for value in node.value]
            if node.tag == "tag:yaml.org,2002:str":
                return node.value
            if node.tag == "tag:yaml.org,2002:bool" and node.value in ("true", "false"):
                return node.value == "true"
            if node.tag == "tag:yaml.org,2002:int" and re.fullmatch(r"-?(0|[1-9][0-9]*)", node.value):
                return int(node.value)
            raise InvalidPak("unsupported YAML scalar; quote string labels and use JSON-style integers/booleans")

        node = yaml.compose(text, Loader=yaml.SafeLoader)
        if node is None:
            raise InvalidPak("empty YAML manifest")
        document = construct(node)
        check_values(document)
        return document
    except (UnicodeError, yaml.YAMLError, RecursionError, ValueError) as error:
        raise InvalidPak(str(error)) from error


def linklike(info):
    # Windows junctions and other reparse points need not have symlink mode bits.
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    )


class DirectoryIntake:
    """Bounded regular-file reads; the portable path assumes a stable directory."""

    def __init__(self, directory):
        self.path = Path(directory).resolve(strict=True)
        if not self.path.is_dir():
            raise InvalidPak("pak root must be a directory")
        self.root = os.open(self.path, os.O_RDONLY | os.O_DIRECTORY) if POSIX_INTAKE else None
        self.total = 0
        self.files = set()

    def close(self):
        if self.root is not None:
            os.close(self.root)

    def present(self, name):
        try:
            if self.root is None:
                (self.path / name).lstat()
            else:
                os.stat(name, dir_fd=self.root, follow_symlinks=False)
            return True
        except FileNotFoundError:
            return False

    def read_stream(self, stream, relative, limit=MAX_BYTES):
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or linklike(info):
            raise InvalidPak(f"file must be regular, not a symlink/reparse point: {relative}")
        if info.st_size > limit:
            raise InvalidPak(f"file exceeds {limit // MAX_BYTES} MiB: {relative}")
        if self.total + info.st_size > MAX_TOTAL_BYTES:
            raise InvalidPak("pak exceeds 8 MiB of indexed input")
        identity = (info.st_dev, info.st_ino)
        if identity in self.files:
            raise InvalidPak(f"duplicate physical file alias: {relative}")
        self.files.add(identity)
        data = stream.read(limit + 1)
        if len(data) > limit:
            raise InvalidPak(f"file exceeds {limit // MAX_BYTES} MiB: {relative}")
        self.total += len(data)
        if self.total > MAX_TOTAL_BYTES:
            raise InvalidPak("pak exceeds 8 MiB of indexed input")
        return data

    def read_portable(self, relative, limit=MAX_BYTES):
        candidate = self.path
        components = relative.split("/")
        for index, component in enumerate(components):
            candidate = candidate / component
            info = candidate.lstat()
            if linklike(info):
                raise InvalidPak(f"symlink/reparse point in indexed path: {relative}")
            if index < len(components) - 1:
                if not stat.S_ISDIR(info.st_mode):
                    raise InvalidPak(f"parent path is not a directory: {relative}")
            elif not stat.S_ISREG(info.st_mode):
                raise InvalidPak(f"file must be regular: {relative}")
        if not candidate.resolve(strict=True).is_relative_to(self.path):
            raise InvalidPak(f"path escapes pak root: {relative}")
        with candidate.open("rb") as stream:
            return self.read_stream(stream, relative, limit)

    def read(self, relative, limit=MAX_BYTES):
        parent = None
        try:
            if self.root is None:
                return self.read_portable(relative, limit)
            parent = os.dup(self.root)
            components = relative.split("/")
            for component in components[:-1]:
                child = os.open(component, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
                os.close(parent)
                parent = child
            descriptor = os.open(components[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
            with os.fdopen(descriptor, "rb") as stream:
                return self.read_stream(stream, relative, limit)
        except OSError as error:
            raise InvalidPak(f"symlink or unreadable path {relative}: {error.strerror}") from error
        finally:
            if parent is not None:
                os.close(parent)


class ZipIntake:
    """Bounded indexed reads from a flat-root ZIP; never extract archive paths."""

    def __init__(self, path):
        resolved = Path(path).resolve(strict=True)
        if not stat.S_ISREG(resolved.stat().st_mode):
            raise InvalidPak("ZIP container must be a regular file")
        flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
        self.stream = os.fdopen(os.open(resolved, flags), "rb")
        self.archive = None
        try:
            info = os.fstat(self.stream.fileno())
            if not stat.S_ISREG(info.st_mode) or linklike(info):
                raise InvalidPak("ZIP container must be a regular file")
            if info.st_size > MAX_ARCHIVE_BYTES:
                raise InvalidPak("ZIP container exceeds 16 MiB")
            # Bound central metadata before the standard ZIP reader constructs
            # member records. Require one ordinary archive, with no executable prefix, trailing
            # payload, multi-disk layout or ZIP64 count extensions.
            self.stream.seek(-min(info.st_size, 65557), os.SEEK_END)
            tail = self.stream.read(65557)
            end = tail.rfind(b"PK\x05\x06")
            if end < 0 or end + 22 > len(tail):
                raise InvalidPak("ZIP end record is missing or truncated")
            disk, central_disk, disk_count, count, central_size, central_offset, comment_size = struct.unpack_from("<HHHHLLH", tail, end + 4)
            if end + 22 + comment_size != len(tail):
                raise InvalidPak("ZIP has trailing data or an inconsistent comment")
            if disk or central_disk or disk_count != count or count == 65535 or central_offset == 4294967295 or central_size == 4294967295:
                raise InvalidPak("multi-disk or ZIP64 archive is unsupported")
            if count > MAX_ZIP_MEMBERS:
                raise InvalidPak("ZIP exceeds 1024 members")
            if central_size > MAX_BYTES:
                raise InvalidPak("ZIP central directory exceeds 1 MiB")
            self.archive = zipfile.ZipFile(self.stream, "r")
            members = self.archive.infolist()
            if count != len(members):
                raise InvalidPak("ZIP central member count disagrees")
            if members and min(member.header_offset for member in members) != 0:
                raise InvalidPak("ZIP prefix or concatenated archives are unsupported")
            self.members = {}
            aliases = {}
            kinds = {}
            declared = 0
            for member in members:
                name = member.orig_filename
                if (not name or name != member.filename or len(name) > 240 or "\\" in name
                        or not re.fullmatch(r"[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*/?", name)):
                    raise InvalidPak(f"unsafe ZIP member path: {name!r}")
                parts = name.rstrip("/").split("/")
                if any(part in (".", "..") or part.endswith(".") for part in parts):
                    raise InvalidPak(f"unsafe ZIP member path: {name!r}")
                directory = member.is_dir()
                relative = "/".join(parts)
                if relative in self.members:
                    raise InvalidPak(f"duplicate ZIP member: {relative}")
                mode = stat.S_IFMT(member.external_attr >> 16)
                if (mode not in (0, stat.S_IFDIR if directory else stat.S_IFREG)
                        or member.external_attr & 0x400
                        or bool(member.external_attr & 0x10) and not directory):
                    raise InvalidPak(f"ZIP member must be regular file/directory, not link or special: {relative}")
                if member.flag_bits & 0x41:
                    raise InvalidPak(f"encrypted ZIP member is unsupported: {relative}")
                if member.flag_bits & ~0x080E:
                    raise InvalidPak(f"unsupported ZIP flags: {relative}")
                if member.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                    raise InvalidPak(f"unsupported ZIP compression: {relative}")
                if member.extract_version > 20:
                    raise InvalidPak(f"unsupported ZIP version/feature: {relative}")
                if directory and member.file_size:
                    raise InvalidPak(f"ZIP directory has file data: {relative}")
                declared += member.file_size
                if declared > MAX_ARCHIVE_BYTES:
                    raise InvalidPak("ZIP advertised expansion exceeds 16 MiB")
                for index in range(1, len(parts) + 1):
                    prefix = "/".join(parts[:index])
                    folded = prefix.casefold()
                    if folded in aliases and aliases[folded] != prefix:
                        raise InvalidPak(f"case-colliding ZIP paths: {prefix}")
                    aliases[folded] = prefix
                    kind = "directory" if index < len(parts) or directory else "file"
                    if prefix in kinds and kinds[prefix] != kind:
                        raise InvalidPak(f"ZIP file/directory conflict: {prefix}")
                    kinds[prefix] = kind
                self.members[relative] = member
            self.total = 0
            self.files = set()
        except InvalidPak:
            self.close()
            raise
        except (OSError, UnicodeError, zipfile.BadZipFile, zipfile.LargeZipFile, RuntimeError, NotImplementedError, EOFError, struct.error, zlib.error) as error:
            self.close()
            raise InvalidPak(f"invalid ZIP: {error}") from error

    def close(self):
        if self.archive is not None:
            self.archive.close()
        self.stream.close()

    def present(self, name):
        return name in self.members

    def read(self, relative, limit=MAX_BYTES):
        member = self.members.get(relative)
        if member is None:
            raise InvalidPak(f"missing indexed ZIP member: {relative}")
        if member.is_dir():
            raise InvalidPak(f"indexed ZIP member must be a regular file: {relative}")
        if relative in self.files:
            raise InvalidPak(f"duplicate physical file alias: {relative}")
        if member.file_size > limit:
            raise InvalidPak(f"file exceeds {limit // MAX_BYTES} MiB: {relative}")
        if self.total + member.file_size > MAX_TOTAL_BYTES:
            raise InvalidPak("pak exceeds 8 MiB of indexed input")
        try:
            with self.archive.open(member, "r") as stream:
                data = stream.read(limit + 1)
        except (OSError, UnicodeError, zipfile.BadZipFile, RuntimeError, NotImplementedError, EOFError, struct.error, zlib.error) as error:
            raise InvalidPak(f"unreadable ZIP member {relative}: {error}") from error
        if len(data) > limit or len(data) != member.file_size:
            raise InvalidPak(f"ZIP member size exceeds bound or disagrees: {relative}")
        self.files.add(relative)
        self.total += len(data)
        return data


def load_directory(directory, *, capture_indexed=False):
    """Folder intake; the writer can opt into a bounded raw indexed snapshot."""
    return load_intake(DirectoryIntake(directory), capture_indexed=capture_indexed)


def load_pak(path):
    """Load either portable folder layout or its bounded ZIP representation."""
    return load_intake(DirectoryIntake(path) if Path(path).is_dir() else ZipIntake(path))


def bundled_assets(document):
    variants = bundled_vst3.indexed_assets(document)
    assets = {path: (entry, "VST3") for path, entry in variants.items()}
    for module, asset_type in ((bundled_nam, "NAM"), (bundled_ir, "cabinet IR")):
        for path, entry in module.indexed_assets(document).items():
            if assets.setdefault(path, (entry, asset_type))[0] != entry:
                raise InvalidPak(f"conflicting bundled file declarations: {path}")
    return assets


def load_intake(intake, *, capture_indexed=False):
    indexed_files = {} if capture_indexed else None

    def read(relative, limit=MAX_BYTES):
        data = intake.read(relative, limit)
        if indexed_files is not None:
            indexed_files[relative] = data
        return data

    try:
        single = intake.present("tonepak.json")
        split = intake.present("manifest.yaml")
        if single and split:
            raise InvalidPak("ambiguous layout: both tonepak.json and manifest.yaml are present")
        if single:
            document = parse_json(read("tonepak.json"))
        elif not split:
            raise InvalidPak("no recognized entry point: expected tonepak.json or manifest.yaml")
        else:
            manifest = parse_yaml(read("manifest.yaml"))
            if not isinstance(manifest, dict) or manifest.get("layout") != "tonepak-manifest-draft-1":
                raise InvalidPak("unsupported layout: expected tonepak-manifest-draft-1")
            validate_structure(manifest, MANIFEST_VALIDATOR)
            recipes = []
            for relative in manifest["recipes"]:
                # The schema provides the same bound; keep the intake boundary explicit.
                if len(relative) > 240 or not RECIPE_PATH.fullmatch(relative):
                    raise InvalidPak(f"unsafe recipe path: {relative}")
                recipe = parse_json(read(relative))
                validate_structure(recipe, RECIPE_VALIDATOR)
                recipes.append(recipe)
            document = {
                **{key: value for key, value in manifest.items() if key != "layout"},
                "format": "tonepak-directory-draft-1", "recipes": recipes,
            }
        authored_files = {}
        if isinstance(document, dict) and "resources" in document:
            validate_structure(document)
            cache = {}
            for binding, mapping in resource_bindings(document).items():
                relative = mapping["path"]
                if len(relative) > 240 or not RESOURCE_PATH.fullmatch(relative):
                    raise InvalidPak(f"unsafe resource path: {relative}")
                if relative not in cache:
                    cache[relative] = read(relative)
                authored_files[binding] = cache[relative]
        preview_files = {}
        if isinstance(document, dict) and "previews" in document:
            validate_structure(document)
            cache = {}
            for binding, preview in preview_bindings(document).items():
                relative = preview["path"]
                if len(relative) > 240 or not PREVIEW_PATH.fullmatch(relative):
                    raise InvalidPak(f"unsafe preview path: {relative}")
                if relative not in cache:
                    cache[relative] = read(relative, MAX_PREVIEW_BYTES)
                preview_files[binding] = cache[relative]
        bundle_files = {}
        if isinstance(document, dict) and any(key in document for key in ("bundledVst3", "bundledNam", "bundledIr")):
            validate_structure(document)
            for relative in bundled_assets(document):
                namespace = relative.split("/", 1)[0]
                limit = {"licenses": bundled_files.MAX_NOTICE_BYTES, "models": bundled_nam.MAX_MODEL_BYTES,
                         "plugins": bundled_vst3.MAX_BUNDLE_FILE_BYTES, "irs": bundled_ir.MAX_IR_BYTES}[namespace]
                bundle_files[relative] = read(relative, limit)
        # Keep malformed non-object inputs available to normal schema diagnostics.
        return (LoadedPak(document, authored_files, indexed_files, preview_files=preview_files, bundled_files=bundle_files)
                if isinstance(document, dict) else document)
    finally:
        intake.close()


def canonical_bytes(value):
    check_values(value)
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def logical_document(document):
    """Remove collection-local storage mappings, never recipe file declarations."""
    if document.get("format") == "tonepak-directory-draft-1":
        logical = {key: value for key, value in document.items() if key != "resources"}
        if "previews" in logical:
            logical["previews"] = [{key: value for key, value in preview.items() if key != "path"}
                                   for preview in logical["previews"]]
        return logical
    return document


def fingerprint(document):
    logical = {key: value for key, value in logical_document(document).items() if key != "fingerprint"}
    return "sha256:" + hashlib.sha256(canonical_bytes(logical)).hexdigest()


def file_fingerprint(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


def validate_structure(document, validator=VALIDATOR):
    check_values(document)
    error = next(validator.iter_errors(document), None)
    if error:
        location = "/".join(str(part) for part in error.absolute_path) or "manifest"
        raise InvalidPak(f"schema at {location}: {error.message}")


def recipe_key(recipe):
    return recipe["id"], recipe["revision"]


def file_binding(recipe, key):
    return (*recipe_key(recipe), recipe["fingerprint"], key)


def authored_stages(recipe):
    """Stages authored here; inherited stages retain their declaring recipe scope."""
    return recipe.get("stages", []) + [
        edit["stage"] for edit in recipe.get("edits", []) if edit["op"] in ("replace-stage", "add-stage")
    ]


def song_state_allows_block_size(blocks, frames):
    """Check the chosen VST3 maximum against a schema-validated declaration."""
    if blocks is None:
        return True
    if isinstance(blocks, int):
        return frames == blocks
    if isinstance(blocks, list):
        return frames in blocks
    return blocks["minimum"] <= frames <= blocks["maximum"]


def validate_block_choices(processing, label):
    blocks, preferred = processing.get("blockFrames"), processing.get("preferredBlockFrames")
    if isinstance(blocks, dict) and blocks["minimum"] > blocks["maximum"]:
        raise InvalidPak(f"{label} minimum block size exceeds its maximum")
    if preferred is not None and not song_state_allows_block_size(blocks, preferred):
        raise InvalidPak(f"preferred {label} block size is outside its declared limits")


def validate_amplitude(value, maximum, label, *, positive=False):
    amplitude = float(value)
    if (value != value.strip() or not math.isfinite(amplitude) or not 0 <= amplitude <= maximum
            or (positive and amplitude == 0)):
        raise InvalidPak(f"{label} is outside its declared limits")


def validate_live_stage_settings(implementation):
    kind, version = implementation["type"], implementation["version"]
    settings = implementation["settings"]
    if kind == LIVE_PARAMETERS_TYPE:
        validate_block_choices(settings.get("processing", {}), "live VST3")
        ids = [assignment["id"] for assignment in settings["parameters"]]
        if len(ids) != len(set(ids)):
            raise InvalidPak("duplicate live VST3 parameter ID")
        for assignment in settings["parameters"]:
            validate_amplitude(assignment["normalizedValue"], 1.0, "normalized live VST3 parameter")
    elif kind == "org.tonepak.gain" and version in LINEAR_GAIN_VERSIONS:
        validate_amplitude(settings["linearGain"], 16.0, "linear gain")
    elif kind == "org.tonepak.cabinet-ir" and version in NORMALIZED_IR_VERSIONS:
        validate_amplitude(settings["normalizationL2Target"], 1.0, "cabinet normalization target", positive=True)
        validate_amplitude(settings["outputGain"], 64.0, "cabinet output gain")


def live_stage_layouts(stage):
    """Return the ordered input/output layouts for a shared live stage."""
    implementation = stage.get("implementation", {})
    kind = implementation.get("type")
    if kind == NAM_MODEL_TYPE:
        return "mono", "mono"
    if kind == CHANNEL_MAP_TYPE:
        if stage["bypass"]:
            raise InvalidPak("a layout-changing channel map cannot be bypassed")
        return ("mono", "stereo") if implementation["settings"]["mode"] == "mono-to-stereo" else ("stereo", "mono")
    if kind in ("org.tonepak.gain", "org.tonepak.cabinet-ir") and implementation["version"] == "0.3-draft.1":
        layout = implementation["settings"]["layout"]
        return layout, layout
    if (kind in (LIVE_PARAMETERS_TYPE, SONG_STATE_TYPE, "org.tonepak.gain", "org.tonepak.gain-preset")
            or (kind == "org.tonepak.cabinet-ir" and implementation["version"] in NORMALIZED_IR_VERSIONS)):
        return "stereo", "stereo"
    return None


def live_chain_layouts(stages):
    layouts = [live_stage_layouts(stage) for stage in stages]
    if not layouts or None in layouts:
        return None
    for index, (left, right) in enumerate(zip(layouts, layouts[1:])):
        if left[1] != right[0]:
            raise InvalidPak(f"live chain layout mismatch before stage {stages[index + 1]['id']}")
    return layouts[0][0], layouts[-1][1]


def resource_bindings(document):
    """Account for every recipe-local declaration, including included bases."""
    declarations = {}
    recipes = {}
    for recipe in document["recipes"]:
        identity = recipe_key(recipe)
        if identity in recipes:
            raise InvalidPak(f"duplicate recipe ID/revision: {identity}")
        recipes[identity] = recipe
        keys = set()
        for authored in recipe.get("files", []):
            if authored["key"] in keys:
                raise InvalidPak(f"duplicate recipe-local file key: {authored['key']}")
            keys.add(authored["key"])
            declarations[file_binding(recipe, authored["key"])] = authored
        used = set()
        for stage in authored_stages(recipe):
            implementation = stage.get("implementation", {})
            if implementation.get("type") in STATE_TYPES:
                used.add(implementation["settings"]["componentStateKey"])
                if (implementation["type"], implementation["version"]) == (SONG_STATE_TYPE, FLEXIBLE_SONG_STATE_VERSION):
                    validate_block_choices(implementation["settings"]["processing"], "song-state")
            elif implementation.get("type") == "org.tonepak.gain-preset":
                used.add(implementation["settings"]["presetKey"])
            used.update(implementation.get("fileKeys", []))
        source_keys = set()
        stage_ids = {stage["id"] for stage in authored_stages(recipe)}
        for source in recipe.get("authoringSources", []):
            key = source["fileKey"]
            if key in source_keys:
                raise InvalidPak(f"duplicate authoring source key: {key}")
            if key in used:
                raise InvalidPak(f"authoring source key is used for playback: {key}")
            if key not in keys:
                raise InvalidPak(f"authoring source key is not declared: {key}")
            if "bytes" not in declarations[file_binding(recipe, key)]:
                raise InvalidPak(f"authoring source {key} requires an exact byte count")
            if "stageId" in source and source["stageId"] not in stage_ids:
                raise InvalidPak(f"authoring source {key} must name a locally authored stage")
            source_keys.add(key)
        used.update(source_keys)
        if used != keys:
            raise InvalidPak(f"preset keys and authored file declarations disagree: {identity}")
    mappings = {}
    for mapping in document.get("resources", []):
        reference = mapping["recipe"]
        included = recipes.get(recipe_key(reference))
        if included is None or included["fingerprint"] != reference["fingerprint"]:
            raise InvalidPak("resource mapping does not name an exact included recipe")
        binding = file_binding(reference, mapping["key"])
        if binding not in declarations:
            raise InvalidPak(f"resource mapping names an undeclared key: {mapping['key']}")
        if binding in mappings:
            raise InvalidPak(f"duplicate resource mapping: {binding}")
        mappings[binding] = mapping
    if declarations.keys() != mappings.keys():
        raise InvalidPak("missing resource mapping for an authored file")
    return mappings


def verify_authored_files(document, authored_files):
    bindings = resource_bindings(document)
    declarations = {
        file_binding(recipe, authored["key"]): authored
        for recipe in document["recipes"] for authored in recipe.get("files", [])
    }
    values = {}
    state_keys = {file_binding(recipe, stage["implementation"]["settings"]["componentStateKey"])
                  for recipe in document["recipes"] for stage in authored_stages(recipe)
                  if stage.get("implementation", {}).get("type") in STATE_TYPES}
    gain_keys = {file_binding(recipe, stage["implementation"]["settings"]["presetKey"])
                 for recipe in document["recipes"] for stage in authored_stages(recipe)
                 if stage.get("implementation", {}).get("type") == "org.tonepak.gain-preset"}
    if state_keys & gain_keys:
        raise InvalidPak("authored file key has incompatible state and JSON-preset uses")
    for binding in bindings:
        data = authored_files.get(binding)
        if not isinstance(data, bytes):
            raise InvalidPak(f"authored bytes unavailable; use load_directory: {binding}")
        if file_fingerprint(data) != declarations[binding]["fingerprint"]:
            raise InvalidPak(f"authored file fingerprint mismatch: {binding}")
        declared_bytes = declarations[binding].get("bytes")
        if declared_bytes is not None and declared_bytes != len(data):
            raise InvalidPak("authored file byte count mismatch")
        if binding in state_keys:
            if declared_bytes is None or not 0 < len(data) <= 65536:
                raise InvalidPak("component state requires an exact nonempty byte count up to 65536")
            values[binding] = data
            continue
        if binding not in gain_keys:
            # Unknown extension data is copied/verified as bytes, never decoded.
            values[binding] = data
            continue
        preset = parse_json(data)
        validate_structure(preset, PRESET_VALIDATOR)
        values[binding] = preset["gainMilliDb"]
    return values


def validate_dependency_declarations(document):
    for recipe in document["recipes"]:
        keys = [dependency["key"] for dependency in recipe.get("dependencies", [])]
        if len(keys) != len(set(keys)):
            raise InvalidPak(f"duplicate recipe-local dependency key: {recipe_key(recipe)}")
        if recipe["completeness"] == "outline":
            used = {key for stage in authored_stages(recipe) for key in stage.get("dependencyKeys", [])}
        else:
            used = {stage["implementation"]["settings"]["dependencyKey"]
                    for stage in authored_stages(recipe)
                    if stage.get("implementation", {}).get("type") in DEPENDENCY_TYPES}
            used.update(key for stage in authored_stages(recipe) for key in stage["implementation"].get("dependencyKeys", []))
        if used != set(keys):
            label = "outline stages" if recipe["completeness"] == "outline" else "authored stages"
            raise InvalidPak(f"{label} and dependency declarations disagree: {recipe_key(recipe)}")
        portable_keys, native_keys, song_state_keys, other_native_keys = set(), set(), set(), set()
        plugin_keys = {item["key"] for item in recipe.get("dependencies", []) if item["kind"] == "plugin"}
        for stage in authored_stages(recipe):
            implementation = stage.get("implementation")
            if "gearRequirements" in stage:
                bindings = set(stage.get("dependencyKeys", []))
                if implementation:
                    bindings.update(implementation.get("dependencyKeys", []))
                    if DEPENDENCY_TYPES.get(implementation["type"]) == "plugin":
                        bindings.add(implementation["settings"]["dependencyKey"])
                if len(bindings & plugin_keys) != 1:
                    raise InvalidPak("gear requirements must bind exactly one plug-in dependency")
            if implementation is None:
                continue
            validate_live_stage_settings(implementation)
            expected = DEPENDENCY_TYPES.get(implementation["type"])
            if expected:
                declaration = next(item for item in recipe["dependencies"] if item["key"] == implementation["settings"]["dependencyKey"])
                if declaration["kind"] != expected:
                    raise InvalidPak("stage dependency kind disagrees with its implementation")
                if expected == "plugin":
                    if (implementation["type"], implementation["version"]) == bundled_vst3.PORTABLE_PARAMETERS:
                        if declaration.get("acceptedVersions"):
                            raise InvalidPak("portable VST3 parameter stages require exactly the authored version")
                        portable_keys.add(declaration["key"])
                    else:
                        native_keys.add(declaration["key"])
                        if (implementation["type"], implementation["version"]) == (SONG_STATE_TYPE, FLEXIBLE_SONG_STATE_VERSION):
                            song_state_keys.add(declaration["key"])
                        else:
                            other_native_keys.add(declaration["key"])
                if (implementation["type"] == "org.tonepak.cabinet-ir" and implementation["version"] in NORMALIZED_IR_VERSIONS
                        and declaration["wav"]["sampleRate"] != 48000):
                    raise InvalidPak("live cabinet IR requires a 48 kHz dependency")

        if portable_keys & native_keys:
            raise InvalidPak("portable and exact/native VST3 stages must use separate dependency keys")
        explicit_platform_keys = portable_keys | (song_state_keys - other_native_keys)
        if any("windowsRawClassId" in dep and dep["key"] not in explicit_platform_keys
               for dep in recipe.get("dependencies", [])):
            raise InvalidPak("windowsRawClassId requires a portable VST3 parameter or 0.2 song-state dependency")


def materialize_stage(recipe, wire_stage, preset_values):
    """Bind only this stage's explicitly authored local keys to its exact owner."""
    stage = copy.deepcopy(wire_stage)
    implementation = stage.get("implementation", {})
    if implementation.get("fileKeys"):
        stage["fileSources"] = [{
            "recipe": {field: recipe[field] for field in ("id", "revision", "fingerprint")},
            "key": key,
        } for key in implementation["fileKeys"]]
    dependency_keys = stage.get("dependencyKeys", []) + implementation.get("dependencyKeys", [])
    if dependency_keys:
        stage["dependencySources"] = [{
            "recipe": {field: recipe[field] for field in ("id", "revision", "fingerprint")},
            "key": key,
        } for key in dependency_keys]
    if implementation.get("type") == "org.tonepak.gain-preset":
        settings = implementation["settings"]
        binding = file_binding(recipe, settings["presetKey"])
        if preset_values is None or binding not in preset_values:
            raise InvalidPak("preset-backed stage requires verified authored bytes")
        settings.setdefault("gainMilliDb", preset_values[binding])
        stage["presetSource"] = {
            "recipe": {key: recipe[key] for key in ("id", "revision", "fingerprint")},
            "key": settings["presetKey"],
        }
    elif implementation.get("type") in DEPENDENCY_TYPES:
        stage["dependencySource"] = {
            "recipe": {field: recipe[field] for field in ("id", "revision", "fingerprint")},
            "key": implementation["settings"]["dependencyKey"],
        }
        if implementation["type"] in STATE_TYPES:
            binding = file_binding(recipe, implementation["settings"]["componentStateKey"])
            if preset_values is None or not isinstance(preset_values.get(binding), bytes):
                raise InvalidPak("component-state stage requires verified authored bytes")
            stage["stateSource"] = {
                "recipe": {field: recipe[field] for field in ("id", "revision", "fingerprint")},
                "key": implementation["settings"]["componentStateKey"],
            }
    return stage


def insertion_index(chain, position, moving_id=None):
    """Resolve one explicit position against the current chain, excluding a moved stage."""
    if "at" in position:
        return 0 if position["at"] == "first" else len(chain)
    relation = "before" if "before" in position else "after"
    anchor = position[relation]
    if anchor == moving_id:
        raise InvalidPak("stage cannot anchor its own move")
    for index, stage in enumerate(chain):
        if stage["id"] == anchor:
            return index + (relation == "after")
    raise InvalidPak(f"stage position anchor missing: {anchor}")


def reconstruct(document, preset_values=None):
    """Semantic checks after structure validation; does not verify fingerprints."""
    recipes = {}
    for recipe in document["recipes"]:
        key = recipe_key(recipe)
        if key in recipes:
            raise InvalidPak(f"duplicate recipe ID/revision: {key}")
        recipes[key] = recipe

    def exact(reference):
        key = recipe_key(reference)
        if key not in recipes:
            raise InvalidPak(f"missing exact recipe: {key}")
        if recipes[key]["fingerprint"] != reference["fingerprint"]:
            raise InvalidPak(f"conflicting recipe fingerprint: {key}")
        return key

    resolved = {}
    visiting = set()

    def resolve(key):
        if key in visiting:
            raise InvalidPak(f"ancestry cycle at {key}")
        if key in resolved:
            return resolved[key]
        if len(visiting) >= MAX_ANCESTRY:
            raise InvalidPak("ancestry exceeds 64 recipes")
        visiting.add(key)
        recipe = recipes[key]
        if recipe["kind"] == "recipe":
            chain = [materialize_stage(recipe, stage, preset_values) for stage in recipe["stages"]]
            ancestry = [key]
        else:
            base_key = exact(recipe["base"])
            inherited = resolve(base_key)
            ancestry = inherited["ancestry"] + [key]
            if len(ancestry) > MAX_ANCESTRY:
                raise InvalidPak("ancestry exceeds 64 recipes")
            chain = copy.deepcopy(inherited["stages"])
            by_id = {stage["id"]: stage for stage in chain}
            used_ids = set(by_id)
            for edit in recipe["edits"]:
                if edit["op"] == "add-stage":
                    stage_id = edit["stage"]["id"]
                    if stage_id in used_ids:
                        raise InvalidPak(f"added stage ID already used: {stage_id}")
                    if len(chain) >= 256:
                        raise InvalidPak("resulting chain exceeds 256 stages")
                    position = insertion_index(chain, edit["position"])
                    added = materialize_stage(recipe, edit["stage"], preset_values)
                    chain.insert(position, added)
                    by_id[stage_id] = added
                    used_ids.add(stage_id)
                    continue
                stage = by_id.get(edit["stageId"])
                if stage is None:
                    raise InvalidPak(f"edit target missing: {edit['stageId']}")
                if edit["op"] == "remove-stage":
                    chain.remove(stage)
                    del by_id[edit["stageId"]]
                    continue
                if edit["op"] == "move-stage":
                    remaining = [item for item in chain if item["id"] != edit["stageId"]]
                    position = insertion_index(remaining, edit["position"], edit["stageId"])
                    remaining.insert(position, stage)
                    chain = remaining
                    continue
                if edit["op"] == "replace-stage":
                    if edit["stage"]["id"] != edit["stageId"]:
                        raise InvalidPak("replacement stage ID must equal its target stage ID")
                    replacement = materialize_stage(recipe, edit["stage"], preset_values)
                    position = next(index for index, item in enumerate(chain) if item["id"] == edit["stageId"])
                    chain[position] = replacement
                    by_id[edit["stageId"]] = replacement
                    continue
                implementation = stage.get("implementation", {})
                if edit["op"] == "set-vst3-parameter":
                    if implementation.get("type") not in ("org.tonepak.vst3-component-state", "org.tonepak.vst3-component-state-parameter") or implementation.get("version") not in ("0.1-draft.1", "0.2-draft.1"):
                        raise InvalidPak("native parameter edit requires a supported component-state stage")
                    previous = implementation["settings"].get("parameter")
                    if previous and (previous["nativeId"], previous["domain"]) != (edit["nativeId"], edit["domain"]):
                        raise InvalidPak("this profile permits only one distinct native parameter per stage")
                    implementation["type"] = "org.tonepak.vst3-component-state-parameter"
                    implementation["settings"]["parameter"] = {field: edit[field] for field in ("nativeId", "domain", "value")}
                    # A native ParamID may select gear; the reference cannot infer its semantics.
                    if "gearRequirements" in edit:
                        stage["gearRequirements"] = copy.deepcopy(edit["gearRequirements"])
                    else:
                        stage.pop("gearRequirements", None)
                    continue
                if implementation.get("type") not in ("org.tonepak.gain", "org.tonepak.gain-preset") or implementation.get("version") != "0.1-draft.1":
                    raise InvalidPak(f"edit target is not a supported gain stage: {stage['id']}")
                implementation["settings"][edit["parameter"]] = edit["value"]
        ids = [stage["id"] for stage in chain]
        if len(ids) != len(set(ids)):
            raise InvalidPak(f"duplicate stage ID in {key}")
        if recipe["completeness"] == "complete" and not chain:
            raise InvalidPak("complete resulting chain must contain at least one stage")
        if recipe["completeness"] == "complete" and any("implementation" not in stage for stage in chain):
            raise InvalidPak(f"incomplete resulting chain: {key}")
        visiting.remove(key)
        resolved[key] = {"stages": chain, "ancestry": ancestry}
        return resolved[key]

    for key in recipes:
        resolve(key)
    tone_ids = set()
    for tone in document["tones"]:
        if tone["id"] in tone_ids:
            raise InvalidPak(f"duplicate tone ID: {tone['id']}")
        tone_ids.add(tone["id"])
        preferred = exact(tone["preferred"])
        offered = {preferred}
        for alternative in tone.get("alternatives", []) + tone.get("fallbacks", []):
            identity = exact(alternative)
            if identity in offered:
                raise InvalidPak(f"duplicate recipe choice in tone: {tone['id']}")
            offered.add(identity)
    return resolved


def preview_key(reference):
    return (*recipe_key(reference), reference["fingerprint"])


def preview_bindings(document):
    """One curator-owned preview per exact included recipe; paths are storage."""
    included = {preview_key(recipe) for recipe in document["recipes"]}
    bindings = {}
    for preview in document.get("previews", []):
        key = preview_key(preview["recipe"])
        if key not in included:
            raise InvalidPak("preview does not name an exact included recipe")
        if key in bindings:
            raise InvalidPak("duplicate preview for exact recipe")
        bindings[key] = preview
    return bindings


def preview_shape(data, media_type=None):
    """Inspect an encoded preview. A declared type must agree with the bytes."""
    if not 0 < len(data) <= MAX_PREVIEW_BYTES:
        raise ValueError("preview must fit 4 MiB")
    if media_type is None:
        media_type = "audio/ogg" if data.startswith(b"OggS") else "audio/wav"
    if media_type == "audio/ogg":
        return opus_shape(data)
    if media_type == "audio/wav":
        return preview_wav_shape(data)
    raise ValueError("unsupported preview media type")


def verify_previews(document):
    files = getattr(document, "preview_files", {})
    facts, inspected = {}, {}
    for binding, preview in preview_bindings(document).items():
        data = files.get(binding)
        if not isinstance(data, bytes):
            raise InvalidPak("preview bytes unavailable; use load_pak")
        path = preview["path"]
        media = preview["mediaType"]
        suffix = {"audio/wav": "wav", "audio/ogg": "ogg"}.get(media)
        if not suffix or not path.endswith("." + suffix):
            raise InvalidPak("preview path does not match media type")
        if path not in inspected:
            try:
                inspected[path] = (data, file_fingerprint(data), preview_shape(data, media))
            except ValueError as error:
                raise InvalidPak(f"invalid preview {suffix.upper()}: {error}") from error
        stored, digest, shape = inspected[path]
        if data is not stored and data != stored:
            raise InvalidPak("inconsistent preview snapshot for shared path")
        if len(data) != preview["bytes"] or digest != preview["fingerprint"]:
            raise InvalidPak("preview byte count or fingerprint mismatch")
        facts[binding] = shape
    return facts


def preview_bytes(document, reference):
    """Return verified original audio bytes or None without loading a decoder."""
    validate(document)
    key = preview_key(reference)
    if key not in {preview_key(recipe) for recipe in document["recipes"]}:
        raise InvalidPak("preview selection does not name an exact included recipe")
    return getattr(document, "preview_files", {}).get(key)


def validate(document, *, authored_files=None):
    validate_structure(document)
    for recipe in document["recipes"]:
        if recipe["fingerprint"] != fingerprint(recipe):
            raise InvalidPak(f"recipe fingerprint mismatch: {recipe_key(recipe)}")
    if document["fingerprint"] != fingerprint(document):
        raise InvalidPak("pak fingerprint mismatch")
    if authored_files is None:
        authored_files = getattr(document, "authored_files", {})
    preset_values = verify_authored_files(document, authored_files)
    validate_dependency_declarations(document)
    verify_previews(document)
    bundle_files = getattr(document, "bundled_files", {})
    for path, (entry, asset_type) in bundled_assets(document).items():
        bundled_files.verify_file(path, entry, bundle_files.get(path), asset_type=asset_type)
    bundled_ir.verify_shapes(document, bundle_files, wav_shape)
    reconstructed = reconstruct(document, preset_values)
    for recipe in reconstructed.values():
        live_chain_layouts(recipe["stages"])
    return reconstructed


def list_tones(document):
    """List distinct manual/fallback offers from a validated pak; availability is separate."""
    recipes = {recipe_key(recipe): recipe for recipe in document["recipes"]}

    def choice(reference):
        recipe = recipes[recipe_key(reference)]
        return {"name": recipe["name"], "completeness": recipe["completeness"],
                "recipe": copy.deepcopy(reference)}

    return {"scope": "tone-offers", "pak": {
        field: document[field] for field in ("id", "revision", "fingerprint")},
        "automaticSubstitution": any(tone.get("fallbacks") for tone in document["tones"]),
        "tones": [{"id": tone["id"], "name": tone["name"],
                   **({"aliases": copy.deepcopy(tone["aliases"])} if "aliases" in tone else {}),
                   "preferred": choice(tone["preferred"]),
                   "alternatives": [choice(reference) for reference in tone.get("alternatives", [])],
                   "fallbacks": [choice(reference) for reference in tone.get("fallbacks", [])],
                   **({"recommendation": tone["recommendation"]} if "recommendation" in tone else {})}
                  for tone in document["tones"]]}


def redistribution_view(owner):
    """Report a supplied declaration only, never infer or combine permission."""
    if "redistribution" not in owner:
        return {"status": "unspecified"}
    return {"status": "declared", "declaration": copy.deepcopy(owner["redistribution"])}


def catalog_view(document, reconstructed):
    """Separate edition-owned metadata from pak-owned curation after validation."""
    recipes = {recipe_key(recipe): recipe for recipe in document["recipes"]}
    preview_facts = verify_previews(document)

    def reference(recipe):
        return {field: recipe[field] for field in ("id", "revision", "fingerprint")}

    return {"scope": "catalog-metadata",
            "curation": {"pak": reference(document), "name": document["name"],
                         "curators": copy.deepcopy(document["curators"]),
                         "redistribution": redistribution_view(document),
                         "automaticSubstitution": any(tone.get("fallbacks") for tone in document["tones"]),
                         "tones": list_tones(document)["tones"],
                         **({"previews": [{**copy.deepcopy(preview),
                                           preview["mediaType"].split("/")[1]: preview_facts[preview_key(preview["recipe"])]}
                                           for preview in document["previews"]]} if "previews" in document else {})},
            "recipes": [{"recipe": reference(recipe), "name": recipe["name"],
                         "kind": recipe["kind"], "completeness": recipe["completeness"],
                         "toners": copy.deepcopy(recipe["toners"]),
                         "authoredMetadata": {field: copy.deepcopy(recipe[field])
                                              for field in ("subject", "intendedScope", "inputGuidance", "designedFor",
                                                            "authoringSources") if field in recipe},
                         "redistribution": redistribution_view(recipe),
                         "authoredFiles": [{**{field: copy.deepcopy(value) for field, value in authored.items() if field != "redistribution"},
                                            "redistribution": redistribution_view(authored)}
                                           for authored in recipe.get("files", [])],
                         "ancestry": [reference(recipes[key]) for key in reconstructed[recipe_key(recipe)]["ancestry"]]}
                        for recipe in document["recipes"]]}


def select_recipe(document, *, tone_id=None, recipe=None, alternative=None):
    """Choose from a validated pak; a tone's manual choices never auto-substitute."""
    if alternative is not None and tone_id is None:
        raise InvalidPak("alternative selection requires a tone ID")
    if (tone_id is None) == (recipe is None):
        raise InvalidPak("select exactly one tone ID or direct recipe ID/revision")
    if recipe is not None:
        selected = tuple(recipe)
        if not any(recipe_key(item) == selected for item in document["recipes"]):
            raise InvalidPak("selected recipe ID/revision is not included")
        return selected
    tone = next((tone for tone in document["tones"] if tone["id"] == tone_id), None)
    if tone is None:
        raise InvalidPak("selected tone ID is not offered in this pak")
    if alternative is None:
        return recipe_key(tone["preferred"])
    selected = tuple(alternative)
    if not any(recipe_key(reference) == selected for reference in tone.get("alternatives", [])):
        raise InvalidPak("selected alternative is not offered for this tone")
    return selected


def select_tone(document, reconstructed, tone_id, *, supported=None, candidates=None,
                moduleinfo=None, plugin_inventories=None):
    """Select a known compatible offer using declarations/inventory, never plugin loading.

    Requires validated inputs. Manual alternatives are never automatic candidates.
    Compatibility here covers complete authorship, types and external dependencies;
    it does not certify playback, permissions, or actual plugin execution.
    """
    tone = next((item for item in document["tones"] if item["id"] == tone_id), None)
    if tone is None:
        raise InvalidPak("selected tone ID is not offered in this pak")
    recipes = {recipe_key(recipe): recipe for recipe in document["recipes"]}
    result = {"scope": "declared-compatibility-selection", "pak": {
        field: document[field] for field in ("id", "revision", "fingerprint")},
        "tone": tone_id, "status": "unknown", "selection": "none", "assessments": [],
        "manualAlternatives": copy.deepcopy(tone.get("alternatives", []))}
    offers = [("preferred", tone["preferred"])] + [("fallback", reference) for reference in tone.get("fallbacks", [])]
    for role, reference in offers:
        selected = recipe_key(reference)
        recipe = recipes[selected]
        types = check_types(document, reconstructed, selected, supported)
        dependencies = resolve_dependencies(document, reconstructed, selected, candidates,
                                             moduleinfo=moduleinfo, plugin_inventories=plugin_inventories)
        statuses = {types["status"], dependencies["status"]}
        status = "unmet" if "unmet" in statuses else "unknown" if "unknown" in statuses else "met"
        # An outline can describe available dependencies but not a complete sound.
        if recipe["completeness"] != "complete" and status == "met":
            status = "unknown"
        result["assessments"].append({"role": role, "name": recipe["name"],
                                      "recipe": copy.deepcopy(reference), "status": status,
                                      "types": types, "dependencies": dependencies})
        if status == "met":
            result.update(status="met", selection=role, selected=copy.deepcopy(reference),
                          reason="preferred-known-compatible" if role == "preferred" else "first-known-compatible-fallback")
            return result
    result["status"] = "unknown" if any(item["status"] == "unknown" for item in result["assessments"]) else "unmet"
    result["reason"] = "no-known-compatible-offer"
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", help="folder or ZIP .tonepak containing root tonepak.json or manifest.yaml")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check-privacy", action="store_true", help="validate and check indexed files for recognizable creator-local paths")
    mode.add_argument("--fingerprints", action="store_true", help="print calculated hashes; does not certify validity")
    mode.add_argument("--canonical", action="store_true", help="validate and emit the complete canonical logical document")
    mode.add_argument("--resolve", action="store_true", help="report a selected recipe's external dependencies as JSON")
    mode.add_argument("--auto-select", action="store_true", help="choose preferred or first known compatible fallback using declared types and dependency inventory; no execution")
    mode.add_argument("--catalog", action="store_true", help="show exact authored recipe metadata separately from pak curation as JSON")
    mode.add_argument("--list-tones", action="store_true", help="list preferred, manual alternatives and ordered fallbacks as JSON")
    mode.add_argument("--check-types", action="store_true", help="report selected-chain types against an explicit player inventory")
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--tone", help="package-local tone ID for a selected check")
    selection.add_argument("--recipe", nargs=2, metavar=("ID", "REVISION"), help="exact included recipe edition for a selected check")
    parser.add_argument("--alternative", nargs=2, metavar=("ID", "REVISION"), help="explicit manual choice offered by --tone, for a selected check")
    parser.add_argument("--candidate", action="append", help="explicit local IR candidate file; repeat up to 64 times")
    parser.add_argument("--vst3-moduleinfo", action="append", help="explicit trusted installed moduleinfo JSON; no binary loading")
    parser.add_argument("--plugin-inventory", action="append", help="explicit trusted host VST3 class inventory JSON")
    parser.add_argument("--supported-type", nargs=2, action="append", metavar=("TYPE", "VERSION"), help="exact type/version supported by the requesting player; for --check-types or --auto-select")
    args = parser.parse_args()
    if args.auto_select and (not args.tone or args.alternative is not None):
        parser.error("--auto-select requires --tone and cannot use --alternative or --recipe")
    if args.alternative is not None and not args.tone:
        parser.error("--alternative requires --tone")
    if (args.resolve or args.check_types) and not (args.tone or args.recipe):
        parser.error("selected checks require --tone or --recipe")
    if not (args.resolve or args.check_types or args.auto_select) and (args.tone or args.recipe or args.candidate is not None or args.vst3_moduleinfo or args.plugin_inventory):
        parser.error("selection and external inventory arguments require --resolve, --check-types, --auto-select")
    if args.candidate is not None and len(args.candidate) > 64:
        parser.error("at most 64 --candidate files are supported")
    if len(args.vst3_moduleinfo or []) + len(args.plugin_inventory or []) > 16:
        parser.error("at most 16 plugin metadata inputs are supported")
    if args.supported_type is not None and not (args.check_types or args.auto_select):
        parser.error("--supported-type requires --check-types or --auto-select")
    if args.supported_type is not None and (len(args.supported_type) > 64 or any(len(kind) > 256 or len(version) > 80 for kind, version in args.supported_type)):
        parser.error("player type inventory exceeds bounds")
    if args.check_types and (args.candidate is not None or args.vst3_moduleinfo or args.plugin_inventory):
        parser.error("--check-types does not inspect external inventories")
    try:
        if args.check_privacy:
            path = Path(args.directory)
            intake = DirectoryIntake(path) if path.is_dir() else ZipIntake(path)
            document = load_intake(intake, capture_indexed=True)
            validate(document)
            if isinstance(intake, ZipIntake) and (intake.archive.comment or any(
                    member.comment or (not member.is_dir() and name not in document.indexed_files)
                    for name, member in intake.members.items())):
                raise InvalidPak("sharing audit could not review unindexed ZIP files or comments; repack the indexed files")
            require_public_paths(document.indexed_files)
            print("No recognizable creator-local paths found in indexed files (not a privacy guarantee).")
            return 0
        document = load_pak(args.directory)
        if args.fingerprints:
            validate_structure(document)
            for recipe in document["recipes"]:
                print(f"recipe {recipe['id']} @ {recipe['revision']}: {fingerprint(recipe)}")
            print(f"pak {document['id']} @ {document['revision']}: {fingerprint(document)}")
            print("Diagnostic only: stored fingerprints and semantic relationships were not verified.")
            return 0
        resolved = validate(document)
        if args.auto_select:
            try:
                receipt = select_tone(document, resolved, args.tone, supported=args.supported_type,
                                      candidates=args.candidate, moduleinfo=args.vst3_moduleinfo,
                                      plugin_inventories=args.plugin_inventory)
            except InvalidPak as error:
                parser.error(str(error))
            print(json.dumps(receipt, ensure_ascii=False, indent=2))
            return {"met": 0, "unmet": 1, "unknown": 3}[receipt["status"]]
        if args.catalog:
            print(json.dumps(catalog_view(document, resolved), ensure_ascii=False, indent=2))
            return 0
        if args.list_tones:
            print(json.dumps(list_tones(document), ensure_ascii=False, indent=2))
            return 0
        if args.resolve or args.check_types:
            try:
                selected = select_recipe(document, tone_id=args.tone, recipe=args.recipe, alternative=args.alternative)
            except InvalidPak as error:
                parser.error(str(error))
            if args.check_types:
                receipt = check_types(document, resolved, selected, args.supported_type)
                print(json.dumps(receipt, ensure_ascii=False, indent=2))
                for requirement in receipt["requirements"]:
                    if requirement["status"] == "unmet":
                        print(f"UNSUPPORTED TYPE: {requirement['type']} @ {requirement['version']} (stages: {', '.join(requirement['stages'])})", file=sys.stderr)
                return {"met": 0, "unmet": 1, "unknown": 3}[receipt["status"]]
            receipt = resolve_dependencies(document, resolved, selected, args.candidate,
                                           moduleinfo=args.vst3_moduleinfo, plugin_inventories=args.plugin_inventory)
            print(json.dumps(receipt, ensure_ascii=False, indent=2))
            return {"met": 0, "unmet": 1, "unknown": 3}[receipt["status"]]
        if args.canonical:
            sys.stdout.buffer.write(canonical_bytes(logical_document(document)))
            return 0
        print(f"VALID directory profile draft 1: {document['name']}")
        print(f"{len(document['recipes'])} recipes; {len(document['tones'])} offered tones")
        recipes = {recipe_key(recipe): recipe for recipe in document["recipes"]}
        for key, result in resolved.items():
            recipe = recipes[key]
            print(f"  {recipe['name']} @ {key[1]} ({recipe['completeness']})")
            for ancestor in result["ancestry"]:
                source = recipes[ancestor]
                names = ", ".join(toner["name"] for toner in source["toners"]) or "unknown authorship"
                print(f"    credit: {source['name']} — {names}")
            for stage in result["stages"]:
                settings = stage.get("implementation", {}).get("settings")
                description = (f"gainMilliDb={settings['gainMilliDb']}, bypass={stage['bypass']}" if "gainMilliDb" in (settings or {}) else "component state; not executed" if settings else "outline only")
                implementation = stage.get("implementation", {})
                if "fileKeys" in implementation:
                    description = f"{implementation['type']} @ {implementation['version']}; opaque instructions preserved, not executed"
                print(f"    {stage['id']}: {description}")
                if "presetSource" in stage:
                    source = stage["presetSource"]
                    print(f"      preset: {source['key']} from {source['recipe']['id']} @ {source['recipe']['revision']}")
                if "dependencySource" in stage:
                    source = stage["dependencySource"]
                    print(f"      dependency: {source['key']} from {source['recipe']['id']} @ {source['recipe']['revision']} (not resolved)")
                for source in stage.get("dependencySources", []):
                    if recipe["completeness"] == "outline":
                        print(f"      plugin requirement: {source['key']} (inventory not resolved; outline only)")
                    else:
                        print(f"      declared dependency: {source['key']} (inventory not resolved)")
        return 0
    except (ValueError, OSError, RecursionError) as error:
        print(f"INVALID: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
