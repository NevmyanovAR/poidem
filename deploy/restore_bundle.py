"""Validate/extract a decrypted full kit in an isolated private directory only."""

import argparse
import os
from pathlib import Path

from backup_bundle import unpack

if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--destination", type=Path, required=True)
    args = parser.parse_args()
    try:
        result = unpack(args.archive, args.destination)
        print("Recovery bundle verified; snapshot: " + str(result))
        print(
            "API/bot remain stopped; fresh independent journal reconciliation is mandatory"
        )
    except Exception:  # noqa: BLE001 -- decrypted configuration must not enter logs
        raise SystemExit(
            "Recovery refused; incomplete/modified archive or nonempty destination; no secrets printed"
        ) from None
