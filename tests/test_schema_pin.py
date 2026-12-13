"""The non-executing validator consumes matching external schemas only."""

from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from tools import schema_source, validate

ROOT = Path(__file__).resolve().parents[1]


class SchemaPinTests(unittest.TestCase):
    def test_reads_pinned_external_schemas(self):
        self.assertFalse((ROOT / "schemas").exists())
        for name in schema_source.LOCK["schemas"]:
            self.assertEqual(schema_source.load_schema(name)["$schema"], "https://json-schema.org/draft/2020-12/schema")

    def test_rejects_modified_schema_but_accepts_checkout_line_endings(self):
        name = "tonepak-directory-draft-1.schema.json"
        original = (schema_source.SCHEMA_DIRECTORY / name).read_bytes()
        with tempfile.TemporaryDirectory() as work, patch.object(schema_source, "SCHEMA_DIRECTORY", Path(work)):
            file = Path(work) / name
            file.write_bytes(original.replace(b"\n", b"\r\n"))
            self.assertEqual(schema_source.load_schema(name), validate.SCHEMA)
            file.write_bytes(b"{}")
            with self.assertRaisesRegex(ValueError, "differs from the reference pin"):
                schema_source.load_schema(name)

    def test_native_execution_is_not_a_validation_mode(self):
        self.assertFalse(hasattr(validate, "render_offline"))
        result = subprocess.run(
            [sys.executable, str(ROOT / "tools/validate.py"), str(ROOT / "examples/minimal.tonepak"),
             "--render-offline"],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("unrecognized arguments: --render-offline", result.stderr)


if __name__ == "__main__":
    unittest.main()
