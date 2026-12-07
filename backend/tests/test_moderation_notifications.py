import uuid
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from bot_helpers import bot_settings as bot_settings
from bot_helpers import clock as clock
from bot_helpers import message, run
from sqlalchemy import select, update
from test_accounts import clients as clients
from test_accounts import headers
from test_erasure_safety_stage131 import staff_member
from test_erasure_stage131 import request_removal
from test_meeting_management import matched
from test_photo_verification import ready as ready
from test_plans import members as members
from test_safety import context, report

from poidem.db.models import NotificationJob, Report, User
from poidem.services import moderation_notifications as service

pytestmark = pytest.mark.database


def enable(staff):
    client, account = staff
    value = client.get("/api/v1/admin/notification-settings")
    assert value.status_code == 200, value.text
    result = client.put(
        "/api/v1/admin/notification-settings",
        headers=headers(account),
        json={"enabled": True, "expected_version": value.json()["version"]},
    )
    assert result.status_code == 200, result.text
    return result.json()


@pytest.mark.parametrize(
    "role,expected",
    [("user", 403), ("analyst", 403), ("moderator", 200), ("admin", 200), ("owner", 200)],
)
def test_subscription_permissions(clients, migration_engine, role, expected):
    staff = staff_member(clients, migration_engine, role)
    result = staff[0].get("/api/v1/admin/notification-settings")
    assert result.status_code == expected
    if expected == 200:
        value = enable(staff)
        assert value["enabled"] and not value["bot_ready"]
        assert (
            staff[0]
            .put(
                "/api/v1/admin/notification-settings",
                headers=headers(staff[1]),
                json={"enabled": True, "expected_version": value["version"] - 1},
            )
            .status_code
            == 200
        )
    else:
        assert (
            staff[0]
            .put(
                "/api/v1/admin/notification-settings",
                headers=headers(staff[1]),
                json={"enabled": True, "expected_version": 1},
            )
            .status_code
            == 403
        )


def setup(members, clients, engine, settings):
    staff = staff_member(clients, engine)
    enable(staff)

    async def start(db, bot, handler, worker):
        await handler.process(message(67001, 303))

    run(settings, start)
    request_removal(members[0])
    return staff


def test_daily_moscow_clock_and_restart_deduplication(
    members, clients, migration_engine, bot_settings, clock
):
    setup(members, clients, migration_engine, bot_settings)
    clock[0] = datetime(2027, 1, 12, 9, 59, tzinfo=ZoneInfo("Europe/Moscow"))

    async def schedule(db, *_):
        async with db.sessions() as session:
            await service.schedule(session, bot_settings)

    run(bot_settings, schedule)
    with migration_engine.connect() as conn:
        assert not conn.scalar(
            select(NotificationJob.id).where(NotificationJob.kind == service.DAILY)
        )
    clock[0] += timedelta(minutes=1)
    run(bot_settings, schedule)
    run(bot_settings, schedule)

    async def send(db, bot, handler, worker):
        for _ in range(4):
            await worker.run_once()
        assert len(bot.sent) == 1
        text = bot.sent[0]["text"]
        assert "Удаление аккаунтов: 1" in text and "Всего: 1" in text
        assert "Синтетический" not in text
        assert bot.sent[0]["reply_markup"].inline_keyboard[0][0].text == "Открыть админку"

    run(bot_settings, send)
    clock[0] += timedelta(hours=8)
    run(bot_settings, schedule)
    with migration_engine.connect() as conn:
        assert (
            len(
                list(
                    conn.scalars(
                        select(NotificationJob.id).where(NotificationJob.kind == service.DAILY)
                    )
                )
            )
            == 1
        )
    clock[0] = (clock[0] + timedelta(days=3)).replace(hour=10, minute=0)
    run(bot_settings, schedule)
    with migration_engine.connect() as conn:
        assert (
            len(
                list(
                    conn.scalars(
                        select(NotificationJob.id).where(NotificationJob.kind == service.DAILY)
                    )
                )
            )
            == 2
        )


