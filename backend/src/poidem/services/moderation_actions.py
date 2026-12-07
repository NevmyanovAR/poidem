"""D81: existing cases, independent restrictions, contextual access and one outbox."""

import hashlib

from sqlalchemy import select

from poidem.api.errors import AppError
from poidem.db.models import (
    AdminAuditLog,
    ModerationCase,
    ModerationDecision,
    NotificationJob,
    PhotoVerification,
    Plan,
    Profile,
    User,
    UserRestriction,
)
from poidem.services import (
    admin_permissions,
    notifications,
    photo_verification,
    plans,
    restrictions,
)

ACTIONS = {
    "legacy_review": "Повторный разбор прежней блокировки",
    "legacy_lift": "Прежняя блокировка аккаунта снята",
    "warning": "Предупреждение",
    "require_profile": "Нужно исправить анкету",
    "require_photo": "Нужно заменить и подтвердить фото",
    "temporary_block": "Временная блокировка",
    "permanent_block": "Бессрочная блокировка",
    "hide_plan": "План скрыт",
}


def missing():
    return AppError(404, "MODERATION_OBJECT_UNAVAILABLE", "Участник или дело недоступны")


def conflict():
    return AppError(
        409, "MODERATION_VERSION_CONFLICT", "Данные изменились. Обнови карточку перед решением"
    )


async def authorize(session, actor, target, action):
    staff = await admin_permissions.require(session, actor, "moderation")
    if target.id == actor.user_id:
        raise AppError(
            403,
            "MODERATION_SELF_ACTION",
            "Свой аккаунт должен рассмотреть другой уполномоченный сотрудник",
        )
    if target.role_code != "user" and staff.role_code != "owner":
        raise AppError(
            403,
            "MODERATION_STAFF_OWNER_ONLY",
            "Решения в отношении сотрудников доступны только владельцу",
        )
    if action in ("permanent_block", "legacy_lift", "legacy_review") and staff.role_code not in (
        "admin",
        "owner",
    ):
        raise AppError(
            403,
            "MODERATION_PERMANENT_FORBIDDEN",
            "Бессрочная блокировка доступна администратору или владельцу",
        )
    if target.role_code == "owner" and action not in ("warning", "lift", "reverse"):
        owners = list(
            (
                await session.scalars(
                    select(User.id).where(
                        User.role_code == "owner", User.account_status == "active"
                    )
                )
            ).all()
        )
        capable = [
            identity for identity in owners if not await restrictions.blocked(session, identity)
        ]
        if target.id in capable and len(capable) <= 1:
            raise AppError(409, "LAST_OWNER", "Нельзя ограничить последнего активного владельца")
    return staff


async def target_user(session, identity, *, lock=False):
    query = select(User).where(User.id == identity, User.erased_at.is_(None))
    if lock:
        query = query.with_for_update(key_share=True).execution_options(populate_existing=True)
    target = await session.scalar(query)
    if not target:
        raise missing()
    return target


async def replay(session, actor, payload, scope):
    fingerprint = hashlib.sha256((scope + payload.model_dump_json()).encode()).hexdigest()
    previous = await session.scalar(
        select(ModerationDecision).where(
            ModerationDecision.actor_id == actor.user_id,
            ModerationDecision.command_id == payload.command_id,
        )
    )
    if previous and previous.request_fingerprint != fingerprint:
        raise AppError(
            409, "MODERATION_COMMAND_REUSED", "Команда повтора относится к другому решению"
        )
    return previous, fingerprint


async def record(
    session,
    actor,
    case,
    row,
    action,
    reason,
    note,
    request_id,
    *,
    command=None,
    fingerprint=None,
    profile_field=None,
):
    case.version += 1
    row.version += 1
    session.add(
        ModerationDecision(
            case_id=case.id,
            actor_id=actor.user_id,
            step_key="direct_moderation",
            action=action,
            reason=reason,
            internal_note=note or None,
            object_version=case.version,
            command_id=command,
            request_fingerprint=fingerprint,
        )
    )
    session.add(
        AdminAuditLog(
            actor_id=actor.user_id,
            action="moderation." + action,
            target_ref=f"case:{case.id}",
            object_version=case.version,
            reason_code="D81-decision",
            request_id=request_id,
            context_data={"profile_field": profile_field} if profile_field else {},
        )
    )
    await session.flush()
    if action not in ("request_review", "submit_correction"):
        await notifications.enqueue(
            session,
            "own_moderation_decision",
            row.user_id,
            {"case_id": str(case.id), "version": case.version},
            f"moderation:{case.id}:{case.version}",
        )


