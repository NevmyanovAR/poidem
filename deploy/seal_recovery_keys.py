"""Seal only erasure recovery keys with the existing age tool; never stdout."""

import argparse
import base64
import json
import os
import subprocess
import uuid
from pathlib import Path

from configure import read_env


def seal(envfile, recipients, output, journal_id):
    values = read_env(envfile)
    identity = str(uuid.UUID(journal_id))
    keys = {
        name: values.get(name, "")
        for name in ("ERASURE_JOURNAL_KEY", "ERASURE_HOLD_KEY")
    }
    if (
        any(len(base64.urlsafe_b64decode(value)) != 32 for value in keys.values())
        or len(set(keys.values())) != 2
    ):
        raise ValueError("Two distinct valid stable recovery keys required")
    output = Path(output)
    if output.exists() or output.is_symlink() or output.suffix != ".age":
        raise ValueError("New encrypted age destination required")
    recovery = {"journal_id": identity, **keys}
    if values.get("ERASURE_JOURNAL_BACKEND") == "b2_s3":
        import re

        pin = values.get("ERASURE_B2_GENESIS_SHA256", "")
        if values.get("ERASURE_B2_JOURNAL_ID") != identity or not re.fullmatch(
            r"[a-f0-9]{64}", pin
        ):
            raise ValueError("Verified B2 journal identity and genesis pin required")
        recovery.update(
            {
                name: values[name]
                for name in (
                    "ERASURE_B2_GENESIS_SHA256",
                    "ERASURE_B2_JOURNAL_ID",
                    "ERASURE_B2_ENDPOINT",
                    "ERASURE_B2_BUCKET",
                    "ERASURE_B2_REGION",
                )
            }
        )
    result = subprocess.run(
        ["age", "-R", str(recipients), "-o", str(output)],
        input=json.dumps(recovery).encode(),
        capture_output=True,
        check=False,
    )
    if result.returncode:
        raise RuntimeError("Recovery key encryption failed; details not logged")
    print(
        "Recovery keys sealed; move the encrypted file to independent protected storage"
    )


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("--env-file", type=Path, required=True)
    parser.add_argument("--recipients", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--journal-id", required=True)
    args = parser.parse_args()
    try:
        seal(args.env_file, args.recipients, args.output, args.journal_id)
    except Exception:  # noqa: BLE001 -- secrets must not appear in error values
        raise SystemExit(
            "Recovery key sealing failed; no secret values printed"
        ) from None
