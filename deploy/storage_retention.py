"""Run by the external storage owner only; upload credentials cannot invoke it."""

import argparse
import json
import os
import re
import time
from pathlib import Path


def prune(root, *, at=None):
    root = Path(root)
    if not root.is_absolute() or root.resolve() != root or not root.is_dir():
        raise ValueError("Explicit private daily-backup directory required")
    cutoff = (time.time() if at is None else at) - 14 * 86400
    removed = 0
    for item in root.iterdir():
        if (
            not re.fullmatch(r"poidem-[0-9TZ]+-[a-f0-9]{32}\.tar\.age", item.name)
            or item.is_symlink()
            or not item.is_file()
        ):
            continue
        receipt = item.with_name(item.name + ".receipt.json")
        if receipt.is_symlink() or not receipt.is_file():
            continue
        saved = json.loads(receipt.read_text())
        if (
            not isinstance(saved.get("received_at"), (int, float))
            or saved["received_at"] >= cutoff
        ):
            continue
        item.unlink()
        receipt.unlink()
        removed += 1
    return removed


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--execute", action="store_true", required=True)
    args = parser.parse_args()
    if os.name != "posix" or os.geteuid() != 0:
        raise SystemExit("Only the storage administrator may run retention")
    print(json.dumps({"expired_daily_archives_removed": prune(args.root)}))
