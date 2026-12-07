import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest
from bot_helpers import bot_settings as bot_settings
from bot_helpers import clock as clock
from sqlalchemy import func, select, update
from test_accounts import clients as clients
from test_accounts import headers, profile, upload
from test_chat_archive import paired, send
from test_connections import respond
from test_erasure_safety_stage131 import staff_member
from test_erasure_stage131 import execute, request_removal
from test_photo_verification import decide, sent
from test_photo_verification import ready as ready
from test_plans import members as members
from test_plans import publish
from test_safety import published

from poidem.db.models import (
    ModerationCase,
    ModerationDecision,
    NotificationJob,
    User,
    UserRestriction,
)

pytestmark = pytest.mark.database


def command(**changes):
    return {
        "command_id": str(uuid.uuid4()),
        "expected_version": 1,
        "action": "warning",
        "reason": "Проверочная причина для пользователя",
        "internal_note": "Закрытая служебная заметка",
        **changes,
    }


def impose(staff, account, member, payload):
    current = member[0].get("/api/v1/me/profile").json()["profile"]
    payload = {
        **payload,
        "confirm_user_id": member[1]["user"]["id"],
        "profile_version": current["version"] if current else None,
    }
    return staff.post(
        f"/api/v1/admin/moderation/users/{member[1]['user']['id']}/actions",
        json=payload,
        headers=headers(account),
    )


@pytest.mark.parametrize(
    "role,action,expected",
    [
        ("owner", "warning", 200),
        ("owner", "require_profile", 200),
        ("owner", "temporary_block", 200),
        ("owner", "permanent_block", 200),
        ("moderator", "warning", 200),
        ("moderator", "temporary_block", 200),
        ("moderator", "permanent_block", 403),
        ("analyst", "warning", 403),
        ("user", "warning", 403),
    ],
)
def test_roles_and_direct_actions_without_fake_report(
    members, clients, migration_engine, role, action, expected
):
    staff, account = staff_member(clients, migration_engine, role)
    payload = command(
        action=action,
        **(
            {"expires_at": (datetime.now(UTC) + timedelta(days=1)).isoformat()}
            if action == "temporary_block"
            else {}
        ),
    )
    response = impose(staff, account, members[0], payload)
    assert response.status_code == expected, response.text
    if expected == 200:
        assert response.json()["source"] == "Проверка по инициативе модератора"
        own = members[0][0].get("/api/v1/me/moderation").json()
        assert own["restricted"] == (action != "warning")
        assert "Закрытая служебная заметка" not in str(own)


def test_correction_save_never_lifts_and_command_is_idempotent(members, clients, migration_engine):
    plan = published(members)
    staff, account = staff_member(clients, migration_engine, "owner")
    payload = command(action="require_profile")
    first = impose(staff, account, members[0], payload)
    assert first.status_code == 200, first.text
    again = impose(staff, account, members[0], payload)
    assert again.status_code == 200 and again.json()["id"] == first.json()["id"]
    a, aa = members[0]
    old = a.get("/api/v1/me/profile").json()["profile"]
    saved = a.put(
        "/api/v1/me/profile",
        json=profile(
            {"id": old["photo"]["id"]}, expected_version=old["version"], bio="Исправленное описание"
        ),
        headers=headers(aa),
    )
    assert saved.status_code == 200, saved.text
    assert a.get("/api/v1/me/moderation").json()["restricted"]
    assert members[1][0].get("/api/v1/plans").json()["items"] == []
    assert publish(a, aa, {"id": plan["id"], "version": plan["version"]}).status_code == 403
    with migration_engine.connect() as conn:
        assert (
            conn.scalar(
                select(func.count())
                .select_from(ModerationCase)
                .where(ModerationCase.source == "moderator")
            )
            == 1
        )
        assert (
            conn.scalar(
                select(func.count())
                .select_from(NotificationJob)
                .where(NotificationJob.kind == "own_moderation_decision")
            )
            == 1
        )


def test_photo_correction_requires_new_photo_and_preserves_other_restrictions(
    ready, clients, migration_engine
):
    staff, account = staff_member(clients, migration_engine, "owner")
    first = impose(staff, account, ready[0], command(action="require_photo"))
    assert first.status_code == 200, first.text
    spam = impose(
        staff,
        account,
        ready[0],
        command(
            action="temporary_block",
            expected_version=2,
            expires_at=(datetime.now(UTC) + timedelta(days=1)).isoformat(),
        ),
    )
    assert spam.status_code == 200, spam.text
    old = sent(ready)
    result = decide(staff, account, old)
    assert result.status_code == 200, result.text
    assert ready[0][0].get("/api/v1/me/moderation").json()["restricted"]
    client, user = ready[0]
    photo = upload(client, user).json()
    saved = client.put(
        "/api/v1/me/profile", json=profile(photo, expected_version=1), headers=headers(user)
    )
    assert saved.status_code == 200, saved.text
    assert client.get("/api/v1/me/moderation").json()["items"][1]["active"]
    current = sent(ready)
    result = decide(staff, account, current)
    assert result.status_code == 200, result.text
    states = {item["action"]: item for item in client.get("/api/v1/me/moderation").json()["items"]}
    assert states["require_photo"]["lifted"] and states["temporary_block"]["active"]
    assert decide(staff, account, current).status_code == 409


