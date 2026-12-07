from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from bot_helpers import bot_settings as bot_settings
from bot_helpers import clock as clock
from bot_helpers import message, run
from sqlalchemy import select
from test_accounts import clients as clients
from test_accounts import headers, profile, upload
from test_chat_archive import paired
from test_direct_moderation import command, impose
from test_erasure_safety_stage131 import staff_member
from test_moderation_notifications import enable
from test_photo_verification import decide, sent
from test_photo_verification import ready as ready
from test_plans import members as members

from poidem.db.models import NotificationJob
from poidem.services import moderation_notifications

pytestmark = pytest.mark.database


def test_last_effective_owner_is_protected_when_another_owner_is_restricted(
    members, clients, migration_engine, clock
):
    owner, account = staff_member(clients, migration_engine, "owner")
    other, other_account = staff_member(clients, migration_engine, "owner", identity=404)
    imposed = impose(
        owner,
        account,
        (other, other_account),
        command(action="temporary_block", expires_at=(clock[0] + timedelta(days=1)).isoformat()),
    )
    assert imposed.status_code == 200, imposed.text
    assert other.get("/api/v1/admin/session").status_code == 403
    identity = account["user"]["id"]
    row = next(
        item for item in owner.get("/api/v1/admin/team").json()["items"] if item["id"] == identity
    )
    demoted = owner.put(
        f"/api/v1/admin/team/{identity}/role",
        json={
            "role": "user",
            "version": row["version"],
            "confirm_user_id": identity,
            "reason": "Synthetic acceptance: last effective owner",
        },
        headers=headers(account),
    )
    assert demoted.status_code == 409, demoted.text


def test_moderator_has_no_free_access_to_private_chat(members, clients, migration_engine):
    _, match = paired(members)
    moderator, _ = staff_member(clients, migration_engine, "moderator")
    assert moderator.get(f"/api/v1/matches/{match}/messages").status_code == 404
    assert moderator.get("/api/v1/admin/users").status_code == 403


def test_complete_owner_photo_correction_survives_undelivered_notice(
    ready, clients, migration_engine, bot_settings, clock
):
    staff, account = staff_member(clients, migration_engine, "owner")
    client, user = ready[0]
    context = staff.get(f"/api/v1/admin/moderation/users/{user['user']['id']}")
    assert context.status_code == 200 and "require_photo" in context.json()["allowed_actions"]
    required = impose(staff, account, ready[0], command(action="require_photo"))
    assert required.status_code == 200, required.text
    spam = impose(
        staff,
        account,
        ready[0],
        command(
            action="temporary_block",
            expected_version=2,
            expires_at=(clock[0] + timedelta(days=1)).isoformat(),
        ),
    )
    assert spam.status_code == 200, spam.text

    async def undelivered(db, bot, handler, worker):
        for _ in range(3):
            await worker.run_once()
        assert not bot.sent  # No bot binding: do not fake a delivered notification.

    run(bot_settings, undelivered)
    with migration_engine.connect() as connection:
        states = list(
            connection.scalars(
                select(NotificationJob.state).where(
                    NotificationJob.kind == "own_moderation_decision"
                )
            )
        )
        assert states and set(states) == {"suppressed"}
    own = client.get("/api/v1/me/moderation").json()
    assert own["restricted"] and len(own["items"]) == 2
    photo = upload(client, user).json()
    saved = client.put(
        "/api/v1/me/profile", json=profile(photo, expected_version=1), headers=headers(user)
    )
    assert saved.status_code == 200, saved.text
    assert client.get("/api/v1/me/moderation").json()["restricted"]
    current = sent(ready)
    detail = staff.get(f"/api/v1/admin/photo-verifications/{current['id']}").json()
    assert detail["correction_required"] and detail["can_decide"]
    assert decide(staff, account, current).status_code == 200
    result = {row["action"]: row for row in client.get("/api/v1/me/moderation").json()["items"]}
    assert result["require_photo"]["lifted"] and result["temporary_block"]["active"]
    assert len(result["require_photo"]["history"]) == 2


def test_daily_snapshot_includes_requested_cases_but_never_later_versions(
    members, clients, migration_engine, bot_settings, clock
):
    clock[0] = datetime(2027, 1, 12, 9, 59, tzinfo=ZoneInfo("Europe/Moscow"))
    staff, account = staff_member(clients, migration_engine, "owner")
    enable((staff, account))

    async def bind(db, bot, handler, worker):
        await handler.process(message(67100, 303))

    run(bot_settings, bind)
    applied = impose(staff, account, members[0], command(action="require_profile")).json()
    requested = members[0][0].post(
        f"/api/v1/me/moderation/{applied['id']}/review",
        json=command(
            action="request_review", expected_version=applied["version"], internal_note=""
        ),
        headers=headers(members[0][1]),
    )
    assert requested.status_code == 200, requested.text
    assert (
        staff.get("/api/v1/admin/moderation/queue", params={"kind": "cases"}).json()["total"] == 1
    )
    clock[0] += timedelta(minutes=1)

    async def capture(db, *_):
        async with db.sessions() as session:
            await moderation_notifications.schedule(session, bot_settings)
            snapshot = await moderation_notifications.counters(
                session, settings=bot_settings, capture=True
            )
            assert len(snapshot["cases"]) == 1
            assert (await moderation_notifications.counters(session, snapshot=snapshot))[
                "cases"
            ] == 1
            return snapshot

    snapshot = run(bot_settings, capture)
    current = staff.get(f"/api/v1/admin/moderation/cases/{applied['case_id']}").json()
    released = staff.post(
        f"/api/v1/admin/moderation/restrictions/{applied['id']}/resolve",
        json=command(action="lift", expected_version=current["version"]),
        headers=headers(account),
    )
    assert released.status_code == 200, released.text
    requested = members[0][0].post(
        f"/api/v1/me/moderation/{applied['id']}/review",
        json=command(
            action="request_review", expected_version=released.json()["version"], internal_note=""
        ),
        headers=headers(members[0][1]),
    )
    assert requested.status_code == 200, requested.text

    async def verify_snapshot(db, *_):
        async with db.sessions() as session:
            assert (await moderation_notifications.counters(session))["cases"] == 1
            assert (await moderation_notifications.counters(session, snapshot=snapshot))[
                "cases"
            ] == 0

    run(bot_settings, verify_snapshot)
