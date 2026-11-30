"""Operator-only Native key creation. Never run automatically or on app startup."""

import argparse
import getpass
import json
import os
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend/src"))
from poidem.services.b2_store import CAPABILITIES, native_account, native_json


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--bucket-id", required=True)
    parser.add_argument("--bucket-name", required=True)
    parser.add_argument("--journal-id", type=uuid.UUID, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--test-delete-key", action="store_true")
    args = parser.parse_args()
    target = args.output.resolve()
    if (
        not sys.stdin.isatty()
        or target.exists()
        or not target.is_relative_to(ROOT / ".local")
    ):
        raise ValueError(
            "Interactive operator terminal and NEW ignored .local destination required"
        )
    creator_id = getpass.getpass(
        "Creator/master key ID (hidden, never saved): "
    ).strip()
    creator_key = getpass.getpass(
        "Creator/master application key (hidden, never saved): "
    ).strip()
    auth = native_json(
        "https://api.backblazeb2.com/b2api/v4/b2_authorize_account",
        key=f"{creator_id}:{creator_key}".encode(),
    )
    api, account, token, _ = native_account(auth)
    rows = native_json(
        api + "/b2api/v4/b2_list_buckets",
        token=token,
        body={"accountId": account, "bucketId": args.bucket_id},
    )["buckets"]
    if (
        len(rows) != 1
        or rows[0]["bucketName"] != args.bucket_name
        or rows[0]["bucketType"] != "allPrivate"
    ):
        raise ValueError("Private bucket identity mismatch")
    caps = CAPABILITIES | ({"deleteFiles"} if args.test_delete_key else set())
    if args.test_delete_key and (
        not args.bucket_name.endswith("-poidem-journal-test")
        or str(args.journal_id) == "37eeb5f9-df06-4d2d-81c1-496acc8099eb"
    ):
        raise ValueError(
            "Delete-test key is restricted to a dedicated non-production bucket/identity"
        )
    result = native_json(
        api + "/b2api/v4/b2_create_key",
        token=token,
        body={
            "accountId": account,
            "keyName": "poidem-journal-delete-test"
            if args.test_delete_key
            else "poidem-journal-runtime",
            "bucketIds": [args.bucket_id],
            "namePrefix": f"poidem-journal/{args.journal_id}/",
            "capabilities": sorted(caps),
        },
    )
    os.umask(0o077)
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with target.open("x", encoding="utf-8") as output:
        os.chmod(target, 0o600)
        json.dump(
            {
                "key_id": result["applicationKeyId"],
                "application_key": result["applicationKey"],
            },
            output,
        )
    print(
        "Restricted key saved to the requested ignored file; values and creator credentials not printed"
    )


if __name__ == "__main__":
    try:
        main()
    except Exception:  # noqa: BLE001 -- no credential/provider error values
        raise SystemExit(
            "B2 key creation failed; inspect account permissions privately; no secrets printed"
        ) from None
