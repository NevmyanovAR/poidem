"""Заявка, права, настоящее удаление, временная карточка и независимая регистрация."""

import uuid

import pytest
from sqlalchemy import select
from test_accounts import clients as clients
from test_accounts import headers, login
from test_meeting_management import matched
from test_places import grant
from test_plans import members as members

from poidem.db.models import Profile, User

pytestmark = pytest.mark.database


def request_removal(member):
    c, a = member
    r = c.post("/api/v1/me/deletion-request", headers=headers(a), json={"confirmed": True})
    assert r.status_code == 200, r.text
    return r.json()["request"]


def execute(staff, request):
    c, a = staff
    return c.post(
        f"/api/v1/admin/erasure-requests/{request['id']}/action",
        headers=headers(a),
        json={
            "action": "execute",
            "expected_version": request["version"],
            "confirm_user_id": request["user_id"],
        },
    )


def test_own_request_is_idempotent_and_can_be_withdrawn(members):
    c, a = members[0]
    first = request_removal(members[0])
    second = request_removal(members[0])
    assert first["id"] == second["id"]
    assert c.get("/api/v1/me").status_code == 200
    assert (
        c.delete("/api/v1/me", headers=headers(a)).json()["error"]["code"]
        == "ERASURE_REQUEST_REQUIRED"
    )
    assert (
        c.post(
            "/api/v1/me/deletion-request",
            headers=headers(a),
            json={"confirmed": True, "user_id": members[1][1]["user"]["id"]},
        ).status_code
        == 422
    )
    withdrawn = c.post(
        f"/api/v1/me/deletion-request/{first['id']}/action",
        headers=headers(a),
        json={"action": "withdraw", "expected_version": first["version"]},
    )
    assert withdrawn.status_code == 200, withdrawn.text
    assert withdrawn.json()["request"]["state"] == "withdrawn"


def test_moderator_own_execution_returns_minimal_status_after_role_revocation(
    members, migration_engine
):
    c, account = members[0]
    grant(migration_engine, account)
    request = request_removal(members[0]) | {"user_id": account["user"]["id"]}
    result = execute(members[0], request)
    assert result.status_code == 200, result.text
    assert result.json()["state"] == "completed"
    assert "user_id" not in result.json() and "profile" not in result.json()
    assert c.get("/api/v1/admin/session").status_code == 401


@pytest.mark.parametrize("shared", [False, True])
def test_moderator_erases_and_keeps_only_a_bounded_private_card(
    members, clients, migration_engine, shared
):
    if shared:
        _, match = matched(members)
    staff = clients()
    staff_account = login(staff, 303)
    grant(migration_engine, staff_account)
    c, account = members[0]
    request = request_removal(members[0])
    request["user_id"] = account["user"]["id"]
    result = execute((staff, staff_account), request)
    assert result.status_code == 200, result.text
    assert result.json()["state"] == "completed", result.text
    assert result.json()["retained_profile_available"]
    assert c.get("/api/v1/me").status_code == 401
    assert members[1][0].get("/api/v1/me").status_code == 200
    if shared:
        r = members[1][0].get(f"/api/v1/matches/{match['id']}")
        assert r.status_code == 200, r.text
        assert any(p["deleted"] for p in r.json()["match"]["participants"])
        meeting = members[1][0].get(f"/api/v1/matches/{match['id']}/meeting")
        assert meeting.status_code == 200, meeting.text
        assert meeting.json()["cancellation"]["kind"] == "account_erasure"
        assert meeting.json()["allowed_actions"] == []
    held = staff.get(f"/api/v1/admin/erasure-requests/{request['id']}/retained-profile")
    assert held.status_code == 200, held.text
    assert held.json()["label"] == "Аккаунт удалён"
    photo_url = held.json()["photo_url"]
    retained_photo = staff.get(photo_url)
    assert retained_photo.status_code == 200
    assert retained_photo.headers["content-type"] == "image/jpeg"
    assert "no-store" in retained_photo.headers["cache-control"]
    assert c.get(photo_url).status_code == 401
    assert members[1][0].get(photo_url).status_code == 403
    assert "telegram" not in held.text.lower() and "username" not in held.text.lower()
    assert (
        members[1][0]
        .get(f"/api/v1/admin/erasure-requests/{request['id']}/retained-profile")
        .status_code
        == 403
    )
    status = c.post("/api/v1/account-deletion/status", json={"token": request["receipt_token"]})
    assert status.status_code == 200, status.text
    assert status.json()["request"]["state"] == "completed"
    assert "name" not in status.json()["request"]
    restored = login(c, 101)
    assert restored["profile"] is None
    assert restored["user"]["id"] != account["user"]["id"]
    with migration_engine.connect() as conn:
        old = (
            conn.execute(select(User.__table__).where(User.id == uuid.UUID(account["user"]["id"])))
            .mappings()
            .one()
        )
        assert old["telegram_user_id"] is None and old["private_username"] is None
        assert (
            conn.execute(
                select(Profile).where(Profile.user_id == uuid.UUID(account["user"]["id"]))
            ).first()
            is None
        )
