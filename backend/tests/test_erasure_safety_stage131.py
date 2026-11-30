import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from sqlalchemy import func, select
from test_accounts import headers, login
from test_erasure_stage131 import clients as clients
from test_erasure_stage131 import execute, request_removal
from test_erasure_stage131 import members as members
from test_places import grant

from poidem.db.models import ErasureEvent

pytestmark = pytest.mark.database


def staff_member(clients, engine, role="moderator", identity=303):
    client = clients()
    account = login(client, identity)
    grant(engine, account, role)
    return client, account


@pytest.mark.parametrize(
    "role,expected",
    [("user", 403), ("analyst", 403), ("moderator", 200), ("admin", 200), ("owner", 200)],
)
def test_queue_permissions_are_checked_again(members, clients, migration_engine, role, expected):
    request_removal(members[0])
    client, account = staff_member(clients, migration_engine, role)
    assert client.get("/api/v1/admin/erasure-requests").status_code == expected
    if expected == 200:
        grant(migration_engine, account, "user")
        assert client.get("/api/v1/admin/erasure-requests").status_code == 403


def test_clarification_reply_and_no_arbitrary_rejection(members, clients, migration_engine):
    staff, account = staff_member(clients, migration_engine)
    request = request_removal(members[0])
    path = f"/api/v1/admin/erasure-requests/{request['id']}/action"
    base = {
        "expected_version": request["version"],
        "action": "clarify",
        "reason": "Уточни, что заявка подтверждена владельцем",
    }
    result = staff.post(path, json=base, headers=headers(account))
    assert result.status_code == 200, result.text
    value = result.json()
    assert value["state"] == "clarification"
    assert execute((staff, account), value).status_code == 409
    own, owner = members[0]
    replied = own.post(
        f"/api/v1/me/deletion-request/{request['id']}/action",
        json={
            "action": "reply",
            "expected_version": value["version"],
            "reason": "Подтверждаю удаление",
        },
        headers=headers(owner),
    )
    assert replied.status_code == 200, replied.text
    assert replied.json()["request"]["state"] == "requested"
    assert (
        staff.post(path, json={**base, "action": "reject"}, headers=headers(account)).status_code
        == 422
    )
    assert (
        members[1][0]
        .post(
            f"/api/v1/me/deletion-request/{request['id']}/action",
            json={"action": "withdraw", "expected_version": replied.json()["request"]["version"]},
            headers=headers(members[1][1]),
        )
        .status_code
        == 404
    )


def test_confirmation_csrf_and_owner_protection(members, clients, migration_engine):
    staff, account = staff_member(clients, migration_engine)
    request = request_removal(members[0])
    request["user_id"] = members[0][1]["user"]["id"]
    wrong = {**request, "user_id": members[1][1]["user"]["id"]}
    assert execute((staff, account), wrong).status_code == 422
    assert (
        staff.post(
            f"/api/v1/admin/erasure-requests/{request['id']}/action",
            json={
                "action": "execute",
                "expected_version": request["version"],
                "confirm_user_id": request["user_id"],
            },
        ).status_code
        == 403
    )
    grant(migration_engine, members[0][1], "owner")
    assert execute((staff, account), request).json()["error"]["code"] == "OWNER_ACCOUNT"
    assert members[0][0].get("/api/v1/me").status_code == 200


def test_repeated_and_parallel_execute_have_one_completed_event(members, clients, migration_engine):
    first = staff_member(clients, migration_engine)
    second = staff_member(clients, migration_engine, identity=304)
    request = request_removal(members[0])
    request["user_id"] = members[0][1]["user"]["id"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda staff: execute(staff, request), [first, second]))
    assert any(r.status_code == 200 for r in results), [r.text for r in results]
    assert all(r.status_code in (200, 409) for r in results), [r.text for r in results]
    assert execute(first, request).status_code == 200
    with migration_engine.connect() as conn:
        assert (
            conn.scalar(
                select(func.count())
                .select_from(ErasureEvent)
                .where(
                    ErasureEvent.request_id == uuid.UUID(request["id"]),
                    ErasureEvent.state == "completed",
                )
            )
            == 1
        )


def test_retained_card_expires_and_is_physically_purged(
    members, clients, migration_engine, api_settings, monkeypatch
):
    from bot_helpers import run

    from poidem.services import erasure_journal, erasure_maintenance, plans

    staff = staff_member(clients, migration_engine)
    request = request_removal(members[0])
    request["user_id"] = members[0][1]["user"]["id"]
    result = execute(staff, request)
    assert result.status_code == 200, result.text
    file = erasure_journal.hold_path(api_settings, request["id"])
    assert file.exists() and b"profile" not in file.read_bytes()
    at = plans.now() + timedelta(days=15)
    monkeypatch.setattr(plans, "now", lambda: at)
    assert (
        staff[0].get(f"/api/v1/admin/erasure-requests/{request['id']}/retained-profile").status_code
        == 404
    )

    async def cleanup(db, *_):
        await erasure_maintenance.cleanup(db, api_settings)

    run(api_settings, cleanup)
    assert not file.exists()


def test_journal_error_is_not_completed_and_index_repair_allows_retry(
    members, clients, migration_engine, api_settings, monkeypatch
):
    from poidem.services import erasure_journal

    staff = staff_member(clients, migration_engine)
    request = request_removal(members[0])
    request["user_id"] = members[0][1]["user"]["id"]
    original = erasure_journal.atomic

    def fail_anchor(path, content):
        if path.name == ".anchor":
            raise OSError("Synthetic disk failure")
        return original(path, content)

    monkeypatch.setattr(erasure_journal, "atomic", fail_anchor)
    assert execute(staff, request).status_code == 500
    assert members[0][0].get("/api/v1/me").status_code == 200
    current = staff[0].get(f"/api/v1/admin/erasure-requests/{request['id']}").json()
    assert current["state"] == "processing"
    monkeypatch.setattr(erasure_journal, "atomic", original)
    erasure_journal.repair_index(api_settings, confirmed=True)
    retry = execute(staff, current)
    assert retry.status_code == 200, retry.text
    assert retry.json()["state"] == "completed"


def test_missing_journal_cannot_be_replaced_by_bootstrap_after_an_erasure(
    members, clients, migration_engine, api_settings
):
    from poidem.services import erasure_journal

    erasure_journal.assert_bootstrap_database(api_settings)
    staff = staff_member(clients, migration_engine)
    request = request_removal(members[0]) | {"user_id": members[0][1]["user"]["id"]}
    assert execute(staff, request).json()["state"] == "completed"
    missing = api_settings.model_copy(
        update={
            "erasure_journal_root": api_settings.erasure_journal_root.parent
            / "lost-journal-replacement"
        }
    )
    with pytest.raises(ValueError):
        erasure_journal.assert_bootstrap_database(missing)
    assert not missing.erasure_journal_root.exists()
