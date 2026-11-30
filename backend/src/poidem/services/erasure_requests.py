"""Пользовательская заявка → прежние moderation permission/CSRF/context/аудит."""

import hmac
import uuid
from datetime import timedelta

from sqlalchemy import func, select, text

from poidem.api.errors import AppError
from poidem.db.models import (
    AdminAuditLog,
    ErasureEvent,
    ErasureRequest,
    Match,
    Plan,
    Profile,
    User,
)
from poidem.security.session import lock_actor
from poidem.services import admin_permissions, plans

TERMINAL = ("completed", "withdrawn")
LABELS = {
    "requested": "Заявка отправлена",
    "reviewing": "На рассмотрении",
    "clarification": "Требуется уточнение",
    "escalated": "Передана администратору",
    "processing": "Выполняется удаление",
    "completed": "Выполнено",
    "withdrawn": "Заявка отозвана",
}


def token_for(settings, identity):
    if not settings.erasure_journal_key:
        return None
    mac = hmac.new(
        settings.erasure_journal_key.get_secret_value().encode(),
        f"erasure-status:{identity}".encode(),
        "sha256",
    ).hexdigest()
    return f"{identity}.{mac}"


def dto(row, settings=None):
    return {
        "id": row.id,
        "state": row.state,
        "state_label": LABELS[row.state],
        "version": row.version,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
        "reason": row.reason,
        "completed_at": row.completed_at,
        "hold_expires_at": row.hold_expires_at,
        "can_withdraw": row.state not in (*TERMINAL, "processing"),
        "receipt_token": token_for(settings, row.id) if settings else None,
        "contact_route": "settings",
    }


async def transition(session, row, actor_id, state, reason=None):
    row.state, row.reason, row.updated_at = state, reason, plans.now()
    row.version += 1
    session.add(ErasureEvent(request_id=row.id, actor_id=actor_id, state=state, reason=reason))


async def own(session, actor, settings):
    row = await session.scalar(
        select(ErasureRequest)
        .where(ErasureRequest.requester_id == actor.user_id)
        .order_by(ErasureRequest.created_at.desc(), ErasureRequest.id.desc())
        .limit(1)
    )
    return {"request": dto(row, settings) if row else None}


async def create(session, actor, settings):
    await lock_actor(session, actor, active=False)
    row = await session.scalar(
        select(ErasureRequest).where(
            ErasureRequest.requester_id == actor.user_id,
            ErasureRequest.state.not_in(TERMINAL),
        )
    )
    if not row:
        row = ErasureRequest(requester_id=actor.user_id)
        session.add(row)
        await session.flush()
        session.add(ErasureEvent(request_id=row.id, actor_id=actor.user_id, state="requested"))
    await session.commit()
    return {"request": dto(row, settings)}


async def own_action(session, actor, identity, payload, settings):
    await lock_actor(session, actor, active=False)
    row = await session.scalar(
        select(ErasureRequest)
        .where(
            ErasureRequest.id == identity,
            ErasureRequest.requester_id == actor.user_id,
        )
        .with_for_update()
    )
    if not row:
        raise AppError(404, "ERASURE_NOT_FOUND", "Заявка не найдена")
    if row.state == "withdrawn" and payload.action == "withdraw":
        return {"request": dto(row, settings)}
    if row.version != payload.expected_version or row.state in (*TERMINAL, "processing"):
        raise AppError(409, "ERASURE_CHANGED", "Состояние заявки изменилось — обнови данные")
    if payload.action == "reply" and len(payload.reason) < 3:
        raise AppError(422, "ERASURE_REPLY_REQUIRED", "Напиши ответ на уточнение")
    if settings.erasure_journal_root:
        # Зафиксированное исполнение нельзя отменить даже после ошибки commit.
        import anyio

        from poidem.services.erasure_journal import read

        _, receipts = await anyio.to_thread.run_sync(lambda: read(settings))
        if any(item["request_id"] == str(row.id) for item in receipts):
            raise AppError(409, "ERASURE_STARTED", "Исполнение удаления уже началось")
    await transition(
        session,
        row,
        actor.user_id,
        "withdrawn"
        if payload.action == "withdraw"
        else "requested"
        if row.state == "clarification"
        else row.state,
        payload.reason or None,
    )
    await session.commit()
    return {"request": dto(row, settings)}


async def receipt(session, token, settings):
    try:
        identity = uuid.UUID(token.split(".")[0])
        expected = token_for(settings, identity)
        if not expected or not hmac.compare_digest(expected.encode(), token.encode()):
            raise ValueError
    except (ValueError, TypeError):
        raise AppError(404, "ERASURE_NOT_FOUND", "Статус недоступен") from None
    row = await session.get(ErasureRequest, identity)
    if not row or row.completed_at and row.completed_at + timedelta(days=14) <= plans.now():
        raise AppError(404, "ERASURE_NOT_FOUND", "Статус недоступен")
    return {"request": dto(row)}


async def listing(session, actor, state, offset, limit, request_id):
    await admin_permissions.require(session, actor, "moderation")
    query = (
        select(ErasureRequest, Profile.name, User.erased_at)
        .join(User, User.id == ErasureRequest.requester_id)
        .outerjoin(Profile, Profile.user_id == ErasureRequest.requester_id)
    )
    if state:
        query = query.where(ErasureRequest.state == state)
    total = await session.scalar(select(func.count()).select_from(query.subquery()))
    rows = (
        await session.execute(
            query.order_by(ErasureRequest.created_at, ErasureRequest.id).offset(offset).limit(limit)
        )
    ).all()
    session.add(
        AdminAuditLog(
            actor_id=actor.user_id,
            action="erasure_list",
            target_ref="erasure:requests",
            reason_code="erasure_read",
            request_id=request_id,
        )
    )
    await session.commit()
    return {
        "items": [
            dto(r)
            | {
                "user_id": r.requester_id,
                "name": name or ("Удалённый пользователь" if erased else "Пользователь без анкеты"),
            }
            for r, name, erased in rows
        ],
        "total": total,
        "next_offset": offset + limit if offset + limit < total else None,
    }


