#!/usr/bin/env python3
"""Read validated Tonepaks and project host-neutral catalog, chain and resource data."""
import argparse
import base64
import copy
import json
import sys

if __package__:
    from . import compatibility, validate as profile
else:
    import compatibility
    import validate as profile


def reference(item):
    return {field: item[field] for field in ("id", "revision", "fingerprint")}


class Tonepak:
    """A validated, bounded snapshot of a folder or archive; never executes its content."""

    def __init__(self, path):
        self._document = profile.load_pak(path)
        self._reconstructed = profile.validate(self._document)
        self._recipes = {profile.recipe_key(recipe): recipe for recipe in self._document["recipes"]}
        self._authored = {
            profile.file_binding(recipe, item["key"]): item
            for recipe in self._document["recipes"] for item in recipe.get("files", [])
        }
        self._dependencies = {
            profile.file_binding(recipe, item["key"]): item
            for recipe in self._document["recipes"] for item in recipe.get("dependencies", [])
        }
        self._mappings = profile.resource_bindings(self._document)
        self._bundled = profile.bundled_assets(self._document)

    @property
    def identity(self):
        """Exact logical package identity of this validated snapshot."""
        return reference(self._document)

    def catalog(self):
        """Pak curation, aliases, exact offers and authored metadata, independent of host support."""
        return profile.catalog_view(self._document, self._reconstructed)

    def match(self, query):
        """Example exact lookup policy: ID first, then name/aliases; do not resolve ambiguity."""
        offers = profile.list_tones(self._document)["tones"]
        matches = [tone for tone in offers if tone["id"] == query]
        if not matches:
            matches = [tone for tone in offers if query == tone["name"] or query in tone.get("aliases", ())]
        return {"query": query, "pak": self.identity,
                "status": "matched" if len(matches) == 1 else "ambiguous" if matches else "missing",
                "matches": matches}

    def chain(self, *, tone_id=None, recipe=None, alternative=None):
        """Reconstruct one exact selection; describes requirements, never certifies playability."""
        selected = profile.select_recipe(self._document, tone_id=tone_id, recipe=recipe, alternative=alternative)
        owner = self._recipes[selected]
        rebuilt = self._reconstructed[selected]
        stages = copy.deepcopy(rebuilt["stages"])
        files, dependencies = {}, {}
        for stage in stages:
            sources = list(stage.get("fileSources", []))
            sources.extend(stage[key] for key in ("presetSource", "stateSource") if key in stage)
            for source in sources:
                binding = profile.file_binding(source["recipe"], source["key"])
                row = files.setdefault(binding, {
                    **copy.deepcopy(source), "declaration": copy.deepcopy(self._authored[binding]),
                    "path": self._mappings[binding]["path"],
                    "bytes": len(self._document.authored_files[binding]), "stages": [],
                })
                if stage["id"] not in row["stages"]:
                    row["stages"].append(stage["id"])
            sources = list(stage.get("dependencySources", []))
            if "dependencySource" in stage:
                sources.append(stage["dependencySource"])
            for source in sources:
                binding = profile.file_binding(source["recipe"], source["key"])
                row = dependencies.setdefault(binding, {
                    **copy.deepcopy(source), "declaration": copy.deepcopy(self._dependencies[binding]),
                    "stages": [],
                })
                if stage["id"] not in row["stages"]:
                    row["stages"].append(stage["id"])
        fingerprints = {binding: item["fingerprint"] for binding, item in self._authored.items()}
        return {
            "scope": "reconstructed-chain", "pak": self.identity,
            "recipe": reference(owner), "completeness": owner["completeness"],
            "ancestry": [reference(self._recipes[key]) for key in rebuilt["ancestry"]],
            "stages": stages, "authoredFiles": list(files.values()), "dependencies": list(dependencies.values()),
            "declaredTypeRequirements": profile.check_types(self._document, self._reconstructed, selected),
            "declaredDependencyRequirements": profile.resolve_dependencies(self._document, self._reconstructed, selected),
            "activePluginRequirements": [item for stage in stages
                                         for item in compatibility.stage_requirements(stage, self._dependencies, fingerprints)],
            # These are format declarations, not locally eligible or trusted binaries.
            "pakBundledResources": {field: copy.deepcopy(self._document[field])
                                    for field in ("bundledNam", "bundledIr", "bundledVst3")
                                    if field in self._document},
            "nativePreparation": "not-assessed",
        }

    def read_resource(self, path, fingerprint):
        """Read verified snapshot payload by exact indexed path and expected content fingerprint."""
        for binding, mapping in self._mappings.items():
            if mapping["path"] == path and self._authored[binding]["fingerprint"] == fingerprint:
                return self._document.authored_files[binding]
        for binding, preview in profile.preview_bindings(self._document).items():
            if preview["path"] == path and preview["fingerprint"] == fingerprint:
                return self._document.preview_files[binding]
        if path in self._bundled and self._bundled[path][0]["fingerprint"] == fingerprint:
            return self._document.bundled_files[path]
        raise profile.InvalidPak("resource path and fingerprint do not name a verified indexed payload")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pak", help="folder or ZIP .tonepak")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("catalog", help="list curation and authored metadata")
    match = commands.add_parser("match", help="find exact ID, name or alias")
    match.add_argument("query")
    chain = commands.add_parser("chain", help="reconstruct a selected recipe without preparing it")
    selection = chain.add_mutually_exclusive_group(required=True)
    selection.add_argument("--tone", help="exact package-local tone ID")
    selection.add_argument("--recipe", nargs=2, metavar=("ID", "REVISION"))
    chain.add_argument("--alternative", nargs=2, metavar=("ID", "REVISION"),
                       help="explicit manual alternative of the selected tone")
    resource = commands.add_parser("resource", help="return verified payload bytes as base64 JSON")
    resource.add_argument("path", help="exact indexed pak-relative path")
    resource.add_argument("fingerprint", help="expected sha256: content fingerprint")
    args = parser.parse_args()
    if args.command == "chain" and args.alternative and not args.tone:
        parser.error("--alternative requires --tone")
    try:
        pak = Tonepak(args.pak)
        if args.command == "catalog":
            result = pak.catalog()
        elif args.command == "match":
            result = pak.match(args.query)
        elif args.command == "chain":
            result = pak.chain(tone_id=args.tone, recipe=args.recipe, alternative=args.alternative)
        else:
            data = pak.read_resource(args.path, args.fingerprint)
            result = {"pak": pak.identity, "path": args.path, "fingerprint": args.fingerprint, "bytes": len(data),
                      "encoding": "base64", "data": base64.b64encode(data).decode("ascii")}
        # ASCII-escaped JSON is portable even when a host's console uses a legacy encoding.
        print(json.dumps(result, indent=2))
        return 0
    except (ValueError, OSError, RecursionError) as error:
        print(json.dumps({"error": str(error)}), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
