"""UI projections use actual restrictions; navigation metadata never grants access."""

import uuid

import pytest
from test_accounts import clients as clients
from test_accounts import headers, profile
from test_direct_moderation import command, impose
from test_erasure_safety_stage131 import staff_member
from test_plans import members as members

pytestmark = pytest.mark.database


@pytest.mark.parametrize(
    "field", ["name", "bio", "age", "gender_code", "preference_code", "interest_ids", None]
)
def test_profile_field_projection_and_unchanged_correction_workflow(
    members, clients, migration_engine, field
):
    staff, account = staff_member(clients, migration_engine, "owner")
    payload = command(action="require_profile", profile_field=field)
    response = impose(staff, account, members[0], payload)
    assert response.status_code == 200, response.text
    row = response.json()
    assert row["profile_field"] == field
    assert row["ui_state"] == "profile_edit"
    assert impose(staff, account, members[0], payload).json()["id"] == row["id"]
    user, auth = members[0]
    old = user.get("/api/v1/me/profile").json()["profile"]
    saved = user.put(
        "/api/v1/me/profile",
        json=profile(
            {"id": old["photo"]["id"]},
            expected_version=old["version"],
            bio="Сохранённое исправление",
        ),
        headers=headers(auth),
    )
    assert saved.status_code == 200
    own = user.get("/api/v1/me/moderation").json()
    assert own["restricted"]
    assert own["items"][0]["ui_state"] == "profile_saved"
    submitted = user.post(
        f"/api/v1/me/moderation/{row['id']}/review",
        json={
            "command_id": str(uuid.uuid4()),
            "expected_version": row["version"],
            "reason": "Исправление сохранено",
            "action": "submit_correction",
        },
        headers=headers(auth),
    )
    assert submitted.status_code == 200, submitted.text
    current = user.get("/api/v1/me/moderation").json()["items"][0]
    assert current["ui_state"] == "correction_pending"
    assert not current["can_request_review"]
    assert not current["can_submit_correction"]


@pytest.mark.parametrize(
    "action,field",
    [("warning", "bio"), ("require_photo", "name"), ("require_profile", "telegram_id")],
)
def test_unsupported_field_context_rejected(members, clients, migration_engine, action, field):
    staff, account = staff_member(clients, migration_engine, "owner")
    result = impose(staff, account, members[0], command(action=action, profile_field=field))
    assert result.status_code == 422
    assert not members[0][0].get("/api/v1/me/moderation").json()["items"]


def test_cancelled_history_is_not_an_active_requirement(members, clients, migration_engine):
    staff, auth = staff_member(clients, migration_engine, "owner")
    row = impose(staff, auth, members[0], command(action="require_profile")).json()
    response = staff.post(
        f"/api/v1/admin/moderation/restrictions/{row['id']}/resolve",
        json=command(action="reverse", expected_version=row["version"]),
        headers=headers(auth),
    )
    assert response.status_code == 200, response.text
    own = members[0][0].get("/api/v1/me/moderation").json()
    assert not own["restricted"]
    assert own["items"][0]["ui_state"] == "cancelled"
    assert not own["items"][0]["active"]
    assert not own["items"][0]["can_request_review"]


def test_participant_effective_status_is_not_legacy_flag_only(members, clients, migration_engine):
    staff, auth = staff_member(clients, migration_engine, "owner")
    identity = members[0][1]["user"]["id"]
    impose(staff, auth, members[0], command(action="require_profile"))
    result = staff.get(f"/api/v1/admin/moderation/users/{identity}")
    assert result.status_code == 200
    assert result.json()["effective_restricted"]
    assert staff.get(f"/api/v1/admin/users/{identity}").json()["effective_restricted"]
