"""Staff-only aggregates and the existing durable outbox; no personal content."""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import Text, cast, false, func, literal, select
from sqlalchemy.dialects.postgresql import JSONB, insert

from poidem.api.errors import AppError
from poidem.bot_ui import open_app, text_message
from poidem.db.models import (
    AdminAuditLog,
    AnalyticsEvent,
    BotBinding,
    ErasureRequest,
    FeedbackAnswer,
    ModerationCase,
    Photo,
    PhotoVerification,
    Plan,
    Profile,
    PublicPlace,
    Report,
    User,
    UserRestriction,
)
from poidem.services import admin_permissions, archive, feedback_moderation, notifications, plans

DAILY = "moderation_daily"
URGENT = "moderation_urgent"
KINDS = (DAILY, URGENT)
ZONE = ZoneInfo("Europe/Moscow")
LABELS = {
    "photos": "Проверка фото",
    "places": "Проверка мест",
    "catalogue": "Каталог мест",
    "reports": "Жалобы",
    "reviews": "Отзывы требуют внимания",
    "erasures": "Удаление аккаунтов",
    "cases": "Повторный разбор и исправления",
}


def eligible():
    from poidem.services.restrictions import blocked_expression

    return (
        User.account_status == "active",
        ~blocked_expression(User.id),
        User.role_code.in_(("moderator", "admin", "owner")),
        User.moderation_notifications_enabled.is_(True),
        BotBinding.access_state == "allowed",
        BotBinding.notifications_enabled.is_(True),
    )


def queue_queries(at, settings=None):
    photo = (
        select(PhotoVerification.id)
        .join(Profile, Profile.user_id == PhotoVerification.user_id)
        .join(Photo, Photo.id == Profile.photo_id)
        .where(
            PhotoVerification.state == "pending",
            PhotoVerification.expires_at > at,
            PhotoVerification.consent_revoked_at.is_(None),
            PhotoVerification.submitted_at.is_not(None),
            PhotoVerification.primary_key.is_not(None),
            PhotoVerification.selfie_key.is_not(None),
            Profile.photo_id == PhotoVerification.photo_id,
            Profile.photo_revision == PhotoVerification.photo_revision,
            Photo.content_version == PhotoVerification.photo_content_version,
        )
    )
    if settings is not None:
        from poidem.services.photo_verification import enabled

        if not enabled(settings):
            photo = photo.where(false())
        photo = photo.where(
            PhotoVerification.consent_version == settings.photo_verification_consent_version
        )
    queries = {
        "cases": select(func.concat(ModerationCase.id, ":", ModerationCase.version))
        .join(UserRestriction, UserRestriction.case_id == ModerationCase.id)
        .where(
            ModerationCase.source.in_(("moderator", "legacy_review")),
            UserRestriction.review_requested.is_(True),
        ),
        "photos": photo,
        "places": select(func.concat(Plan.id, ":", Plan.place_revision))
        .join(Profile, Profile.user_id == Plan.author_id)
        .where(
            Plan.publication_status.in_(("published", "closed")),
            Plan.place_check_status == "pending",
            ~archive.archived(at),
        ),
        "catalogue": select(func.concat(PublicPlace.id, ":", PublicPlace.version)).where(
            PublicPlace.status == "pending"
        ),
        "reports": select(Report.id).where(Report.state == "pending"),
        "reviews": select(
            func.concat(FeedbackAnswer.survey_id, ":", FeedbackAnswer.participant_side)
        ).where(*feedback_moderation.access(), FeedbackAnswer.review_attention.is_(True)),
        "erasures": select(ErasureRequest.id).where(
            ErasureRequest.state.in_(("requested", "reviewing", "escalated", "processing"))
        ),
    }
    soon = photo.where(PhotoVerification.expires_at <= at + timedelta(hours=24))
    queries["photos_expiring"] = soon
    return queries


async def counters(session, *, settings=None, capture=False, snapshot=None):
    queries = queue_queries(plans.now(), settings)
    if snapshot is not None:
        queries = {
            key: query.where(cast(query.selected_columns[0], Text).in_(snapshot.get(key, [])))
            for key, query in queries.items()
        }
    # One SQL statement: every counter uses the same PostgreSQL snapshot.
    columns = []
    for key, query in queries.items():
        source = query.subquery()
        aggregate = (
            func.coalesce(func.jsonb_agg(cast(list(source.c)[0], Text)), literal([], type_=JSONB))
            if capture
            else func.count()
        )
        columns.append(select(aggregate).select_from(source).scalar_subquery().label(key))
    result = dict((await session.execute(select(*columns))).mappings().one())
    if capture:
        return result
    result["total"] = sum(result[key] for key in LABELS)
    return result


async def preference(session, actor):
    user = await admin_permissions.require(session, actor, "moderation")
    binding = await session.scalar(select(BotBinding).where(BotBinding.user_id == user.id))
    return {
        "enabled": user.moderation_notifications_enabled,
        "version": user.version,
        "bot_ready": bool(binding and binding.access_state == "allowed"),
        "bot_notifications_enabled": bool(binding and binding.notifications_enabled),
    }


