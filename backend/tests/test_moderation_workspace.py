"""D80: real isolated PostgreSQL and existing authenticated workflows, no production data."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from bot_helpers import clock as clock
from sqlalchemy import select, update
from test_accounts import clients as clients
from test_accounts import headers, profile, upload
from test_erasure_safety_stage131 import staff_member
from test_erasure_stage131 import request_removal
from test_meeting_feedback import answer
from test_meeting_feedback import meeting as meeting
from test_photo_verification import ready as ready
from test_photo_verification import sent
from test_plans import body, create, publish
from test_plans import members as members
from test_safety import context, published, report

from poidem.db.models import (
    AdminAuditLog,
    FeedbackAnswer,
    Photo,
    PhotoVerification,
    Profile,
    Report,
    User,
)

pytestmark = pytest.mark.database


@pytest.mark.parametrize(
    "role,expected",
    [("owner", 200), ("admin", 200), ("moderator", 200), ("analyst", 403), ("user", 403)],
)
def test_queue_permissions_are_server_checked(clients, migration_engine, role, expected):
    staff, _ = staff_member(clients, migration_engine, role)
    assert staff.get("/api/v1/admin/moderation/queue").status_code == expected
    anonymous = clients()
    assert anonymous.get("/api/v1/admin/moderation/queue").status_code == 401


def test_global_paging_counts_urgency_and_bound_cursor(members, clients, migration_engine):
    plan = published(members)
    with migration_engine.begin() as conn:
        for i in range(31):
            conn.execute(
                Report.__table__.insert().values(
                    reporter_id=uuid.UUID(members[1][1]["user"]["id"]),
                    plan_id=uuid.UUID(plan["id"]),
                    target_key=f"synthetic-workspace:{i}",
                    target_type="plan",
                    reason_code="danger" if i == 30 else "content",
                )
            )
    staff, _ = staff_member(clients, migration_engine, "owner")
    first = staff.get("/api/v1/admin/moderation/queue", params={"limit": 7})
    assert first.status_code == 200, first.text
    page = first.json()
    assert page["counts"]["reports"] == 31
    assert page["total"] == 32 and page["counts"]["places"] == 1
    assert page["items"][0]["urgent"] and page["items"][0]["title"] == "danger"
    ids = [(row["kind"], row["id"]) for row in page["items"]]
    cursor = page["next_cursor"]
    assert (
        staff.get(
            "/api/v1/admin/moderation/queue", params={"kind": "photos", "cursor": cursor}
        ).status_code
        == 422
    )
    while cursor:
        value = staff.get(
            "/api/v1/admin/moderation/queue", params={"cursor": cursor, "limit": 7}
        ).json()
        ids.extend((row["kind"], row["id"]) for row in value["items"])
        cursor = value["next_cursor"]
    assert len(ids) == len(set(ids)) == 32
    assert (
        staff.get("/api/v1/admin/moderation/queue", params={"cursor": "broken"}).status_code == 422
    )
    assert (
        staff.get("/api/v1/admin/moderation/queue", params={"state": "history"}).json()["total"]
        == 0
    )


def test_owner_all_five_workflows_and_attention_privacy(
    ready, meeting, clients, migration_engine, clock
):
    verification = sent(ready)
    _, match_id = meeting
    assert answer(ready[0], match_id).status_code == 200
    created = create(*ready[0], body(starts_at=(clock[0] + timedelta(days=2)).isoformat()))
    assert created.status_code == 201, created.text
    plan = publish(*ready[0], created.json()["plan"]).json()["plan"]
    assert report(*ready[1], context(plan["id"])).status_code == 201
    request_removal(ready[1])
    with migration_engine.begin() as conn:
        conn.execute(
            update(PhotoVerification)
            .where(PhotoVerification.id == uuid.UUID(verification["id"]))
            .values(expires_at=clock[0] + timedelta(days=1))
        )
        conn.execute(update(FeedbackAnswer).values(review_attention=True))
    staff, _ = staff_member(clients, migration_engine, "owner")
    result = staff.get("/api/v1/admin/moderation/queue")
    assert result.status_code == 200, result.text
    assert {row["kind"] for row in result.json()["items"]} == {
        "reports",
        "photos",
        "places",
        "reviews",
        "erasures",
    }
    for kind in ("reports", "photos", "places", "reviews", "erasures"):
        value = staff.get("/api/v1/admin/moderation/queue", params={"kind": kind}).json()
        assert value["items"] and all(row["kind"] == kind for row in value["items"])
    with migration_engine.begin() as conn:
        conn.execute(update(FeedbackAnswer).values(legacy_private=True))
    assert (
        staff.get(
            "/api/v1/admin/moderation/queue", params={"kind": "reviews", "state": "all"}
        ).json()["total"]
        == 0
    )


def test_plan_report_current_photo_is_contextual_and_historical_gap_is_honest(
    members, clients, migration_engine
):
    plan = published(members)
    identity = report(*members[1], context(plan["id"]), comment="Тестовый контекст жалобы").json()[
        "id"
    ]
    staff, _ = staff_member(clients, migration_engine, "moderator")
    value = staff.get(f"/api/v1/admin/reports/{identity}")
    assert value.status_code == 200, value.text
    data = value.json()
    assert "photo_id" not in data["evidence"]  # Never backfill an old photo with the current one.
    assert data["current"]["plan"]["id"] == plan["id"]
    assert data["current"]["subject"]["name"]
    url = data["current"]["subject"]["photo_url"]
    media = staff.get(url)
    assert media.status_code == 200 and media.headers["cache-control"] == "no-store"
    assert staff.get("/api/v1/admin/users").status_code == 403
    assert members[1][0].get(url).status_code == 403
    assert clients().get(url).status_code == 401
    assert "telegram" not in str(data["current"]).lower()
    assert staff.get(url.rsplit("/", 1)[0] + "/" + str(uuid.uuid4())).status_code == 404
    owner_id = uuid.UUID(members[0][1]["user"]["id"])
    with migration_engine.begin() as conn:
        conn.execute(update(User).where(User.id == owner_id).values(account_status="blocked"))
        pid = conn.scalar(select(Profile.photo_id).where(Profile.user_id == owner_id))
        conn.execute(update(Photo).where(Photo.id == pid).values(moderation_status="rejected"))
        conn.execute(
            update(Profile).where(Profile.user_id == owner_id).values(moderation_status="rejected")
        )
    assert staff.get(url).status_code == 200  # A reviewer may inspect restricted content.
    with migration_engine.connect() as conn:
        assert conn.scalar(
            select(AdminAuditLog.id).where(
                AdminAuditLog.action == "moderation_report_current_photo_read"
            )
        )
    # This fixture reuses the same staff identity: revocation applies to the old session too.
    analyst, _ = staff_member(clients, migration_engine, "analyst")
    assert analyst.get(url).status_code == 403
    assert staff.get(url).status_code == 403


def test_current_photo_replacement_and_deleted_materials_revoke_old_url(
    members, clients, migration_engine
):
    plan = published(members)
    identity = report(*members[1], context(plan["id"])).json()["id"]
    staff, _ = staff_member(clients, migration_engine, "owner")
    original = staff.get(f"/api/v1/admin/reports/{identity}").json()["current"]["subject"][
        "photo_url"
    ]
    client, account = members[0]
    photo = upload(client, account).json()
    assert (
        client.put(
            "/api/v1/me/profile", json=profile(photo, expected_version=1), headers=headers(account)
        ).status_code
        == 200
    )
    assert staff.get(original).status_code == 404
    current = staff.get(f"/api/v1/admin/reports/{identity}").json()["current"]["subject"][
        "photo_url"
    ]
    assert staff.get(current).status_code == 200
    with migration_engine.begin() as conn:
        conn.execute(
            update(Photo)
            .where(Photo.id == uuid.UUID(photo["id"]))
            .values(processing_status="rejected")
        )
    assert staff.get(current).status_code == 404
    assert (
        staff.get(f"/api/v1/admin/reports/{identity}").json()["current"]["subject"]["photo_url"]
        is None
    )


def test_erased_subject_never_uses_retained_profile_in_report(members, clients, migration_engine):
    plan = published(members)
    identity = report(*members[1], context(plan["id"])).json()["id"]
    staff, _ = staff_member(clients, migration_engine, "owner")
    url = staff.get(f"/api/v1/admin/reports/{identity}").json()["current"]["subject"]["photo_url"]
    # Simulate the erased identity boundary while a stale Profile still exists.
    with migration_engine.begin() as conn:
        conn.execute(
            update(User)
            .where(User.id == uuid.UUID(members[0][1]["user"]["id"]))
            .values(
                erased_at=datetime.now(UTC),
                telegram_user_id=None,
                private_username=None,
                account_status="erased",
            )
        )
    assert staff.get(url).status_code == 404
    current = staff.get(f"/api/v1/admin/reports/{identity}").json()["current"]
    assert current["subject"] is None and current["plan"] is None


def test_chat_report_keeps_reported_partner_instead_of_plan_author(
    members, meeting, clients, migration_engine
):
    plan, match_id = meeting
    identity = report(*members[0], context(match_id, "chat", "match")).json()["id"]
    staff, _ = staff_member(clients, migration_engine, "moderator")
    result = staff.get(f"/api/v1/admin/reports/{identity}")
    assert result.status_code == 200, result.text
    current = result.json()["current"]
    assert current["plan"]["id"] == plan["id"]
    assert current["subject"]["photo_url"]
    assert staff.get(current["subject"]["photo_url"]).status_code == 200
    # Both names can coincide in fixtures; distinguish by the actual bound Photo owner.
    with migration_engine.connect() as conn:
        photo_id = conn.scalar(
            select(Profile.photo_id).where(
                Profile.user_id == uuid.UUID(members[1][1]["user"]["id"])
            )
        )
    assert current["subject"]["photo_url"].endswith(str(photo_id))
