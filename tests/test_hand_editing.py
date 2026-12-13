"""Run the actual executable hand-editing walkthrough against temporary copies."""

import contextlib
import io
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tools import validate as profile

ROOT = Path(__file__).resolve().parent.parent


class HandEditingTests(unittest.TestCase):
    def test_documented_revision_and_curation_workflow(self):
        guide = (ROOT / "docs/hand-editing.md").read_text(encoding="utf-8")
        scripts = re.findall(r"python3 - <<'PY'\n(.*?)\nPY", guide, flags=re.DOTALL)
        self.assertEqual(len(scripts), 3)
        original = profile.load_directory(ROOT / "examples/night-signal.tonepak")
        with tempfile.TemporaryDirectory() as temporary:
            example = Path(temporary) / "examples/night-signal.tonepak"
            shutil.copytree(ROOT / "examples/night-signal.tonepak", example)
            shutil.copytree(ROOT / "examples/night-signal-split.tonepak", Path(temporary) / "examples/night-signal-split.tonepak")
            previous_cwd = Path.cwd()
            try:
                os.chdir(temporary)
                with contextlib.redirect_stdout(io.StringIO()):
                    exec(compile(scripts[0], "hand-editing.md:revision", "exec"), {})
                revised = profile.load_directory("my-night-signal.tonepak")
                result = profile.validate(revised)
                self.assertEqual(revised["recipes"][:2], original["recipes"])
                self.assertEqual(revised["revision"], "second-edition")
                self.assertEqual(len(revised["recipes"]), 3)
                child = revised["recipes"][2]
                self.assertEqual(child["id"], original["recipes"][1]["id"])
                self.assertEqual(child["base"], original["recipes"][1]["base"])
                self.assertEqual(result[profile.recipe_key(child)]["stages"][0]["implementation"]["settings"]["gainMilliDb"], -4500)
                self.assertEqual(revised["tones"][1]["preferred"]["revision"], "second-edition")
                with contextlib.redirect_stdout(io.StringIO()):
                    exec(compile(scripts[1], "hand-editing.md:curation", "exec"), {})
                curated = profile.load_directory("my-night-signal.tonepak")
                profile.validate(curated)
                self.assertEqual(curated["recipes"], revised["recipes"])
                self.assertEqual(curated["revision"], "curator-notes-two")
                self.assertNotEqual(curated["fingerprint"], revised["fingerprint"])
                self.assertEqual(profile.load_directory(example), original)
                with contextlib.redirect_stdout(io.StringIO()):
                    exec(compile(scripts[2], "hand-editing.md:split-revision", "exec"), {})
                split_revised = profile.load_directory("my-night-signal-split.tonepak")
                profile.validate(split_revised)
                self.assertEqual(split_revised, revised)
            finally:
                os.chdir(previous_cwd)


if __name__ == "__main__":
    unittest.main()