def test_photo_requirement_disabled_does_not_break_other_measures(
    members, clients, migration_engine
):
    staff, account = staff_member(clients, migration_engine, "owner")
    rejected = impose(staff, account, members[0], command(action="require_photo"))
    assert rejected.status_code in (409, 503), rejected.text
    assert impose(staff, account, members[0], command()).status_code == 200
    with migration_engine.connect() as conn:
        assert (
            conn.scalar(
                select(func.count())
                .select_from(ModerationCase)
                .where(ModerationCase.source == "moderator")
            )
            == 1
        )


def test_parallel_commands_are_versioned_and_same_retry_deduplicates(
    members, clients, migration_engine
):
    one = staff_member(clients, migration_engine, "owner", identity=303)
    two = staff_member(clients, migration_engine, "owner", identity=404)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda staff: impose(*staff, members[0], command()), [one, two]))
    assert sorted(result.status_code for result in results) == [200, 409]
    selected = next(result for result in results if result.status_code == 200).json()
    assert selected["version"] == 2


def test_appeal_and_profile_review_bind_to_current_saved_version(
    members, clients, migration_engine
):
    staff, account = staff_member(clients, migration_engine, "owner")
    item = impose(staff, account, members[0], command(action="require_profile")).json()
    client, user = members[0]
    photo = client.get("/api/v1/me/profile").json()["profile"]["photo"]
    assert (
        client.put(
            "/api/v1/me/profile",
            json=profile(photo, expected_version=1, bio="Исправленный текст"),
            headers=headers(user),
        ).status_code
        == 200
    )
    submitted = client.post(
        f"/api/v1/me/moderation/{item['id']}/review",
        json=command(
            action="submit_correction", expected_version=item["version"], internal_note=""
        ),
        headers=headers(user),
    )
    assert submitted.status_code == 200, submitted.text
    row = submitted.json()["items"][0]
    assert (
        staff.get("/api/v1/admin/moderation/queue", params={"kind": "cases"}).json()["total"] == 1
    )
    assert (
        client.put(
            "/api/v1/me/profile",
            json=profile(photo, expected_version=2, bio="Ещё одно исправление"),
            headers=headers(user),
        ).status_code
        == 200
    )
    stale = staff.post(
        f"/api/v1/admin/moderation/restrictions/{item['id']}/resolve",
        json=command(
            action="approve_correction", expected_version=row["version"], profile_version=2
        ),
        headers=headers(account),
    )
    assert stale.status_code == 409, stale.text
    again = client.post(
        f"/api/v1/me/moderation/{item['id']}/review",
        json=command(action="submit_correction", expected_version=row["version"], internal_note=""),
        headers=headers(user),
    )
    assert again.status_code == 200, again.text
    row = again.json()["items"][0]
    accepted = staff.post(
        f"/api/v1/admin/moderation/restrictions/{item['id']}/resolve",
        json=command(
            action="approve_correction", expected_version=row["version"], profile_version=3
        ),
        headers=headers(account),
    )
    assert accepted.status_code == 200, accepted.text
    assert not client.get("/api/v1/me/moderation").json()["restricted"]


def test_restricted_meeting_keeps_history_and_allows_cancellation(
    members, clients, migration_engine
):
    plan, match_id = paired(members)
    a, aa = members[0]
    assert send(a, aa, match_id, "Сообщение до ограничения").status_code == 201
    quota = a.get("/api/v1/me/quotas").json()["used"]
    staff, account = staff_member(clients, migration_engine, "owner")
    imposed = impose(staff, account, members[0], command(action="require_profile"))
    assert imposed.status_code == 200, imposed.text
    assert send(a, aa, match_id, "Новое сообщение").status_code == 403
    assert members[1][0].get(f"/api/v1/matches/{match_id}/chat").json()["can_send"] is False
    assert a.get(f"/api/v1/matches/{match_id}/messages").status_code == 200
    meeting = a.get(f"/api/v1/matches/{match_id}/meeting").json()
    cancelled = a.post(
        f"/api/v1/matches/{match_id}/cancel",
        json={"expected_version": meeting["version"]},
        headers=headers(aa),
    )
    assert cancelled.status_code == 200, cancelled.text
    assert a.get("/api/v1/me/quotas").json()["used"] == quota


