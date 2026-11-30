"""Container-only D73 drill. Synthetic accounts, isolated *_test DB, no Telegram IO."""

import argparse
import asyncio
import json
import sys
import uuid
from contextlib import ExitStack
from datetime import UTC, datetime, timedelta
from pathlib import Path

from poidem.db.models import AuthSession, Photo, Profile, User
from poidem.db.session import Database
from poidem.main import create_app
from poidem.services import erasure_journal, erasure_recovery
from poidem.settings import load_settings
from sqlalchemy import create_engine, select, update
from sqlalchemy.engine import make_url

PROOF = Path("/proof")


def settings():
    value = load_settings()
    address = make_url(value.database_url.get_secret_value())
    if (
        value.app_env != "testing"
        or address.host != "db"
        or address.database not in ("poidem_source_test", "poidem_restored_test")
        or value.telegram_bot_token.get_secret_value()
        != "42:unit-test-only-not-a-real-bot"
    ):
        raise ValueError("Only isolated synthetic test databases are allowed")
    return value.model_copy(
        update={"trusted_hosts": ["testserver", "localhost", "api"]}
    )


def write(name, value):
    (PROOF / name).write_text(json.dumps(value, ensure_ascii=True), encoding="utf-8")


def clients(value, stack):
    sys.path.insert(0, "/app/backend/tests")
    from conftest import make_test_client

    return [stack.enter_context(make_test_client(create_app(value))) for _ in range(3)]


def seed(value):
    from test_accounts import headers, login, profile, upload
    from test_chat_archive import send
    from test_connections import decide, respond

    erasure_journal.initialize(value)
    with ExitStack() as stack:
        a, b, staff = clients(value, stack)
        accounts = [
            login(c, n) for c, n in zip((a, b, staff), (101, 202, 303), strict=True)
        ]
        for c, account in zip((a, b), accounts[:2], strict=True):
            photo = upload(c, account).json()
            assert (
                c.put(
                    "/api/v1/me/profile", json=profile(photo), headers=headers(account)
                ).status_code
                == 200
            )
        engine = create_engine(
            value.migration_database_url.get_secret_value(), hide_parameters=True
        )
        with engine.begin() as conn:
            conn.execute(
                update(User)
                .where(User.id == uuid.UUID(accounts[2]["user"]["id"]))
                .values(role_code="moderator")
            )
        engine.dispose()
        response = a.post(
            "/api/v1/plans",
            json={
                "title": "Synthetic restore meeting",
                "category_code": "art",
                "description": "Synthetic standalone drill",
                "starts_at": (datetime.now(UTC) + timedelta(days=10)).isoformat(),
                "time_zone": "Europe/Moscow",
                "place_name": "Synthetic gallery",
                "place_address": "Example street, 1",
            },
            headers={**headers(accounts[0]), "Idempotency-Key": str(uuid.uuid4())},
        )
        assert response.status_code == 201
        plan = response.json()["plan"]
        response = a.post(
            f"/api/v1/plans/{plan['id']}/publish",
            json={"expected_version": plan["version"]},
            headers=headers(accounts[0]),
        )
        assert response.status_code == 200
        plan = response.json()["plan"]
        response = respond(b, accounts[1], plan)
        assert response.status_code == 201
        response = decide(a, accounts[0], response.json()["response"])
        assert response.status_code == 200
        match = response.json()["response"]["match"]
        assert (
            send(a, accounts[0], match["id"], "synthetic-erased-side").status_code
            == 201
        )
        assert (
            send(b, accounts[1], match["id"], "synthetic-preserved-peer").status_code
            == 201
        )
        write(
            "identities.json",
            {
                "erased": accounts[0]["user"]["id"],
                "peer": accounts[1]["user"]["id"],
                "match": match["id"],
            },
        )
    write("erasure-reference.json", erasure_recovery.reference(value))


def erase(value):
    from test_accounts import headers, login

    with ExitStack() as stack:
        a, _, staff = clients(value, stack)
        aa, sa = login(a, 101), login(staff, 303)
        request = a.post(
            "/api/v1/me/deletion-request", json={"confirmed": True}, headers=headers(aa)
        ).json()["request"]
        result = staff.post(
            f"/api/v1/admin/erasure-requests/{request['id']}/action",
            json={
                "action": "execute",
                "expected_version": request["version"],
                "confirm_user_id": aa["user"]["id"],
            },
            headers=headers(sa),
        )
        assert result.status_code == 200 and result.json()["state"] == "completed"
    write(
        "erasure-source.json",
        {"completed": True, "receipts": len(erasure_journal.read(value)[1])},
    )


async def restored(value):
    database = Database(value)
    try:
        for bot in (False, True):
            try:
                await erasure_recovery.runtime_guard(database, value, bot=bot)
            except RuntimeError:
                pass
            else:
                raise AssertionError("Restored startup must remain blocked")
        reference = json.loads((PROOF / "erasure-reference.json").read_text())
        result = await erasure_recovery.reconcile(
            database, value, reference, confirmed_current=True
        )
        await erasure_recovery.runtime_guard(database, value)
        await erasure_recovery.runtime_guard(database, value, bot=True)
        identities = json.loads((PROOF / "identities.json").read_text())
        async with database.sessions() as session:
            target = await session.get(User, uuid.UUID(identities["erased"]))
            assert target.erased_at and target.telegram_user_id is None
            for model, field in (
                (Photo, Photo.owner_id),
                (Profile, Profile.user_id),
                (AuthSession, AuthSession.user_id),
            ):
                assert (
                    await session.scalar(
                        select(field).where(field == target.id).limit(1)
                    )
                    is None
                )
            assert await session.get(Profile, uuid.UUID(identities["peer"])) is not None
        write(
            "erasure-restored.json",
            {
                **result,
                "startup_gate_tested": True,
                "erased_identity_absent": True,
                "peer_profile_preserved": True,
                "actual_pg_dump_restore": True,
            },
        )
    finally:
        await database.close()


def verify_peer(value):
    from test_accounts import login

    identities = json.loads((PROOF / "identities.json").read_text())
    with ExitStack() as stack:
        a, b, _ = clients(value, stack)
        fresh, peer = login(a, 101), login(b, 202)
        assert fresh["profile"] is None and fresh["user"]["id"] != identities["erased"]
        assert peer["profile"] is not None
        history = b.get(f"/api/v1/matches/{identities['match']}/messages")
        assert history.status_code == 200
        assert "synthetic-erased-side" not in history.text
        assert "synthetic-preserved-peer" in history.text
    write(
        "erasure-peer.json",
        {"fresh_registration": True, "peer_history_preserved": True},
    )


if __name__ == "__main__":
    sys.path.insert(0, "/app/backend/tests")
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["seed", "erase", "restored", "peer"])
    args = parser.parse_args()
    try:
        value = settings()
        if args.action == "restored":
            asyncio.run(restored(value))
        else:
            {"seed": seed, "erase": erase, "peer": verify_peer}[args.action](value)
        print(json.dumps({"step": args.action, "passed": True}))
    except Exception as error:  # noqa: BLE001 -- print only frame locations, never values
        import traceback

        for frame in traceback.extract_tb(error.__traceback__):
            print(
                f"{Path(frame.filename).name}:{frame.lineno}:{frame.name}",
                file=sys.stderr,
            )
        print(type(error).__name__, file=sys.stderr)
        raise SystemExit(
            "Synthetic erasure drill failed; details not printed"
        ) from None