@pytest.mark.parametrize(
    "change", ["role", "subscription", "closed", "stale_day", "blocked_bot", "global_off"]
)
def test_queued_digest_rechecks_current_state(
    members, clients, migration_engine, bot_settings, clock, change
):
    staff = setup(members, clients, migration_engine, bot_settings)
    clock[0] = datetime(2027, 1, 12, 10, 0, tzinfo=ZoneInfo("Europe/Moscow"))

    async def schedule(db, *_):
        async with db.sessions() as session:
            await service.schedule(session, bot_settings)

    run(bot_settings, schedule)
    with migration_engine.begin() as conn:
        if change == "role":
            conn.execute(
                update(User)
                .where(User.id == uuid.UUID(staff[1]["user"]["id"]))
                .values(role_code="user")
            )
        if change == "subscription":
            conn.execute(
                update(User)
                .where(User.id == uuid.UUID(staff[1]["user"]["id"]))
                .values(moderation_notifications_enabled=False)
            )
        if change == "closed":
            from poidem.db.models import ErasureRequest

            conn.execute(update(ErasureRequest).values(state="withdrawn"))
        if change in ("blocked_bot", "global_off"):
            from poidem.db.models import BotBinding

            conn.execute(
                update(BotBinding).values(
                    **(
                        {"access_state": "denied"}
                        if change == "blocked_bot"
                        else {"notifications_enabled": False}
                    )
                )
            )
    if change == "stale_day":
        clock[0] += timedelta(days=1)

    async def send(db, bot, handler, worker):
        for _ in range(3):
            await worker.run_once()
        assert not bot.sent

    run(bot_settings, send)


def test_empty_queues_do_not_generate_digest(clients, migration_engine, bot_settings, clock):
    staff = staff_member(clients, migration_engine)
    enable(staff)
    clock[0] = datetime(2027, 1, 12, 10, 0, tzinfo=ZoneInfo("Europe/Moscow"))

    async def check(db, bot, handler, worker):
        await handler.process(message(67101, 303))
        async with db.sessions() as session:
            assert (await service.counters(session))["total"] == 0
            await service.schedule(session, bot_settings)
        assert not await worker.run_once()

    run(bot_settings, check)


def test_empty_morning_is_recorded_and_later_tasks_wait_until_tomorrow(
    members, clients, migration_engine, bot_settings, clock
):
    staff = staff_member(clients, migration_engine)
    enable(staff)
    clock[0] = datetime(2027, 1, 12, 10, 0, tzinfo=ZoneInfo("Europe/Moscow"))

    async def schedule(db, bot, handler, worker):
        await handler.process(message(78001, 303))
        async with db.sessions() as session:
            await service.schedule(session, bot_settings)

    run(bot_settings, schedule)
    clock[0] += timedelta(hours=2)
    request_removal(members[0])
    run(bot_settings, schedule)
    with migration_engine.connect() as conn:
        assert not conn.scalar(
            select(NotificationJob.id).where(NotificationJob.kind == service.DAILY)
        )
    clock[0] = (clock[0] + timedelta(days=1)).replace(hour=10)
    run(bot_settings, schedule)
    clock[0] += timedelta(minutes=5)
    request_removal(members[1])
    run(bot_settings, schedule)

    async def send(db, bot, handler, worker):
        for _ in range(3):
            await worker.run_once()
        assert len(bot.sent) == 1
        assert "Удаление аккаунтов: 1" in bot.sent[0]["text"]
        assert "Всего: 1" in bot.sent[0]["text"]
        assert "Проверка фото: 0" not in bot.sent[0]["text"]

    run(bot_settings, send)


def test_late_unknown_morning_skips_new_daily_tasks(
    members, clients, migration_engine, bot_settings, clock
):
    setup(members, clients, migration_engine, bot_settings)
    clock[0] = datetime(2027, 1, 12, 10, 1, tzinfo=ZoneInfo("Europe/Moscow"))

    async def check(db, *_):
        async with db.sessions() as session:
            await service.schedule(session, bot_settings)

    run(bot_settings, check)
    with migration_engine.connect() as conn:
        assert not conn.scalar(
            select(NotificationJob.id).where(NotificationJob.kind == service.DAILY)
        )