def test_erasure_minimizes_new_private_notes_and_never_reveals_retained_data(
    members, clients, migration_engine
):
    staff, account = staff_member(clients, migration_engine, "owner")
    item = impose(staff, account, members[0], command()).json()
    request = request_removal(members[0]) | {"user_id": members[0][1]["user"]["id"]}
    erased = execute((staff, account), request)
    assert erased.status_code == 200, erased.text
    with migration_engine.connect() as conn:
        note = conn.execute(
            select(ModerationDecision.internal_note, ModerationDecision.request_fingerprint).where(
                ModerationDecision.case_id == uuid.UUID(item["case_id"])
            )
        ).first()
        assert note == (None, None)
        assert (
            conn.scalar(
                select(UserRestriction.baseline_photo_id).where(
                    UserRestriction.id == uuid.UUID(item["id"])
                )
            )
            is None
        )
    assert staff.get(f"/api/v1/admin/moderation/cases/{item['case_id']}").status_code == 404


def test_hidden_plan_does_not_restore_after_cancellation(members, clients, migration_engine):
    plan = published(members)
    staff, account = staff_member(clients, migration_engine, "owner")
    result = impose(
        staff,
        account,
        members[0],
        command(action="hide_plan", plan_id=plan["id"], plan_version=plan["version"]),
    )
    assert result.status_code == 200, result.text
    assert members[1][0].get("/api/v1/plans").json()["items"] == []
    a, aa = members[0]
    cancelled = a.post(
        f"/api/v1/plans/{plan['id']}/cancel",
        json={"expected_version": plan["version"]},
        headers=headers(aa),
    )
    assert cancelled.status_code == 200, cancelled.text
    row = result.json()
    lifted = staff.post(
        f"/api/v1/admin/moderation/restrictions/{row['id']}/resolve",
        json=command(action="lift", expected_version=row["version"]),
        headers=headers(account),
    )
    assert lifted.status_code == 200, lifted.text
    assert members[1][0].get("/api/v1/plans").json()["items"] == []


def test_restricted_candidate_and_author_cannot_create_or_accept_response(
    members, clients, migration_engine
):
    from test_connections import decide as choose

    plan = published(members)
    response = respond(*members[1], plan).json()["response"]
    staff, account = staff_member(clients, migration_engine, "owner")
    blocked = impose(staff, account, members[0], command(action="require_profile"))
    assert blocked.status_code == 200, blocked.text
    own_response = members[0][0].get("/api/v1/me/responses?direction=incoming").json()["items"][0]
    assert own_response["interaction_restricted"] is True
    assert own_response["participant_unavailable"] is False
    peer_response = members[1][0].get("/api/v1/me/responses?direction=outgoing").json()["items"][0]
    assert peer_response["interaction_restricted"] is True
    assert peer_response["participant_unavailable"] is True
    assert choose(*members[0], response).status_code == 403
    blocked_candidate = impose(staff, account, members[1], command(action="require_profile"))
    assert blocked_candidate.status_code == 200, blocked_candidate.text
    assert respond(*members[1], plan).status_code == 403


def test_self_actions_and_staff_protection(members, clients, migration_engine):
    staff, account = staff_member(clients, migration_engine, "owner")
    own = impose(
        staff,
        account,
        (staff, account),
        command(
            action="temporary_block", expires_at=(datetime.now(UTC) + timedelta(days=1)).isoformat()
        ),
    )
    assert own.status_code == 403, own.text
    moderator, moderator_account = staff_member(
        clients, migration_engine, "moderator", identity=404
    )
    protected = impose(moderator, moderator_account, (staff, account), command())
    assert protected.status_code == 403, protected.text
    applied = impose(
        staff,
        account,
        (moderator, moderator_account),
        command(
            action="temporary_block", expires_at=(datetime.now(UTC) + timedelta(days=1)).isoformat()
        ),
    )
    assert applied.status_code == 200, applied.text
    assert moderator.get("/api/v1/admin/session").status_code == 403
    wrong = moderator.post(
        f"/api/v1/admin/moderation/restrictions/{applied.json()['id']}/resolve",
        json=command(action="lift", expected_version=applied.json()["version"]),
        headers=headers(moderator_account),
    )
    assert wrong.status_code == 403, wrong.text