async def impose(session, actor, identity, payload, settings, request_id):
    await restrictions.access_lock(session, exclusive=True)
    await admin_permissions.team_lock(session)
    await admin_permissions.require(session, actor, "moderation")
    target = await target_user(session, identity, lock=True)
    await authorize(session, actor, target, payload.action)
    if payload.confirm_user_id != identity:
        raise AppError(422, "MODERATION_CONFIRM_TARGET", "Подтверди выбранного участника")
    previous, fingerprint = await replay(session, actor, payload, f"impose:{identity}:")
    if previous:
        return await detail(session, actor, previous.case_id)
    if target.version != payload.expected_version:
        raise conflict()
    at = plans.now()
    if payload.action == "temporary_block":
        if not payload.expires_at or payload.expires_at <= at:
            raise AppError(
                422, "MODERATION_EXPIRY_REQUIRED", "Укажи будущие дату и время окончания блокировки"
            )
    elif payload.expires_at is not None:
        raise AppError(
            422, "MODERATION_EXPIRY_INVALID", "Срок задаётся только для временной блокировки"
        )
    profile = await session.get(Profile, identity)
    if (profile.version if profile else None) != payload.profile_version:
        raise conflict()
    if payload.action == "legacy_lift" and await session.scalar(
        select(UserRestriction.id)
        .where(
            UserRestriction.user_id == identity,
            UserRestriction.action_code == "legacy_review",
            UserRestriction.review_requested,
        )
        .limit(1)
    ):
        raise AppError(
            409,
            "MODERATION_REVIEW_EXISTS",
            "Есть запрос повторного разбора. Прими решение в его карточке",
        )
    if payload.action in ("require_profile", "require_photo") and not profile:
        raise AppError(409, "PROFILE_REQUIRED", "Участник ещё не сохранил анкету")
    if payload.action == "require_photo":
        photo_verification.require_enabled(settings)
    plan = None
    if payload.action == "hide_plan":
        plan = await session.scalar(
            select(Plan).where(Plan.id == payload.plan_id).with_for_update()
        )
        if not plan or plan.author_id != identity:
            raise missing()
        if plan.version != payload.plan_version or plan.publication_status not in (
            "published",
            "closed",
        ):
            raise conflict()
    elif payload.plan_id or payload.plan_version:
        raise AppError(422, "MODERATION_PLAN_CONTEXT_INVALID", "Для этой меры выбери участника")
    case = ModerationCase(
        target_user_id=None if plan else identity,
        plan_id=plan.id if plan else None,
        object_version=plan.version if plan else target.version,
        workflow_version="D81-direct",
        source="moderator",
        state="approved" if payload.action == "warning" else "blocked",
        version=1,
    )
    session.add(case)
    await session.flush()
    row = UserRestriction(
        user_id=identity,
        imposed_by=actor.user_id,
        reason=payload.reason,
        kind="administrative",
        action_code=payload.action,
        case_id=case.id,
        imposed_at=at,
        expires_at=payload.expires_at,
        version=1,
        baseline_profile_version=profile.version if profile else None,
        baseline_photo_id=profile.photo_id if profile else None,
        baseline_photo_revision=profile.photo_revision if profile else None,
    )
    session.add(row)
    if payload.action == "legacy_lift":
        if target.account_status != "blocked":
            raise AppError(409, "MODERATION_LEGACY_NOT_BLOCKED", "Прежняя блокировка уже снята")
        target.account_status = "active"
        row.lifted_at, row.lifted_by, case.state = at, actor.user_id, "approved"
    target.version += 1
    await record(
        session,
        actor,
        case,
        row,
        payload.action,
        payload.reason,
        payload.internal_note,
        request_id,
        command=payload.command_id,
        fingerprint=fingerprint,
        profile_field=payload.profile_field,
    )
    await session.commit()
    return await detail(session, actor, case.id)


