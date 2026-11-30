"""Одно напоминание о текущей договорённости через прежний outbox."""

from datetime import timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import or_, select, update

from poidem.bot_ui import open_app, text_message
from poidem.db.models import Match, NotificationJob, Plan, User
from poidem.services import notifications, plans, safety

KIND = "pre_meeting_reminder"


async def suppress(session, match_id, *, except_version=None):
    statement = update(NotificationJob).where(
        NotificationJob.kind == KIND,
        NotificationJob.entity_ref["match_id"].astext == str(match_id),
        NotificationJob.state.in_(("pending", "retry", "leased")),
    )
    if except_version is not None:
        statement = statement.where(
            or_(
                NotificationJob.entity_ref["version"].astext.is_(None),
                NotificationJob.entity_ref["version"].astext != str(except_version),
            )
        )
    await session.execute(
        statement.values(
            state="suppressed",
            safe_error_code="meeting_changed",
            lease_owner=None,
            lease_until=None,
        )
    )


async def schedule(session, match):
    # Вызывается под Plan/pair lock при создании мэтча или согласовании переноса.
    await suppress(session, match.id, except_version=match.version)
    due = match.meeting_starts_at - timedelta(hours=3)
    if due < plans.now():
        return
    for user_id in (match.author_id, match.responder_id):
        sent = await session.scalar(
            select(NotificationJob.id)
            .where(
                NotificationJob.kind == KIND,
                NotificationJob.recipient_id == user_id,
                NotificationJob.entity_ref["match_id"].astext == str(match.id),
                or_(
                    NotificationJob.state == "sent",
                    NotificationJob.entity_ref["transport_started"].as_boolean().is_(True),
                ),
            )
            .limit(1)
        )
        if sent:
            continue  # Перенос после отправки не создаёт новую рассылку.
        await notifications.enqueue(
            session,
            KIND,
            user_id,
            {"match_id": str(match.id), "version": match.version},
            f"reminder:{match.id}:{match.version}:{user_id}",
            due_at=due,
        )


async def delivery(session, entry, settings):
    match = await session.get(Match, entry.entity_ref["match_id"])
    if not match or match.version != entry.entity_ref.get("version"):
        return None
    plan = await session.get(Plan, match.plan_id)
    if (
        not plan
        or plan.publication_status == "cancelled"
        or plan.moderation_status not in plans.VISIBLE_MODERATION
        or match.meeting_starts_at <= plans.now()
        or entry.recipient_id not in (match.author_id, match.responder_id)
        or await safety.blocked(session, match.author_id, match.responder_id)
    ):
        return None
    for user_id in (match.author_id, match.responder_id):
        user = await session.get(User, user_id)
        if not user or user.account_status != "active":
            return None
    local = match.meeting_starts_at.astimezone(ZoneInfo(match.meeting_time_zone))
    message = text_message(
        "Напоминание о встрече",
        local.strftime("%d.%m.%Y в %H:%M") + f" ({match.meeting_time_zone})",
        match.meeting_place,
        "Если планы изменились, предупреди другого участника заранее",
    )
    return message, open_app(settings, f"match/{match.id}", "Подробности встречи")
