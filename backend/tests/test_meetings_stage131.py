"""Текущее время договорённости, три часа и отсутствие повторных напоминаний."""

import uuid
from datetime import datetime, timedelta

import pytest
from bot_helpers import bot_settings as bot_settings
from bot_helpers import clock as clock
from bot_helpers import message, run
from sqlalchemy import select
from test_accounts import clients as clients
from test_accounts import headers
from test_meeting_management import action, matched, meeting, new_conditions
from test_plans import members as members

from poidem.db.models import Match, NotificationJob
from poidem.services import meeting_reminders

pytestmark = pytest.mark.database


def propose_and_accept(members, match, starts):
    (a, aa), (b, bb) = members
    result = a.post(
        f"/api/v1/matches/{match['id']}/proposals",
        headers=headers(aa),
        json={**new_conditions(a, match), "starts_at": starts.isoformat()},
    )
    assert result.status_code == 200, result.text
    proposal = result.json()["proposal"]
    result = b.post(
        f"/api/v1/matches/{match['id']}/proposals/{proposal['id']}/decision",
        headers=headers(bb),
        json={"decision": "accept", "expected_version": proposal["version"]},
    )
    assert result.status_code == 200, result.text
    return result.json()


def test_multiple_reschedules_after_original_time_use_current_agreement(members, clock):
    _, match = matched(members)
    original = datetime.fromisoformat(match["starts_at"])
    first = propose_and_accept(members, match, original + timedelta(days=4))
    clock[0] = original + timedelta(days=1)
    assert "propose" in meeting(members[0][0], match)["allowed_actions"]
    second = propose_and_accept(members, match, original + timedelta(days=7))
    third = propose_and_accept(members, match, original + timedelta(days=8))
    assert datetime.fromisoformat(third["original"]["starts_at"]) == original
    assert datetime.fromisoformat(third["current"]["starts_at"]) == original + timedelta(days=8)
    assert len([e for e in third["events"] if e["kind"] == "reschedule_accepted"]) == 3
    assert second["version"] > first["version"]


def test_reminder_is_scheduled_for_two_and_duplicate_schedule_preserves_pending(
    members, bot_settings, migration_engine
):
    _, match = matched(members)

    async def repeat(db, *_):
        async with db.sessions() as session:
            value = await session.get(Match, uuid.UUID(match["id"]))
            await meeting_reminders.schedule(session, value)
            await meeting_reminders.schedule(session, value)
            await session.commit()

    run(bot_settings, repeat)
    with migration_engine.connect() as conn:
        rows = (
            conn.execute(
                select(NotificationJob.__table__).where(
                    NotificationJob.kind == meeting_reminders.KIND
                )
            )
            .mappings()
            .all()
        )
    assert len(rows) == 2 and all(r["state"] == "pending" for r in rows)
    assert all(
        r["due_at"] == datetime.fromisoformat(match["starts_at"]) - timedelta(hours=3) for r in rows
    )


def test_reminder_sends_once_and_reschedules_do_not_spam(
    members, bot_settings, clock, migration_engine
):
    _, match = matched(members)

    async def connect(db, bot, handler, worker):
        await handler.process(message(9501))
        await handler.process(message(9502, 202))
        for _ in range(12):
            await worker.run_once()

    run(bot_settings, connect)
    clock[0] = datetime.fromisoformat(match["starts_at"]) - timedelta(hours=3)

    async def deliver(db, bot, handler, worker):
        for _ in range(8):
            await worker.run_once()
        assert len(bot.sent) == 2
        assert all("Напоминание о встрече" in call["text"] for call in bot.sent)
        assert all(
            f"match/{match['id']}" in call["reply_markup"].inline_keyboard[0][0].web_app.url
            for call in bot.sent
        )

    run(bot_settings, deliver)
    propose_and_accept(
        members, match, datetime.fromisoformat(match["starts_at"]) + timedelta(days=2)
    )
    with migration_engine.connect() as conn:
        reminders = (
            conn.execute(
                select(NotificationJob.state).where(NotificationJob.kind == meeting_reminders.KIND)
            )
            .scalars()
            .all()
        )
    assert reminders == ["sent", "sent"]


def test_late_match_does_not_enqueue_and_cancellation_suppresses(
    members, bot_settings, clock, migration_engine
):
    _, match = matched(members)
    clock[0] = datetime.fromisoformat(match["starts_at"]) - timedelta(hours=1)
    # Перенос менее чем за3ч не создаёт напоминания для новой договорённости.
    propose_and_accept(members, match, clock[0] + timedelta(hours=2))
    with migration_engine.connect() as conn:
        rows = (
            conn.execute(
                select(NotificationJob.state).where(NotificationJob.kind == meeting_reminders.KIND)
            )
            .scalars()
            .all()
        )
    assert rows and all(state == "suppressed" for state in rows)
    assert action(*members[0], match, "cancel").status_code == 200


def test_ambiguous_transport_is_not_retried(members, bot_settings, clock):
    _, match = matched(members)

    async def connect(db, bot, handler, worker):
        await handler.process(message(9601))
        await handler.process(message(9602, 202))
        for _ in range(12):
            await worker.run_once()

    run(bot_settings, connect)
    clock[0] = datetime.fromisoformat(match["starts_at"]) - timedelta(hours=3)

    async def uncertain(db, bot, handler, worker):
        bot.errors = [
            OSError("Synthetic ambiguous transport"),
            OSError("Synthetic ambiguous transport"),
        ]
        for _ in range(8):
            await worker.run_once()
        assert len(bot.calls) == 2
        async with db.sessions() as session:
            rows = (
                await session.scalars(
                    select(NotificationJob).where(NotificationJob.kind == meeting_reminders.KIND)
                )
            ).all()
            assert all(
                r.state == "failed" and r.safe_error_code == "telegram_ambiguous" for r in rows
            )

    run(bot_settings, uncertain)