async def stage(session, row):
    if row.lifted_at:
        return "Решение отменено или ограничение снято", "Готово"
    if row.expires_at and row.expires_at <= plans.now():
        return "Срок ограничения закончился", "Готово"
    if row.review_requested and row.submitted_profile_version is None:
        return "Запрошен повторный разбор", "Модератор"
    profile = await session.get(Profile, row.user_id)
    if row.action_code == "require_photo" and profile:
        if (
            profile.photo_revision <= (row.baseline_photo_revision or 0)
            or profile.photo_id == row.baseline_photo_id
        ):
            return "Нужно заменить фото", "Ты"
        pending = await session.scalar(
            select(PhotoVerification.id).where(
                PhotoVerification.user_id == row.user_id,
                PhotoVerification.photo_id == profile.photo_id,
                PhotoVerification.photo_revision == profile.photo_revision,
                PhotoVerification.state == "pending",
                PhotoVerification.submitted_at.is_not(None),
                PhotoVerification.expires_at > photo_verification.now(),
            )
        )
        return (
            ("Отправлено на проверку", "Модератор")
            if pending
            else ("Новое фото сохранено — отправь на проверку", "Ты")
        )
    if row.action_code == "require_profile" and profile:
        if profile.version <= (row.baseline_profile_version or 0):
            return "Нужно исправить анкету", "Ты"
        if row.review_requested and row.submitted_profile_version == profile.version:
            return "Исправления отправлены на проверку", "Модератор"
        return "Исправления сохранены — отправь на проверку", "Ты"
    if row.review_requested:
        return "Запрошен повторный разбор", "Модератор"
    return ACTIONS.get(
        row.action_code, "Действия ограничены"
    ), "Модератор" if row.action_code != "warning" else "Готово"


async def ui_stage(session, row, latest):
    """Presentation only; restrictions and command authorization remain authoritative."""
    if row.lifted_at:
        return "cancelled" if latest and latest.action == "reverse" else "completed"
    if row.expires_at and row.expires_at <= plans.now():
        return "expired"
    if row.review_requested and row.submitted_profile_version is None:
        return "review_pending"
    profile = await session.get(Profile, row.user_id)
    if row.action_code == "require_profile" and profile:
        if profile.version <= (row.baseline_profile_version or 0):
            return "profile_edit"
        if row.review_requested and row.submitted_profile_version == profile.version:
            return "correction_pending"
        return "profile_saved"
    if row.action_code == "require_photo" and profile:
        if (
            profile.photo_revision <= (row.baseline_photo_revision or 0)
            or profile.photo_id == row.baseline_photo_id
        ):
            return "photo_replace"
        pending = await session.scalar(
            select(PhotoVerification.id).where(
                PhotoVerification.user_id == row.user_id,
                PhotoVerification.photo_id == profile.photo_id,
                PhotoVerification.photo_revision == profile.photo_revision,
                PhotoVerification.state == "pending",
                PhotoVerification.submitted_at.is_not(None),
                PhotoVerification.expires_at > photo_verification.now(),
            )
        )
        return "photo_pending" if pending else "photo_verify"
    return "review_pending" if row.review_requested else row.action_code


async def projection(session, row, case, *, staff=False):
    progress, next_actor = await stage(session, row)
    profile = await session.get(Profile, row.user_id)
    history = list(
        (
            await session.scalars(
                select(ModerationDecision)
                .where(ModerationDecision.case_id == case.id)
                .order_by(ModerationDecision.decided_at, ModerationDecision.id)
            )
        ).all()
    )
    if row.lifted_at and history:
        latest = max(history, key=lambda event: event.object_version)
        progress = {
            "photo_correction_approved": "Фото подтверждено, требование выполнено",
            "approve_correction": "Исправления анкеты приняты",
            "reverse": "Ошибочное решение отменено",
            "legacy_lift": "Прежняя блокировка снята",
        }.get(latest.action, "Ограничение снято")
        next_actor = "Готово"
    latest = max(history, key=lambda event: event.object_version) if history else None
    plan = await session.get(Plan, case.plan_id) if case.plan_id else None
    field = await session.scalar(
        select(AdminAuditLog.context_data["profile_field"].astext)
        .where(
            AdminAuditLog.target_ref == f"case:{case.id}",
            AdminAuditLog.action == "moderation.require_profile",
        )
        .order_by(AdminAuditLog.occurred_at, AdminAuditLog.id)
        .limit(1)
    )
    if field not in {"name", "bio", "age", "gender_code", "preference_code", "interest_ids"}:
        field = None
    result = {
        "ui_state": await ui_stage(session, row, latest),
        "profile_field": field,
        "can_request_review": not row.lifted_at
        and not row.review_requested
        and (not row.expires_at or row.expires_at > plans.now()),
        "can_submit_correction": bool(
            row.action_code == "require_profile"
            and profile
            and profile.version > (row.baseline_profile_version or 0)
            and (not row.review_requested or row.submitted_profile_version != profile.version)
            and not row.lifted_at
        ),
        "id": str(row.id),
        "case_id": str(case.id),
        "action": row.action_code,
        "label": ACTIONS.get(row.action_code, "Ограничение"),
        "reason": row.reason,
        "created_at": row.imposed_at,
        "expires_at": row.expires_at,
        "version": row.version,
        "case_version": case.version,
        "lifted": bool(row.lifted_at),
        "active": not row.lifted_at and (not row.expires_at or row.expires_at > plans.now()),
        "progress": progress,
        "next_actor": next_actor,
        "review_requested": row.review_requested,
        "plan_id": str(case.plan_id) if case.plan_id else None,
        "plan_title": plan.title if plan else None,
        "history": [
            {
                "action": event.action,
                "reason": event.reason,
                "at": event.decided_at,
                **({"internal_note": event.internal_note} if staff else {}),
            }
            for event in history
        ],
    }
    if staff:
        jobs = (
            await session.scalars(
                select(NotificationJob)
                .where(
                    NotificationJob.kind == "own_moderation_decision",
                    NotificationJob.entity_ref["case_id"].astext == str(case.id),
                )
                .order_by(NotificationJob.created_at.desc())
            )
        ).all()
        result["delivery"] = [
            {"state": job.state, "reason": job.safe_error_code, "sent_at": job.sent_at}
            for job in jobs
        ]
    return result


