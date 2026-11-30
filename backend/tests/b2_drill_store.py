"""Synthetic disk-backed test adapter ONLY. Never a production journal backend."""

import base64
import json
import os
import uuid
from datetime import datetime
from pathlib import Path

from poidem.services import erasure_journal as journal
from poidem.services.b2_store import prefix, validate_config

ROOT = Path("/test-b2-store")


class DirectoryStore:
    def __init__(self, settings):
        if settings.app_env != "testing" or os.environ.get("POIDEM_ISOLATED_B2_DRILL") != "1":
            raise ValueError("Only explicitly isolated synthetic Docker tests are allowed")
        validate_config(settings)
        self.settings = settings

    def preflight(self):
        assert ROOT.is_dir()

    def versions(self):
        return sorted((json.loads(p.read_text())["key"], p.stem) for p in ROOT.glob("*.version"))

    def get(self, name, version):
        row = json.loads((ROOT / (version + ".version")).read_text())
        assert row["key"] == name and name.startswith(prefix(self.settings))
        return base64.b64decode(row["raw"]), {
            "Mode": "COMPLIANCE",
            "RetainUntilDate": datetime.fromisoformat(row["until"]),
        }

    def put(self, name, raw, until):
        row = {"key": name, "raw": base64.b64encode(raw).decode(), "until": until.isoformat()}
        journal.atomic(ROOT / (uuid.uuid4().hex + ".version"), json.dumps(row).encode())

    def extend(self, name, version, until):
        target = ROOT / (version + ".version")
        row = json.loads(target.read_text())
        assert row["key"] == name
        row["until"] = until.isoformat()
        journal.atomic(target, json.dumps(row).encode())