def test_disabled_or_changed_photo_policy_does_not_count_verification_tasks(ready, bot_settings):
    from test_photo_verification import sent

    sent(ready)

    async def verify(db, *_):
        async with db.sessions() as session:
            assert (await service.counters(session, settings=bot_settings))["photos"] == 1
            off = bot_settings.model_copy(update={"photo_verification_enabled": False})
            assert (await service.counters(session, settings=off))["photos"] == 0
            changed = bot_settings.model_copy(
                update={"photo_verification_consent_version": "different-policy"}
            )
            assert (await service.counters(session, settings=changed))["photos"] == 0

    run(bot_settings, verify)


def test_restore_day_cannot_resend_a_digest(
    members, clients, migration_engine, bot_settings, clock
):
    from poidem.services.erasure_recovery import mark_restored

    setup(members, clients, migration_engine, bot_settings)
    clock[0] = datetime(2027, 1, 12, 10, 0, tzinfo=ZoneInfo("Europe/Moscow"))

    async def check(db, *_):
        async with db.sessions() as session:
            await mark_restored(session)
            await session.commit()
            await service.schedule(session, bot_settings)
            assert not await session.scalar(
                select(NotificationJob.id).where(NotificationJob.kind == service.DAILY)
            )
            clock[0] += timedelta(days=1)
            await service.schedule(session, bot_settings)
            assert await session.scalar(
                select(NotificationJob.id).where(NotificationJob.kind == service.DAILY)
            )

    run(bot_settings, check)


@pytest.mark.parametrize("state", ["pending", "closed", "resubscribed"])
@pytest.mark.parametrize("reason,expected", [("danger", 1), ("harassment", 0), ("other", 0)])
def test_explicit_danger_is_urgent_and_closed_reports_are_suppressed(
    members, clients, migration_engine, bot_settings, reason, expected, state
):
    staff = staff_member(clients, migration_engine)
    enable(staff)

    async def start(db, bot, handler, worker):
        await handler.process(message(67201, 303))

    run(bot_settings, start)
    _, match = matched(members)
    b, bb = members[1]
    response = report(b, bb, context(match["id"], "chat", "match"), reason_code=reason)
    assert response.status_code == 201, response.text
    with migration_engine.connect() as conn:
        jobs = list(
            conn.scalars(select(NotificationJob.id).where(NotificationJob.kind == service.URGENT))
        )
        assert len(jobs) == expected
    if expected:
        if state == "closed":
            with migration_engine.begin() as conn:
                conn.execute(update(Report).values(state="reviewed"))
        if state == "resubscribed":
            with migration_engine.begin() as conn:
                conn.execute(
                    update(User)
                    .where(User.id == uuid.UUID(staff[1]["user"]["id"]))
                    .values(
                        moderation_notifications_since=service.plans.now() + timedelta(seconds=1)
                    )
                )

        async def send(db, bot, handler, worker):
            async with db.sessions() as session:
                # Other event jobs are irrelevant to the staff transport assertion.
                job = await session.get(NotificationJob, jobs[0])
                from poidem.notification_worker import Lease

                job.state = "leased"
                job.lease_owner = "synthetic"
                job.lease_until = service.plans.now() + timedelta(seconds=90)
                await session.commit()
            await worker.deliver(Lease(jobs[0], "synthetic", uuid.UUID(staff[1]["user"]["id"])))
            assert len(bot.sent) == (1 if state == "pending" else 0)
            if state == "pending":
                assert "Срочное обращение" in bot.sent[0]["text"]
                assert "комментарий" not in bot.sent[0]["text"]

        run(bot_settings, send)


