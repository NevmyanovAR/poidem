"""Only synthetic account photos; no verification selfie or production media."""

import uuid

import pytest
from sqlalchemy import select, update
from test_accounts import clients as clients
from test_accounts import headers, login, moderated_delete, profile, upload
from test_erasure_safety_stage131 import staff_member
from test_photo_verification import ready as ready
from test_photo_verification import sent
from test_plans import members as members

from poidem.db.models import AdminAuditLog, Photo, Profile, User

pytestmark = pytest.mark.database


def photo_link(staff, account):
    response = staff[0].get(f"/api/v1/admin/users/{account['user']['id']}")
    assert response.status_code == 200, response.text
    return response.json()["photo_url"]


@pytest.mark.parametrize(
    "role,expected",
    [("owner", 200), ("admin", 200), ("moderator", 403), ("analyst", 403), ("user", 403)],
)
def test_current_photo_requires_existing_users_permission(
    members, clients, migration_engine, role, expected
):
    staff = staff_member(clients, migration_engine, role)
    identity = members[0][1]["user"]["id"]
    picture = members[0][0].get("/api/v1/me").json()["profile"]["photo"]["id"]
    url = f"/api/v1/admin/users/{identity}/photo/{picture}"
    response = staff[0].get(url)
    assert response.status_code == expected, response.text
    assert staff[0].get("/api/v1/admin/users").status_code == expected
    if expected == 200:
        assert response.headers["content-type"] == "image/jpeg"
        assert response.headers["cache-control"] == "no-store"
        assert photo_link(staff, members[0][1]) == url
        listing = staff[0].get("/api/v1/admin/users").json()["items"]
        assert next(row for row in listing if row["id"] == identity)["photo_url"] == url
        assert not any("storage_key" in row for row in listing)
        with migration_engine.connect() as conn:
            assert conn.scalar(
                select(AdminAuditLog.id).where(
                    AdminAuditLog.action == "admin_user_photo_read",
                    AdminAuditLog.target_ref == f"user:{identity}",
                )
            )
        audit = staff[0].get("/api/v1/admin/audit", params={"kind": "reads", "user": identity})
        assert audit.status_code == 200
        assert any(row["action"] == "admin_user_photo_read" for row in audit.json()["items"])
    anonymous = clients()
    assert anonymous.get(url).status_code == 401
    assert members[1][0].get(url).status_code == 403


def test_replacement_and_cross_user_ids_cannot_open_an_old_photo(
    members, clients, migration_engine
):
    staff = staff_member(clients, migration_engine, "admin")
    client, account = members[0]
    old = photo_link(staff, account)
    # A pending upload is not the primary profile photo.
    new = upload(client, account).json()
    assert (
        staff[0].get(f"/api/v1/admin/users/{account['user']['id']}/photo/{new['id']}").status_code
        == 404
    )
    client.put(
        "/api/v1/me/profile", json=profile(new, expected_version=1), headers=headers(account)
    ).raise_for_status()
    assert staff[0].get(old).status_code == 404
    current = photo_link(staff, account)
    assert current != old and staff[0].get(current).status_code == 200
    assert (
        staff[0]
        .get(current.replace(account["user"]["id"], members[1][1]["user"]["id"]))
        .status_code
        == 404
    )
    with migration_engine.begin() as conn:
        conn.execute(
            update(User)
            .where(User.id == uuid.UUID(staff[1]["user"]["id"]))
            .values(role_code="moderator")
        )
    assert staff[0].get(current).status_code == 403


@pytest.mark.parametrize(
    "change", ["profile_removed", "photo_rejected", "file_missing", "account_erased"]
)
def test_photo_becomes_unavailable_after_revocation(
    members, clients, migration_engine, api_settings, change
):
    staff = staff_member(clients, migration_engine, "admin")
    client, account = members[0]
    url = photo_link(staff, account)
    identity = uuid.UUID(account["user"]["id"])
    if change == "account_erased":
        moderated_delete(clients, migration_engine, client, account)
    else:
        with migration_engine.begin() as conn:
            pid = conn.scalar(select(Profile.photo_id).where(Profile.user_id == identity))
            if change == "profile_removed":
                # Direct isolated fixture mutation, never an application deletion bypass.
                from poidem.db.models import ProfileInterest

                conn.execute(
                    ProfileInterest.__table__.delete().where(ProfileInterest.user_id == identity)
                )
                conn.execute(Profile.__table__.delete().where(Profile.user_id == identity))
            elif change == "photo_rejected":
                conn.execute(
                    update(Photo).where(Photo.id == pid).values(moderation_status="rejected")
                )
            else:
                key = conn.scalar(select(Photo.storage_key).where(Photo.id == pid))
                (api_settings.media_root / key).unlink()
    assert staff[0].get(url).status_code == 404
    assert photo_link(staff, account) is None or change == "file_missing"


def test_account_without_profile_has_neutral_empty_photo(clients, migration_engine):
    staff = staff_member(clients, migration_engine, "admin")
    account = login(clients(), 404)
    assert photo_link(staff, account) is None


def test_current_photo_route_never_serves_verification_materials(ready, clients, migration_engine):
    verification = sent(ready)
    staff = staff_member(clients, migration_engine, "admin")
    identity = ready[0][1]["user"]["id"]
    url = photo_link(staff, ready[0][1])
    assert staff[0].get(url).status_code == 200
    assert (
        staff[0].get(f"/api/v1/admin/users/{identity}/photo/{verification['id']}").status_code
        == 404
    )
    assert "verification" not in url and "selfie" not in url