async def own(session, actor):
    user = await session.get(User, actor.user_id)
    rows = (
        await session.execute(
            select(UserRestriction, ModerationCase)
            .join(ModerationCase, ModerationCase.id == UserRestriction.case_id)
            .where(
                UserRestriction.user_id == actor.user_id,
                ModerationCase.source.in_(("moderator", "legacy_review")),
            )
            .order_by(UserRestriction.imposed_at.desc(), UserRestriction.id)
        )
    ).all()
    return {
        "restricted": bool(user and user.account_status == "blocked")
        or await restrictions.blocked(session, actor.user_id),
        "legacy_account_restricted": bool(user and user.account_status == "blocked"),
        "user_version": user.version,
        "items": [await projection(session, row, case) for row, case in rows],
    }


async def detail(session, actor, identity):
    staff = await admin_permissions.require(session, actor, "moderation")
    case = await session.get(ModerationCase, identity)
    row = await session.scalar(select(UserRestriction).where(UserRestriction.case_id == identity))
    if not case or not row or case.source not in ("moderator", "legacy_review"):
        raise missing()
    target = await target_user(session, row.user_id)
    profile = await session.get(Profile, target.id)
    result = await projection(session, row, case, staff=True)
    result.update(
        user_id=str(target.id),
        user_version=target.version,
        name=profile.name if profile else "Без анкеты",
        profile_version=profile.version if profile else None,
        source=ACTIONS["legacy_review"]
        if case.source == "legacy_review"
        else "Проверка по инициативе модератора",
    )
    permitted = (
        target.id != actor.user_id
        and (target.role_code == "user" or staff.role_code == "owner")
        and (
            row.action_code not in ("permanent_block", "legacy_review")
            or staff.role_code in ("admin", "owner")
        )
    )
    result["allowed_resolutions"] = (
        (
            ["reverse"]
            + (["lift"] if row.action_code != "require_photo" and not row.lifted_at else [])
            + (
                ["approve_correction"]
                if row.action_code == "require_profile"
                and row.review_requested
                and profile
                and profile.version == row.submitted_profile_version
                else []
            )
        )
        if permitted
        else []
    )
    result["resolution_unavailable_reason"] = (
        None if permitted else "Это решение должен рассмотреть другой уполномоченный сотрудник"
    )
    return result