def test_all_counters_ignore_historical_and_private_records(
    ready, clients, migration_engine, bot_settings
):
    from test_photo_verification import sent

    from poidem.db.models import FeedbackAnswer, PhotoVerification, Plan, PublicPlace, Survey
    from poidem.services.meeting_feedback import REVIEW_NOTICE

    photo = sent(ready)
    _, match = matched(ready)
    response = report(*ready[1], context(match["id"], "chat", "match"))
    assert response.status_code == 201
    request_removal(ready[0])
    with migration_engine.begin() as conn:
        survey = conn.scalar(select(Survey.id))
        conn.execute(
            FeedbackAnswer.__table__.insert(),
            [
                {
                    "survey_id": survey,
                    "participant_side": side,
                    "met": True,
                    "rating": 3,
                    "completion_state": "submitted",
                    "review_attention": True,
                    "legacy_private": private,
                    "moderation_consent_version": REVIEW_NOTICE,
                    "moderation_consented_at": service.plans.now(),
                }
                for side, private in [("author", False), ("responder", True)]
            ],
        )
        conn.execute(
            PublicPlace.__table__.insert().values(
                name="Тестовое место",
                address="Тестовая улица 1",
                city="Тестовый город",
                category="cafe",
                dedupe_key=uuid.uuid4().hex,
                search_text="test",
                status="pending",
            )
        )

    async def verify(db, *_):
        async with db.sessions() as session:
            result = await service.counters(session)
            assert {key: result[key] for key in service.LABELS} == {
                key: 0 if key == "cases" else 1 for key in service.LABELS
            }
            assert result["total"] == 6 and result["photos_expiring"] == 1

    run(bot_settings, verify)
    with migration_engine.begin() as conn:
        conn.execute(update(Report).values(state="reviewed"))
        conn.execute(update(Plan).values(publication_status="cancelled"))
        conn.execute(
            update(PhotoVerification)
            .where(PhotoVerification.id == uuid.UUID(photo["id"]))
            .values(expires_at=service.plans.now() - timedelta(seconds=1))
        )

    async def after(db, *_):
        async with db.sessions() as session:
            result = await service.counters(session)
            assert (
                result["reports"]
                == result["places"]
                == result["photos"]
                == result["photos_expiring"]
                == 0
            )
            assert result["total"] == 3

    run(bot_settings, after)


@pytest.mark.parametrize("failure", ["rate_limit", "ambiguous"])
def test_digest_retry_never_duplicates_ambiguous_transport(
    members, clients, migration_engine, bot_settings, clock, failure
):
    from aiogram.exceptions import TelegramRetryAfter
    from aiogram.methods import SendMessage

    setup(members, clients, migration_engine, bot_settings)
    clock[0] = datetime(2027, 1, 12, 10, 0, tzinfo=ZoneInfo("Europe/Moscow"))

    async def check(db, bot, handler, worker):
        async with db.sessions() as session:
            await service.schedule(session, bot_settings)
        bot.errors = (
            [
                TelegramRetryAfter(
                    method=SendMessage(chat_id=303, text="synthetic"), message="rate", retry_after=2
                )
            ]
            if failure == "rate_limit"
            else [OSError("synthetic ambiguous")]
        )
        await worker.run_once()
        clock[0] += timedelta(seconds=3)
        for _ in range(3):
            await worker.run_once()
        assert len(bot.calls) == (2 if failure == "rate_limit" else 1)
        assert len(bot.sent) == (1 if failure == "rate_limit" else 0)

    run(bot_settings, check)


def test_owner_backup_alert_is_deduplicated_without_staff_optin(
    clients, migration_engine, bot_settings
):
    staff_member(clients, migration_engine, "owner")
    operation = uuid.uuid4()

    async def check(db, bot, handler, worker):
        await handler.process(message(67301, 303))
        bot.sent.clear()
        bot.calls.clear()
        async with db.sessions() as session:
            await service.backup_failure(session, operation)
            await service.backup_failure(session, operation)
        for _ in range(3):
            await worker.run_once()
        assert len(bot.sent) == 1 and "Резервная копия не завершена" in bot.sent[0]["text"]

    run(bot_settings, check)
