"""Load schemas from the version of the format this reference tests."""

import hashlib
import json
import os
from pathlib import Path

REFERENCE_ROOT = Path(__file__).resolve().parents[1]
LOCK = json.loads((REFERENCE_ROOT / "spec.lock.json").read_text(encoding="utf-8"))
configured = os.environ.get("TONEPAK_SPECIFICATION_ROOT")
if configured and not Path(configured).is_absolute():
    raise ValueError("TONEPAK_SPECIFICATION_ROOT must be an absolute path")
SCHEMA_DIRECTORY = (Path(configured) if configured else REFERENCE_ROOT.with_name("tonepak-spec")) / "schemas"


def load_schema(name):
    expected = LOCK["schemas"][name]
    try:
        # Git checkouts on Windows may convert LF to CRLF.
        data = (SCHEMA_DIRECTORY / name).read_bytes().replace(b"\r\n", b"\n")
    except OSError as error:
        raise ValueError(f"Cannot read Tonepak schema {name}; use a sibling tonepak-spec checkout "
                         "or set TONEPAK_SPECIFICATION_ROOT") from error
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError(f"Tonepak schema {name} differs from the reference pin "
                         f"{LOCK['specRevision']}; use matching specification schemas")
    return json.loads(data)
