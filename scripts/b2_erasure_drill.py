"""Existing real PostgreSQL restore drill with an isolated versioned test store."""

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

import erasure_restore_drill as prior
from poidem.services import b2_journal, erasure_journal
from pydantic import SecretStr

sys.path.insert(0, "/opt")
sys.path.insert(0, "/app/backend/tests")
from b2_drill_store import ROOT, DirectoryStore


def configured(value):
    meta = json.loads((ROOT / "identity.json").read_text())
    return value.model_copy(
        update={
            "erasure_journal_backend": "b2_s3",
            "erasure_b2_endpoint": "https://s3.eu-central-003.backblazeb2.com",
            "erasure_b2_region": "eu-central-003",
            "erasure_b2_bucket": "isolated-poidem-journal-test",
            "erasure_b2_journal_id": meta["journal_id"],
            "erasure_b2_genesis_sha256": meta.get("genesis_sha256", ""),
            "erasure_b2_key_id": SecretStr("synthetic-only"),
            "erasure_b2_application_key": SecretStr("synthetic-only"),
            "erasure_b2_policy_approved": True,
        }
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["seed", "erase", "restored", "peer"])
    args = parser.parse_args()
    value = prior.settings()  # Strict testing token + isolated *_test DB checks.
    if os.environ.get("POIDEM_ISOLATED_B2_DRILL") != "1":
        raise ValueError("Explicit standalone test mode required")
    b2_journal.Store = DirectoryStore
    if args.action == "seed":
        prior.seed(value)
        (ROOT / "identity.json").write_text(
            json.dumps({"journal_id": erasure_journal.read(value)[0]["journal_id"]})
        )
        result = b2_journal.bootstrap(configured(value))
        (ROOT / "identity.json").write_text(json.dumps(result))
    elif args.action == "restored":
        value = configured(value)
        # Simulate loss of the local journal on the restored machine, preserve evidence.
        root = value.erasure_journal_root
        lost = root / ".synthetic-original"
        lost.mkdir(mode=0o700)
        for path in root.iterdir():
            if path.is_file():
                path.rename(lost / path.name)
        result = b2_journal.restore(value)
        assert result["reconciliation_required"]
        asyncio.run(prior.restored(value))
        prior.write(
            "b2-drill.json",
            {
                "b2_protocol_used": True,
                "lost_local_journal_recovered": True,
                "real_b2_object_lock_tested": False,
            },
        )
    else:
        {"erase": prior.erase, "peer": prior.verify_peer}[args.action](
            configured(value)
        )
    print(json.dumps({"step": args.action, "passed": True}))


if __name__ == "__main__":
    try:
        main()
    except Exception as error:  # noqa: BLE001 -- no secret or receipt values
        import traceback

        for frame in traceback.extract_tb(error.__traceback__):
            print(
                f"{Path(frame.filename).name}:{frame.lineno}:{frame.name}",
                file=sys.stderr,
            )
        raise SystemExit(
            "Isolated B2 protocol drill failed; private values omitted"
        ) from None
