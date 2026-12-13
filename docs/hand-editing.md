# Tonepak hand-editing guide

The current draft supports two directory layouts: one plain UTF-8 JSON file,
`tonepak.json`, or a YAML index with separate recipe JSON files. You can read
either in a text editor. Its fingerprints mean a
sound edit involves more than changing a number: publish a new revision,
recalculate the affected logical content, and update exact references.

This is the practical companion to the [directory profile](https://github.com/4zeban/tonepak-spec/blob/main/spec/directory-profile.md).
It covers the current profile. The [split layout](https://github.com/4zeban/tonepak-spec/blob/main/spec/manifest-layout.md) and
[authored JSON gain presets](https://github.com/4zeban/tonepak-spec/blob/main/spec/authored-files.md) are supported; ZIP packaging,
vendor presets, and IR files are not.

## Contents

1. [Start from a valid copy](#1-start-from-a-valid-copy)
2. [Choose the right identity change](#2-choose-the-right-identity-change)
3. [Publish another chorus revision](#3-publish-another-chorus-revision)
4. [Edit curation only](#4-edit-curation-only)
5. [Propagate hashes by hand](#5-propagate-hashes-by-hand)
6. [Edit the split layout](#6-edit-the-split-layout)
7. [Common mistakes](#7-common-mistakes)

## 1. Start from a valid copy

Use Python 3.10+ with the dependencies in `requirements.txt` (including PyYAML). Run commands from
the repository root. Replace `python3` with your environment's Python command
where needed. The executable blocks below use a POSIX shell; the Python bodies
can also be saved as scripts and run from the repository root.

```sh
python3 tools/validate.py examples/night-signal.tonepak
```

It should report two complete recipes: Jules's *Album Level* at -6000 milli-dB
and Mira's *Chorus Level* at -3000 milli-dB. Sam is the curator. The two aliases
`rhythm` and `heavy` suggest chart matches without storing a chart or cue times.

The [minimal example](../examples/minimal.tonepak/tonepak.json) instead shows
the minimum collaboration case: one outline, unknown authorship, and no tones.
It includes two stage labels for clarity; it is not the smallest byte encoding.
An outline is valid even though it cannot yet be played.

## 2. Choose the right identity change

| Intended change | Identity action |
| --- | --- |
| Rename a tone, update its alias/recommendation, or select another included recipe | Keep pak ID and tone ID; create a new pak revision and fingerprint. |
| Continue a recipe you author | Keep recipe ID; create a new recipe revision and fingerprint; update consuming references explicitly. |
| Author your own tweak of someone else's recipe | New adaptation ID and its first revision; pin the exact original as base and retain it. |
| Start a separately curated collection | New pak ID; copied recipe IDs/revisions/fingerprints stay the same. |
| Reformat JSON or move the directory | No logical identity change. |

These examples act as the fictional authors and curator. When making your own
adaptation, name yourself in `toners` and use your own ID, leaving the included
base's toner credit intact. Copying a file is not permission to redistribute it.

## 3. Publish another chorus revision

Suppose Mira continues her own *Chorus Level* recipe at -4500 milli-dB
(-4.5 dB). Keep its original published revision available, append
`second-edition`, and let Sam's new pak revision prefer it. Jules's exact base
and both original recipe fingerprints remain unchanged.

The following executable walkthrough copies the example into
`my-night-signal.tonepak`, refuses to overwrite an existing directory, makes
those edits, and calculates hashes in dependency order. It uses the reference
fingerprint function so the canonicalization matches the profile.

```sh
python3 - <<'PY'
import copy
import json
import shutil
from pathlib import Path
from tools.validate import fingerprint, validate

destination = Path("my-night-signal.tonepak")
shutil.copytree("examples/night-signal.tonepak", destination)
path = destination / "tonepak.json"
pak = json.loads(path.read_text(encoding="utf-8"))
original = pak["recipes"][1]
revised = copy.deepcopy(original)
revised["revision"] = "second-edition"
revised["edits"][0]["value"] = -4500
revised["fingerprint"] = fingerprint(revised)
pak["recipes"].append(revised)

# Sam changes this tone's recommendation to the new exact recipe edition.
chorus = next(tone for tone in pak["tones"] if tone["id"] == "chorus-lift")
chorus["preferred"] = {
    key: revised[key] for key in ("id", "revision", "fingerprint")
}
pak["revision"] = "second-edition"
pak["fingerprint"] = fingerprint(pak)
validate(pak)
path.write_text(json.dumps(pak, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print("Wrote", path)
PY
python3 tools/validate.py my-night-signal.tonepak
```

Expect three included recipes: Jules's base, Mira's original, and Mira's new
edition at -4500. The two editions share Mira's recipe ID and have different
revision labels and fingerprints. `chorus-lift` retains its package-local tone
ID and now points to `second-edition`. The original edition can still be pinned
by another consumer; it was not rewritten.

## 4. Edit curation only

Continue from the copy above. Change Sam's recommendation and publish another
pak revision. None of the recipe contents or exact recipe references changes:

```sh
python3 - <<'PY'
import json
from pathlib import Path
from tools.validate import fingerprint, validate

path = Path("my-night-signal.tonepak/tonepak.json")
pak = json.loads(path.read_text(encoding="utf-8"))
chorus = next(tone for tone in pak["tones"] if tone["id"] == "chorus-lift")
chorus["recommendation"] = "Use this gentler lift when the full band comes in."
pak["revision"] = "curator-notes-two"
pak["fingerprint"] = fingerprint(pak)
validate(pak)
path.write_text(json.dumps(pak, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print("Wrote", path)
PY
python3 tools/validate.py my-night-signal.tonepak
```

This script edits your local copy in place; retain a copy of any published pak
edition before continuing it. The repository examples remain unchanged.

## 5. Propagate hashes by hand

You can make the same changes in a text editor using the read-only diagnostic:

```sh
python3 tools/validate.py my-night-signal.tonepak --fingerprints
```

It requires structurally valid fields, so leave the previous well-formed
fingerprint strings in place while editing. It reports calculations from the
**currently stored references**, without checking their correctness. Do not
replace all printed values simultaneously after changing a base.

1. Calculate a changed recipe edition's fingerprint and paste it into that
   edition's own `fingerprint` field.
2. For every adaptation intentionally rebased onto that new edition, change its
   `base` revision and fingerprint, give that adaptation a new revision, then
   calculate its fingerprint. Repeat outward through dependent adaptations.
   Adaptations left pinned to an older edition keep that exact included base.
3. Update each affected tone's `preferred` triple. A tone left pinned to an older
   recipe does not move automatically.
4. Give the pak a new revision. Run the diagnostic again and paste the resulting
   pak fingerprint into the top-level field.
5. Run ordinary validation without `--fingerprints`. Only this step verifies
   stored hashes, exact references, and reconstructable chains together.

Use integers for `gainMilliDb`: -4500, not -4.5 or -4500.0. The value is an
authored gain stage, not device trim. JSON key order and indentation are free;
array order, credits, names, settings, and references are fingerprinted content.

## 6. Edit the split layout

The equivalent [split example](../examples/night-signal-split.tonepak/README.md)
puts Sam's curation in `manifest.yaml`, Jules's base in
`recipes/album-level.json`, and Mira's adaptation in
`recipes/chorus-level.json`. To rename a recipe file, move it and update its
path in `manifest.yaml`; leave logical references and hashes unchanged.
Never put both `manifest.yaml` and `tonepak.json` in one pak root.

For the same new chorus edition as section 3, write a new recipe file, append
its path, update the tone reference, and hash the projected logical pak. This
walkthrough refuses to overwrite an existing destination:

```sh
python3 - <<'PY'
import copy
import json
import shutil
from pathlib import Path
import yaml
from tools.validate import fingerprint, load_directory, validate

destination = Path("my-night-signal-split.tonepak")
shutil.copytree("examples/night-signal-split.tonepak", destination)
index = destination / "manifest.yaml"
manifest = yaml.safe_load(index.read_text(encoding="utf-8"))
original = json.loads((destination / manifest["recipes"][1]).read_text(encoding="utf-8"))
revised = copy.deepcopy(original)
revised["revision"] = "second-edition"
revised["edits"][0]["value"] = -4500
revised["fingerprint"] = fingerprint(revised)
new_path = "recipes/chorus-level-second.json"
(destination / new_path).write_text(json.dumps(revised, indent=2) + "\n", encoding="utf-8")
manifest["recipes"].append(new_path)
chorus = next(tone for tone in manifest["tones"] if tone["id"] == "chorus-lift")
chorus["preferred"] = {
    key: revised[key] for key in ("id", "revision", "fingerprint")
}
manifest["revision"] = "second-edition"
index.write_text(yaml.safe_dump(manifest, allow_unicode=True, sort_keys=False), encoding="utf-8")
manifest["fingerprint"] = fingerprint(load_directory(destination))
index.write_text(yaml.safe_dump(manifest, allow_unicode=True, sort_keys=False), encoding="utf-8")
validate(load_directory(destination))
print("Wrote", index)
PY
python3 tools/validate.py my-night-signal-split.tonepak
```

The resulting logical document and hashes equal the result of section 3,
despite the storage differences. The existing recipe files remain unchanged.
Use `--canonical` to emit the fully validated projected logical document for
comparison, or `--fingerprints` for read-only calculations during manual edits.
Work on a stable local copy; portable path checks do not protect against another
process changing the directory during reading.

### Edit an unpacked copy and repack

For a concrete -1.5 dB Chorus Lift, first make an editable first-edition source
with the focused container commands (all output names must be fresh):

```sh
python3 tools/pack.py examples/night-signal-split.tonepak night-signal-split-first.tonepak
python3 tools/unpack.py night-signal-split-first.tonepak original-night-signal-split
```

Run the section 6 editing script above with just two substitutions: copy from
`original-night-signal-split` instead of `examples/night-signal-split.tonepak`,
and set `revised["edits"][0]["value"] = -1500` instead of `-4500`.
The script makes a separate working copy, keeps the original recipe ID, appends
`recipes/chorus-level-second.json` as `second-edition`, updates Chorus Lift's
exact reference, and advances the same pak ID to `second-edition`. Both original
recipe files stay included and byte-for-byte unchanged.

```sh
python3 tools/validate.py my-night-signal-split.tonepak
python3 tools/validate.py my-night-signal-split.tonepak --resolve --tone chorus-lift
python3 tools/validate.py my-night-signal-split.tonepak --resolve --tone verse-rhythm
python3 tools/pack.py my-night-signal-split.tonepak night-signal-second.tonepak
python3 tools/validate.py night-signal-second.tonepak --list-tones
```

Ordinary validation shows Album Level `first-edition` at -6000 milli-dB, the
retained Chorus Level `first-edition` at -3000, and Chorus Level `second-edition`
at -1500. The selected Chorus Lift binds to the new edition; Verse Rhythm still
binds to the original base. Dependency resolution is separately scoped to
external requirements and does not execute gain processing.

For these exact edits, the new Chorus fingerprint is
`sha256:fd5ce428302b30f1af7c2e0dc888a6af940fca84e5cd77f6199b504f723cd210`
and the new pak fingerprint is
`sha256:15fb90e1bec164695d7d8672902981a46643f85d61374625306e7d88ebc29ceb`.
The original first-edition pak and both original recipe identities remain
available unchanged. The folder and repacked archive expose the same editions.

### Authored preset files

For a concrete preset-backed sound, start with
[the original authored-preset example](../examples/preset-gain.tonepak/README.md)
and its [re-curated split copy](../examples/preset-gain-recurated.tonepak/README.md).
A recipe's `files` binds a local key to exact bytes. The collection's `resources`
binds that exact recipe and key to a path. To relocate the preset, move the file
and update only the mapping path; no logical revision or fingerprint changes.
To change preset bytes, publish a new recipe revision with the new byte digest,
update its recipe fingerprint and exact consuming references, then publish a
new pak revision. Whitespace inside a preset file counts as authored bytes.
The [focused authored-file check](https://github.com/4zeban/tonepak-spec/blob/main/spec/authored-files.md#5-copying-and-relocation)
exercises copy, relocation, restoration, and rejection of stale or missing data.

## 7. Common mistakes

| Symptom | Likely cause and correction |
| --- | --- |
| `recipe fingerprint mismatch` | Changed recipe content without recalculating its hash. Check the revision too. |
| `pak fingerprint mismatch` | Recalculate after the final recipe, reference, or curation change. |
| `conflicting recipe fingerprint` | A tone/base still names the old hash for that ID/revision. Preserve an old edition or select the intended new one explicitly. |
| `missing exact recipe` | A referenced recipe or transitive base was removed. Include it; a source link cannot replace it. |
| `edit target missing` | The `stageId` no longer identifies the inherited stage. Preserve IDs for continuing stages. |
| `schema at ...` | Missing/extra fields, a decimal, unsupported operation, or incomplete complete stage. Consult the wire tables. |
| Diagnostic succeeds but validation fails | `--fingerprints` is a calculation aid, not semantic validation. |

The validator does not remember earlier publications, choose new revisions,
rewrite fingerprints, or play sound. Confirm immutable publication history in
your authoring workflow and check playback separately in a compatible player.
