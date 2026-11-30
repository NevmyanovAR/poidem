"""Best-effort existing owner outbox, never direct Bot API or raw error details."""

import json
import subprocess
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def record(operation=None):
    path = ROOT / "deploy/releases/backup-failure.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    if operation:
        operation = str(uuid.UUID(str(operation)))
        path.write_text(json.dumps({"operation": operation}))
    else:
        operation = str(uuid.UUID(json.loads(path.read_text())["operation"]))
    result = subprocess.run(
        [
            "docker",
            "compose",
            "--env-file",
            "deploy/production.env",
            "-f",
            "compose.production.yaml",
            "run",
            "--rm",
            "--no-deps",
            "-T",
            "ops",
            "backup-failure",
            "--operation",
            operation,
        ],
        cwd=ROOT,
        capture_output=True,
        timeout=90,
        check=False,
    )
    if result.returncode:
        raise RuntimeError(
            "Owner alert could not be queued; independent monitoring is required"
        )


if __name__ == "__main__":
    try:
        record()
        print("Owner alert recorded in the existing outbox")
    except Exception:  # noqa: BLE001 -- never echo production configuration
        raise SystemExit(
            "Backup failure requires operator attention; no secret details logged"
        ) from None