async def detail(session, actor, identity, request_id, settings):
    await admin_permissions.require(session, actor, "moderation")
    row = await session.get(ErasureRequest, identity)
    if not row:
        raise AppError(404, "ERASURE_NOT_FOUND", "Заявка не найдена")
    user = await session.get(User, row.requester_id)
    profile = await session.get(Profile, row.requester_id)
    from poidem.services.profiles import deletion_obstacles

    # Только категории/число связей, никаких свободных фото или переписок.
    obstacles = await deletion_obstacles(session, user, [])
    future = await session.scalar(
        select(func.count())
        .select_from(Match)
        .join(Plan, Plan.id == Match.plan_id)
        .where(
            (Match.author_id == user.id) | (Match.responder_id == user.id),
            Match.meeting_starts_at > plans.now(),
            Plan.publication_status != "cancelled",
        )
    )
    history = (
        await session.scalars(
            select(ErasureEvent)
            .where(ErasureEvent.request_id == row.id)
            .order_by(ErasureEvent.created_at, ErasureEvent.id)
        )
    ).all()
    session.add(
        AdminAuditLog(
            actor_id=actor.user_id,
            action="erasure_detail",
            target_ref=f"user:{user.id}:erasure:{row.id}",
            reason_code="erasure_read",
            request_id=request_id,
        )
    )
    await session.commit()
    return dto(row) | {
        "user_id": user.id,
        "name": profile.name
        if profile
        else ("Удалённый пользователь" if user.erased_at else "Пользователь без анкеты"),
        "erased": user.erased_at is not None,
        "future_meetings": future,
        "related_records": obstacles,
        "owner_protected": user.role_code == "owner",
        "retained_profile_available": bool(row.hold_key and row.hold_expires_at > plans.now()),
        "history": [
            {"state": e.state, "actor_id": e.actor_id, "at": e.created_at, "reason": e.reason}
            for e in history
        ],
        "preview": {
            "delete": [
                "Анкета и публичные фото",
                "Проверочные селфи и согласия",
                "Telegram-привязка и сессии",
                "Сообщения и отзывы удаляемого участника",
            ],
            "retain": [
                "Собственные сообщения другого участника",
                "Обезличенные факты событий",
                "Закрытая карточка анкеты на 14 дней",
                "Обычные резервные копии до 14 дней",
            ],
        },
    }


async def decision(session, actor, identity, payload, request_id, settings, database):
    await admin_permissions.team_lock(session)
    await admin_permissions.require(session, actor, "moderation")
    # Общий порядок с собственной заявкой: user → request. Не request → user.
    first = await session.get(ErasureRequest, identity)
    if not first:
        raise AppError(404, "ERASURE_NOT_FOUND", "Заявка не найдена")
    initial_user = await session.get(User, first.requester_id)
    if initial_user.telegram_user_id is not None:
        await session.execute(
            text("SELECT pg_advisory_xact_lock(:key)"), {"key": initial_user.telegram_user_id}
        )
    staff = await admin_permissions.require(session, actor, "moderation", write=True)
    target = await session.scalar(
        select(User).where(User.id == first.requester_id).with_for_update(key_share=True)
    )
    row = await session.scalar(
        select(ErasureRequest)
        .where(ErasureRequest.id == identity)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if row.state == "completed" and payload.action == "execute":
        return await detail(session, actor, identity, request_id, settings)
    if row.version != payload.expected_version or row.state in TERMINAL:
        raise AppError(409, "ERASURE_CHANGED", "Состояние заявки изменилось — обнови данные")
    if payload.action == "execute":
        if payload.confirm_user_id != target.id:
            raise AppError(422, "ERASURE_CONFIRMATION", "Подтверди выбранный аккаунт")
        if target.role_code == "owner":
            raise AppError(
                409, "OWNER_ACCOUNT", "Владелец должен передать права и отозвать свою роль"
            )
        if row.state == "clarification":
            raise AppError(409, "ERASURE_CLARIFICATION", "Сначала получи ответ на уточнение")
        if row.state == "escalated" and staff.role_code not in ("owner", "admin"):
            raise AppError(403, "ADMIN_REQUIRED", "Переданную заявку исполняет администратор")
        from poidem.services.erasure_execution import execute

        await execute(session, actor, row, target, settings, database, request_id)
    else:
        if row.state == "processing":
            raise AppError(409, "ERASURE_STARTED", "Исполнение удаления уже началось")
        state = {"review": "reviewing", "clarify": "clarification", "escalate": "escalated"}[
            payload.action
        ]
        row.assigned_to = actor.user_id
        await transition(session, row, actor.user_id, state, payload.reason or None)
        session.add(
            AdminAuditLog(
                actor_id=actor.user_id,
                action="erasure_" + payload.action,
                target_ref=f"user:{target.id}:erasure:{row.id}",
                reason_code="erasure_workflow",
                request_id=request_id,
                object_version=row.version,
                new_status=state,
            )
        )
        await session.commit()
    if actor.user_id == target.id and target.erased_at is not None:
        return dto(row)
    return await detail(session, actor, identity, request_id, settings)
