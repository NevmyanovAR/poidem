"""Append-only SSH transfer shared by backup tooling and the erasure journal."""

import hashlib
import json
import re
import subprocess
from pathlib import Path


def upload(path, config, host, *, timeout=1800):
    path, config = Path(path), Path(config)
    if not config.is_absolute() or not config.is_file() or config.is_symlink():
        raise ValueError("Dedicated SSH config is unavailable")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}", host):
        raise ValueError("Invalid dedicated SSH alias")
    if not re.fullmatch(
        r"(?:poidem-[0-9TZ]+-[a-f0-9]{32}\.tar\.age|journal-[a-f0-9-]{36}-[a-f0-9]{64}\.tar)",
        path.name,
    ):
        raise ValueError("Invalid immutable archive name")
    if path.is_symlink() or not path.is_file():
        raise ValueError("Archive is unavailable")
    with path.open("rb") as source:
        digest = hashlib.file_digest(source, "sha256").hexdigest()
        source.seek(0)
        result = subprocess.run(
            [
                "ssh",
                "-T",
                "-F",
                str(config),
                "-o",
                "BatchMode=yes",
                "-o",
                "StrictHostKeyChecking=yes",
                "-o",
                "IdentitiesOnly=yes",
                "-o",
                "ClearAllForwardings=yes",
                "-o",
                "ConnectTimeout=15",
                host,
                f"put {path.name} {path.stat().st_size} {digest}",
            ],
            stdin=source,
            capture_output=True,
            timeout=timeout,
            check=False,
        )
    if result.returncode or len(result.stdout) > 4096:
        raise RuntimeError("Append-only transfer failed; archive kept for retry")
    try:
        receipt = json.loads(result.stdout)
    except ValueError:
        raise RuntimeError("Storage acknowledgement is invalid") from None
    if (
        not isinstance(receipt, dict)
        or receipt.get("verified") is not True
        or receipt.get("sha256") != digest
    ):
        raise RuntimeError("Storage did not confirm archive integrity")
    return receipt