def test_legacy_block_can_be_repaired_and_reviewed_without_fake_history(
    ready, clients, migration_engine
):
    client, user = ready[0]
    with migration_engine.begin() as conn:
        conn.execute(
            update(User)
            .where(User.id == uuid.UUID(user["user"]["id"]))
            .values(account_status="blocked")
        )
    photo = upload(client, user).json()
    saved = client.put(
        "/api/v1/me/profile", json=profile(photo, expected_version=1), headers=headers(user)
    )
    assert saved.status_code == 200, saved.text
    assert sent(ready)["state"] == "pending"
    status = client.get("/api/v1/me/moderation").json()
    assert status["legacy_account_restricted"]
    requested = client.post(
        "/api/v1/me/moderation/legacy-review",
        json={
            "command_id": str(uuid.uuid4()),
            "expected_version": status["user_version"],
            "reason": "Прошу проверить прежнее ограничение",
        },
        headers=headers(user),
    )
    assert requested.status_code == 200, requested.text
    row = requested.json()["items"][0]
    staff, account = staff_member(clients, migration_engine, "owner")
    released = staff.post(
        f"/api/v1/admin/moderation/restrictions/{row['id']}/resolve",
        json=command(action="lift", expected_version=row["version"]),
        headers=headers(account),
    )
    assert released.status_code == 200, released.text
    assert not client.get("/api/v1/me/moderation").json()["legacy_account_restricted"]


def test_own_decision_notification_does_not_enable_ordinary_notifications(
    members, clients, migration_engine, bot_settings, clock
):
    from bot_helpers import message, run

    async def bind(db, bot, handler, worker):
        await handler.process(message(1, 101))

    run(bot_settings, bind)
    staff, account = staff_member(clients, migration_engine, "owner")
    imposed = impose(
        staff,
        account,
        members[0],
        command(action="require_profile", reason="Нужно убрать <b>запрещённый текст</b>"),
    )
    assert imposed.status_code == 200, imposed.text
    with migration_engine.begin() as conn:
        conn.execute(
            update(User)
            .where(User.id == uuid.UUID(members[0][1]["user"]["id"]))
            .values(account_status="blocked")
        )

    async def deliver(db, bot, handler, worker):
        for _ in range(3):
            if not await worker.run_once():
                break
            clock[0] += timedelta(seconds=2)
        assert len(bot.sent) == 1
        assert "&lt;b&gt;" in bot.sent[0]["text"]
        assert (
            bot.sent[0]["reply_markup"]
            .inline_keyboard[0][0]
            .web_app.url.endswith("/settings/moderation")
        )

    run(bot_settings, deliver)
    details = staff.get(f"/api/v1/admin/moderation/cases/{imposed.json()['case_id']}").json()
    assert details["delivery"][0]["state"] == "sent"


def test_temporary_expiry_does_not_remove_an_independent_hidden_plan(
    members, clients, migration_engine, clock
):
    plan = published(members)
    staff, account = staff_member(clients, migration_engine, "owner")
    blocked = impose(
        staff,
        account,
        members[0],
        command(action="temporary_block", expires_at=(clock[0] + timedelta(minutes=1)).isoformat()),
    )
    assert blocked.status_code == 200, blocked.text
    hidden = impose(
        staff,
        account,
        members[0],
        command(
            action="hide_plan", expected_version=2, plan_id=plan["id"], plan_version=plan["version"]
        ),
    )
    assert hidden.status_code == 200, hidden.text
    clock[0] += timedelta(minutes=2)
    state = members[0][0].get("/api/v1/me/moderation").json()
    assert state["restricted"] is False
    assert members[1][0].get("/api/v1/plans").json()["items"] == []
    lifted = staff.post(
        f"/api/v1/admin/moderation/restrictions/{hidden.json()['id']}/resolve",
        json=command(action="lift", expected_version=hidden.json()["version"]),
        headers=headers(account),
    )
    assert lifted.status_code == 200, lifted.text
    assert len(members[1][0].get("/api/v1/plans").json()["items"]) == 1


def test_existing_report_hide_cannot_bypass_staff_and_self_protection(
    members, clients, migration_engine
):
    from test_safety import context, report

    plan = published(members)
    entry = report(*members[1], context(plan["id"])).json()
    identity = uuid.UUID(members[0][1]["user"]["id"])
    with migration_engine.begin() as conn:
        conn.execute(update(User).where(User.id == identity).values(role_code="moderator"))
    staff, account = staff_member(clients, migration_engine, "moderator")
    url = f"/api/v1/admin/reports/{entry['id']}"
    assert staff.get(url).json()["can_hide_plan"] is False
    payload = {"action": "hide_plan", "reason": "Нарушение правил плана"}
    assert staff.post(url + "/decision", json=payload, headers=headers(account)).status_code == 403
    assert members[0][0].get(url).json()["can_hide_plan"] is False
    assert (
        members[0][0]
        .post(url + "/decision", json=payload, headers=headers(members[0][1]))
        .status_code
        == 403
    )
    owner, owner_account = staff_member(clients, migration_engine, "owner")
    assert owner.get(url).json()["can_hide_plan"] is True
    result = owner.post(url + "/decision", json=payload, headers=headers(owner_account))
    assert result.status_code == 200, result.text