async def set_preference(session, actor, payload, request_id):
    await admin_permissions.team_lock(session)
    user = await admin_permissions.require(session, actor, "moderation", write=True)
    if user.moderation_notifications_enabled != payload.enabled:
        if user.version != payload.expected_version:
            raise AppError(409, "VERSION_CONFLICT", "Настройки изменились — обнови страницу")
        user.moderation_notifications_enabled = payload.enabled
        user.moderation_notifications_since = plans.now() if payload.enabled else None
        user.version += 1
        session.add(
            AdminAuditLog(
                actor_id=user.id,
                action="moderation_subscription",
                reason_code="self_subscription",
                target_ref=f"user:{user.id}",
                new_status="enabled" if payload.enabled else "disabled",
                request_id=request_id,
            )
        )
        await session.commit()
    return await preference(session, actor)


async def schedule(session, settings):
    if not settings.notifications_enabled:
        return
    at = plans.now()
    local = at.astimezone(ZONE)
    # A restored DB cannot prove whether today's digest was sent after its snapshot.
    # Resume tomorrow instead of risking a duplicate after rollback.
    from poidem.services.erasure_recovery import RESTORE_KEY

    restored = await session.scalar(
        select(AnalyticsEvent).where(AnalyticsEvent.event_key == RESTORE_KEY)
    )
    if restored and restored.allowed_dimensions.get("restored_at"):
        day = (
            datetime.fromisoformat(restored.allowed_dimensions["restored_at"])
            .astimezone(ZONE)
            .date()
        )
        if local.date() <= day:
            return
    # The existing 30s worker gets one morning minute. Unknown late state is skipped.
    if local.hour != 10 or local.minute != 0:
        return
    marker = await session.scalar(
        insert(AnalyticsEvent)
        .values(
            event_key=f"moderation-morning:{local.date()}",
            event_type="moderation_morning_check",
            occurred_at=at,
            allowed_dimensions={"day": local.date().isoformat(), "policy": "morning-only-v1"},
        )
        .on_conflict_do_nothing(index_elements=[AnalyticsEvent.event_key])
        .returning(AnalyticsEvent.id)
    )
    if not marker:
        return
    snapshot = await counters(session, settings=settings, capture=True)
    # Persist the morning check even with no tasks/recipients: no midday catch-up.
    if not any(snapshot[key] for key in LABELS):
        await session.commit()
        return
    recipients = (
        await session.scalars(
            select(User).join(BotBinding, BotBinding.user_id == User.id).where(*eligible())
        )
    ).all()
    for user in recipients:
        await notifications.enqueue(
            session,
            DAILY,
            user.id,
            {"day": local.date().isoformat(), "snapshot": snapshot},
            f"moderation-daily:{local.date()}:{user.id}",
        )
    await session.commit()


async def urgent(session, report):
    # Called in the same transaction as a new explicit danger report.
    if report.reason_code != "danger":
        return
    recipients = await session.scalars(
        select(User.id)
        .join(BotBinding, BotBinding.user_id == User.id)
        .where(*eligible(), User.moderation_notifications_since <= report.created_at)
    )
    for identity in recipients:
        await notifications.enqueue(
            session,
            URGENT,
            identity,
            {"report_id": str(report.id)},
            f"moderation-urgent:{report.id}:{identity}",
        )


async def delivery(session, entry, settings):
    if entry.entity_ref.get("transport_started"):
        return None, "telegram_ambiguous"
    if entry.kind == "backup_failure":
        owner = await session.scalar(
            select(User.id).where(
                User.id == entry.recipient_id,
                User.account_status == "active",
                User.role_code == "owner",
            )
        )
        if not owner:
            return None, "moderation_access_revoked"
        return (
            text_message(
                "Резервная копия не завершена",
                "Проверь состояние резервирования и внешнего хранилища",
            ),
            open_app(settings, "admin?section=system", "Открыть админку"),
        ), None
    active = await session.scalar(
        select(User)
        .join(BotBinding, BotBinding.user_id == User.id)
        .where(User.id == entry.recipient_id, *eligible())
    )
    if not active:
        return None, "moderation_access_revoked"
    if entry.kind == DAILY:
        local = plans.now().astimezone(ZONE)
        if entry.entity_ref.get("day") != local.date().isoformat() or local.hour < 10:
            return None, "moderation_digest_obsolete"
        snapshot = entry.entity_ref.get("snapshot")
        if not isinstance(snapshot, dict):
            return None, "moderation_digest_obsolete"
        values = await counters(session, settings=settings, snapshot=snapshot)
        if not values["total"]:
            return None, "moderation_queue_empty"
        rows = [f"{label}: {values[key]}" for key, label in LABELS.items() if values[key]]
        if values["photos_expiring"]:
            rows.append(
                f"Срок материалов фото истекает в течение суток: {values['photos_expiring']}"
            )
        message = text_message("Задачи модерации", "\n".join(rows), f"Всего: {values['total']}")
    else:
        report = await session.get(Report, entry.entity_ref.get("report_id"))
        if not report or report.state != "pending" or report.reason_code != "danger":
            return None, "moderation_task_closed"
        if (
            not active.moderation_notifications_since
            or report.created_at < active.moderation_notifications_since
        ):
            return None, "moderation_access_revoked"
        message = text_message(
            "Срочное обращение",
            "Новая жалоба категории «Опасное поведение»",
            "Требуется проверка сотрудником",
        )
    return (message, open_app(settings, "admin?section=moderation", "Открыть админку")), None


async def backup_failure(session, operation):
    owners = await session.scalars(
        select(User.id).where(User.role_code == "owner", User.account_status == "active")
    )
    for identity in owners:
        await notifications.enqueue(
            session,
            "backup_failure",
            identity,
            {"operation": str(operation)},
            f"backup-failure:{operation}:{identity}",
        )
    await session.commit()