async def resolve(session, actor, identity, payload, request_id, *, own_request=False):
    await restrictions.access_lock(session, exclusive=not own_request)
    if not own_request:
        await admin_permissions.team_lock(session)
        await admin_permissions.require(session, actor, "moderation")
    row = await session.scalar(
        select(UserRestriction).where(UserRestriction.id == identity).with_for_update()
    )
    if not row or not row.case_id or row.action_code is None:
        raise missing()
    case = await session.scalar(
        select(ModerationCase).where(ModerationCase.id == row.case_id).with_for_update()
    )
    target = await target_user(session, row.user_id, lock=True)
    if own_request:
        if row.user_id != actor.user_id or payload.action not in (
            "request_review",
            "submit_correction",
        ):
            raise missing()
    else:
        if payload.action not in ("lift", "reverse", "approve_correction"):
            raise AppError(422, "MODERATION_ACTION_INVALID", "Выбери доступное решение")
        await authorize(session, actor, target, row.action_code)
    previous, fingerprint = await replay(session, actor, payload, f"resolve:{identity}:")
    if previous:
        return await own(session, actor) if own_request else await detail(session, actor, case.id)
    if row.version != payload.expected_version or (
        row.lifted_at and payload.action not in ("request_review", "reverse")
    ):
        raise conflict()
    profile = await session.get(Profile, row.user_id)
    if own_request:
        if row.review_requested and not (
            payload.action == "submit_correction"
            and profile
            and row.submitted_profile_version != profile.version
        ):
            raise AppError(409, "MODERATION_REVIEW_PENDING", "Запрос уже ожидает разбора")
        if payload.internal_note:
            raise AppError(
                422,
                "MODERATION_PRIVATE_NOTE_FORBIDDEN",
                "Передай только сообщение по своему решению",
            )
        if payload.action == "submit_correction":
            if (
                row.action_code != "require_profile"
                or not profile
                or profile.version <= (row.baseline_profile_version or 0)
            ):
                raise AppError(
                    409, "MODERATION_CORRECTION_REQUIRED", "Сначала сохрани исправленную анкету"
                )
            row.submitted_profile_version = profile.version
        row.review_requested, case.state = True, "pending"
    else:
        if row.action_code == "require_photo" and payload.action != "reverse":
            raise AppError(
                409,
                "MODERATION_PHOTO_REVIEW_REQUIRED",
                "Подтверди актуальное фото в проверке фото; "
                "ошибочное требование можно отменить отдельным решением",
            )
        if payload.action == "approve_correction":
            if (
                row.action_code != "require_profile"
                or not profile
                or not row.review_requested
                or profile.version != row.submitted_profile_version
                or profile.version != payload.profile_version
            ):
                raise conflict()
        row.lifted_at, row.lifted_by, row.review_requested, case.state = (
            plans.now(),
            actor.user_id,
            False,
            "approved",
        )
    if not own_request and row.action_code == "legacy_review":
        target.account_status = "active"
    target.version += 1
    await record(
        session,
        actor,
        case,
        row,
        payload.action,
        payload.reason,
        payload.internal_note,
        request_id,
        command=payload.command_id,
        fingerprint=fingerprint,
    )
    await session.commit()
    return await own(session, actor) if own_request else await detail(session, actor, case.id)


async def complete_photo(session, actor, entry, profile, request_id):
    rows = list(
        (
            await session.scalars(
                select(UserRestriction)
                .where(
                    UserRestriction.user_id == entry.user_id,
                    UserRestriction.action_code == "require_photo",
                    restrictions.active(plans.now()),
                )
                .with_for_update()
            )
        ).all()
    )
    target = await target_user(session, entry.user_id)
    for row in rows:
        if (
            profile.photo_id == row.baseline_photo_id
            or profile.photo_revision <= row.baseline_photo_revision
        ):
            continue
        await authorize(session, actor, target, "require_photo")
        case = await session.scalar(
            select(ModerationCase).where(ModerationCase.id == row.case_id).with_for_update()
        )
        row.lifted_at, row.lifted_by, row.review_requested, case.state = (
            plans.now(),
            actor.user_id,
            False,
            "approved",
        )
        target.version += 1
        await record(
            session,
            actor,
            case,
            row,
            "photo_correction_approved",
            "Актуальное новое фото подтверждено",
            "",
            request_id,
        )


async def legacy_review(session, actor, payload, request_id):
    from poidem.security.session import lock_actor

    target = await lock_actor(session, actor, active=False)
    previous, fingerprint = await replay(session, actor, payload, "legacy-review:")
    if previous:
        return await own(session, actor)
    if target.account_status != "blocked" or target.version != payload.expected_version:
        raise conflict()
    if payload.internal_note:
        raise AppError(422, "MODERATION_PRIVATE_NOTE_FORBIDDEN", "Передай только свой вопрос")
    pending = await session.scalar(
        select(UserRestriction.id).where(
            UserRestriction.user_id == target.id,
            UserRestriction.action_code == "legacy_review",
            UserRestriction.review_requested,
        )
    )
    if pending:
        raise AppError(409, "MODERATION_REVIEW_PENDING", "Запрос уже ожидает рассмотрения")
    case = ModerationCase(
        target_user_id=target.id,
        source="legacy_review",
        workflow_version="D81-legacy-review",
        object_version=target.version,
        version=1,
        state="pending",
    )
    session.add(case)
    await session.flush()
    row = UserRestriction(
        user_id=target.id,
        imposed_by=target.id,
        kind="administrative",
        action_code="legacy_review",
        case_id=case.id,
        reason=payload.reason,
        version=1,
        review_requested=True,
        imposed_at=plans.now(),
    )
    session.add(row)
    target.version += 1
    await record(
        session,
        actor,
        case,
        row,
        "request_review",
        payload.reason,
        "",
        request_id,
        command=payload.command_id,
        fingerprint=fingerprint,
    )
    await session.commit()
    return await own(session, actor)
