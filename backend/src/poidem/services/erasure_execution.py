"""Исполнение одобренной заявки без удаления записей второго участника."""

import base64
from datetime import UTC, datetime, timedelta

import anyio
from sqlalchemy import delete, func, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert

from poidem.db.models import (
    AdminAuditLog,
    AnalyticsEvent,
    AuthSession,
    BotBinding,
    ChatMessage,
    DailyPlanUsage,
    ErasureEvent,
    ErasureQuota,
    ErasureRequest,
    FeedbackAnswer,
    IdempotencyRecord,
    Match,
    MeetingEvent,
    MeetingProposal,
    ModerationCase,
    NotificationJob,
    Photo,
    PhotoVerification,
    PlaceSelectionRecord,
    Plan,
    PlanResponse,
    PositiveImpression,
    Profile,
    ProfileInterest,
    Report,
    Survey,
    SurveyRecipient,
    User,
    UserRestriction,
)
from poidem.services import erasure_journal as journal
from poidem.services import meetings, plans, safety
from poidem.services.media import media_path, queue_deletions, try_drain_deletions

DELETED = "Удалённый пользователь"
PLAN_DELETED = "План удалённого пользователя"
MESSAGE_DELETED = "Сообщение удалено"


async def snapshot(session, target, settings, expires):
    profile = await session.get(Profile, target.id)
    if not profile:
        return {"name": DELETED, "expires_at": expires.isoformat(), "profile": None, "photo": None}
    from poidem.services.profiles import get_profile

    own = await get_profile(session, target.id)
    photo = await session.get(Photo, profile.photo_id)
    try:
        content = await anyio.to_thread.run_sync(
            lambda: media_path(settings, photo.storage_key).read_bytes()
        )
    except OSError:
        content = b""
    payload = own.model_dump(mode="json", exclude={"user_id", "photo", "version"})
    return {
        "name": profile.name,
        "profile": payload,
        "expires_at": expires.isoformat(),
        "photo": base64.b64encode(content).decode() if content else None,
    }


def minimal_conditions(value):
    if not value:
        return value
    return {**value, "place": "Место удалено", "place_name": None, "place_address": None}


async def preserve_quota(session, receipt):
    if not receipt.get("quota_day") or not receipt.get("identity_hash"):
        return
    day = datetime.fromisoformat(receipt["quota_day"]).date()
    current_day, _ = plans.quota_calendar(plans.now())
    if day < current_day:
        return
    statement = insert(ErasureQuota).values(
        identity_hash=receipt["identity_hash"], quota_day=day, used=receipt["quota_used"]
    )
    await session.execute(
        statement.on_conflict_do_update(
            index_elements=[ErasureQuota.identity_hash, ErasureQuota.quota_day],
            set_={"used": func.greatest(ErasureQuota.used, statement.excluded.used)},
        )
    )


async def personal_media_keys(session, identity):
    keys = list(await session.scalars(select(Photo.storage_key).where(Photo.owner_id == identity)))
    for primary, selfie in await session.execute(
        select(PhotoVerification.primary_key, PhotoVerification.selfie_key).where(
            PhotoVerification.user_id == identity
        )
    ):
        keys.extend(key for key in (primary, selfie) if key)
    return sorted(set(keys))


async def wipe(session, target, receipt, actor_id, *, notify=True):
    """Одна транзакция, вызывается также на остановленном восстановленном снимке."""
    at = datetime.fromisoformat(receipt["deleted_at"])
    identity = target.id
    # Берём ВСЕ Plan locks до pair locks: прежний порядок Plan → pair → Survey.
    related = select(PlanResponse.plan_id).where(
        or_(PlanResponse.plan_author_id == identity, PlanResponse.responder_id == identity)
    )
    own_plans = list(
        (
            await session.scalars(
                select(Plan)
                .where(or_(Plan.author_id == identity, Plan.id.in_(related)))
                .order_by(Plan.id)
                .with_for_update()
            )
        ).all()
    )
    match_rows = list(
        (
            await session.scalars(
                select(Match)
                .where(or_(Match.author_id == identity, Match.responder_id == identity))
                .order_by(Match.id)
            )
        ).all()
    )
    responses = list(
        (
            await session.scalars(
                select(PlanResponse).where(
                    or_(
                        PlanResponse.plan_author_id == identity,
                        PlanResponse.responder_id == identity,
                    )
                )
            )
        ).all()
    )
    pairs = {(r.plan_author_id, r.responder_id) for r in responses}
    for pair in sorted(pairs, key=lambda p: tuple(sorted(map(str, p)))):
        await safety.lock_pair(session, *pair)
    plan_by_id = {p.id: p for p in own_plans}
    own_titles = {p.title for p in own_plans if p.author_id == identity}
    matches = {m.plan_id: m for m in match_rows}
    # Закрываем только будущие договорённости; прошлые не объявляются отменёнными.
    for plan in own_plans:
        match = matches.get(plan.id)
        start = match.meeting_starts_at if match else plan.starts_at
        close = (
            plan.publication_status != "cancelled"
            and start > plans.now()
            and (plan.author_id == identity or match is not None)
        )
        if plan.author_id == identity and plan.publication_status == "draft":
            close = True
        if close:
            details = {
                "kind": "account_erasure",
                "at": at.isoformat(),
                "actor_side": "author" if plan.author_id == identity else "responder",
                "scheduled_starts_at": start.isoformat(),
                "reason": None,
            }
            plan.publication_status, plan.archived_at, plan.cancellation = "cancelled", at, details
            plan.version += 1
            row = MeetingEvent(
                plan_id=plan.id,
                match_id=match.id if match else None,
                actor_id=identity,
                kind="cancelled",
                details=details,
                created_at=at,
            )
            session.add(row)
            await session.flush()
            if notify:
                recipients = [r.responder_id for r in responses if r.plan_id == plan.id]
                if match:
                    recipients += [match.author_id, match.responder_id]
                await meetings.notify(session, row, recipients)
        if plan.author_id == identity:
            plan.title, plan.description, plan.place = (
                PLAN_DELETED,
                "Описание удалено",
                "Место удалено",
            )
            plan.place_name = plan.place_address = plan.venue = None
            plan.place_revision += 1
            plan.place_check_status = "pending"
            plan.place_checked_revision = plan.place_checked_at = plan.place_checked_by = None
            plan.place_check_reason = None
            if plan.cancellation:
                plan.cancellation = {**plan.cancellation, "reason": None}
    for response in responses:
        history = dict(response.history_context or {})
        if response.plan_author_id == identity:
            history.update(author_name=DELETED, plan_title=PLAN_DELETED)
        if response.responder_id == identity:
            history.update(responder_name=DELETED, responder_age=None)
        response.history_context = history or None
        if response.status == "waiting":
            response.status, response.slot_no, response.decided_at = "closed", None, at
            response.decision_actor_id = None
            response.terminal_reason = "participant_erased"
            response.version += 1
    for match in match_rows:
        await meetings.suppress_obsolete(session, match)
        if match.author_id == identity:
            match.original_conditions = minimal_conditions(match.original_conditions)
            match.meeting_place = "Место удалено"
        proposals = list(
            (
                await session.scalars(
                    select(MeetingProposal)
                    .where(MeetingProposal.match_id == match.id)
                    .with_for_update()
                )
            ).all()
        )
        for proposal in proposals:
            if proposal.actor_id == identity:
                if (
                    proposal.state == "accepted"
                    and proposal.proposed.get("place") == match.meeting_place
                ):
                    match.meeting_place = "Место удалено"
                    plan = plan_by_id[match.plan_id]
                    plan.place, plan.place_name, plan.place_address = "Место удалено", None, None
                    plan.place_check_status = "pending"
                    plan.place_revision += 1
                    plan.place_checked_revision = plan.place_checked_at = plan.place_checked_by = (
                        None
                    )
                proposal.proposed = minimal_conditions(proposal.proposed)
            if match.author_id == identity:
                proposal.previous = minimal_conditions(proposal.previous)
            if proposal.state == "pending":
                proposal.state, proposal.decided_at = "cancelled", at
                proposal.version += 1
        survey = await session.scalar(select(Survey).where(Survey.match_id == match.id))
        if survey:
            side = "author" if match.author_id == identity else "responder"
            for model in (FeedbackAnswer, PositiveImpression):
                await session.execute(
                    delete(model).where(
                        model.survey_id == survey.id, model.participant_side == side
                    )
                )
            recipient = await session.get(SurveyRecipient, (survey.id, side))
            if recipient:
                recipient.callback_token_hash = recipient.comment_prompt_message_id = None
    await session.execute(
        update(ChatMessage).where(ChatMessage.sender_id == identity).values(body=MESSAGE_DELETED)
    )
    # Замороженные контексты не должны хранить копии удалённой анкеты/сообщений.
    reports = list(
        (
            await session.scalars(
                select(Report).where(
                    or_(
                        Report.reporter_id == identity,
                        Report.reported_user_id == identity,
                        Report.plan_id.in_([p.id for p in own_plans if p.author_id == identity]),
                    )
                )
            )
        ).all()
    )
    for report in reports:
        evidence = dict(report.evidence)
        if report.reporter_id == identity:
            report.comment = None
        for key in ("name", "age", "bio", "photo_id"):
            if report.reported_user_id == identity:
                evidence.pop(key, None)
        if report.plan_id in {p.id for p in own_plans if p.author_id == identity}:
            evidence = {"title": PLAN_DELETED}
        elif "messages" in evidence:
            erased_side = "reported" if report.reported_user_id == identity else "reporter"
            evidence["messages"] = [
                {**m, "text": MESSAGE_DELETED} if m.get("speaker") == erased_side else m
                for m in evidence["messages"]
            ]
            if evidence.get("title") in own_titles:
                evidence["title"] = PLAN_DELETED
        report.evidence = evidence
    events = list(
        (
            await session.scalars(
                select(MeetingEvent).where(
                    or_(
                        MeetingEvent.actor_id == identity,
                        MeetingEvent.plan_id.in_(
                            [p.id for p in own_plans if p.author_id == identity]
                        ),
                    )
                )
            )
        ).all()
    )
    for event in events:
        data = dict(event.details)
        data.pop("reason", None)
        for key in ("previous", "proposed"):
            if key in data:
                data[key] = minimal_conditions(data[key])
        event.details = data
    photos = list((await session.scalars(select(Photo).where(Photo.owner_id == identity))).all())
    verifications = list(
        (
            await session.scalars(
                select(PhotoVerification)
                .where(PhotoVerification.user_id == identity)
                .with_for_update()
            )
        ).all()
    )
    keys = [p.storage_key for p in photos] + receipt.get("media_keys", [])
    from poidem.services.photo_verification import clear_materials

    for verification in verifications:
        keys += [k for k in (verification.primary_key, verification.selfie_key) if k]
        verification.consent_revoked_at = at
        await clear_materials(session, verification)
    await queue_deletions(session, keys)
    # Отсоединение Telegram делает новый вход новой регистрацией, а не оживлением.
    await session.execute(delete(BotBinding).where(BotBinding.user_id == identity))
    await session.execute(delete(AuthSession).where(AuthSession.user_id == identity))
    target.telegram_user_id, target.private_username = None, None
    target.account_status, target.erased_at, target.role_code = "erased", at, "user"
    target.moderation_notifications_enabled = False
    target.moderation_notifications_since = None
    target.version += 1
    await session.flush()
    await session.execute(
        text("SELECT public.minimize_erased_audit(:target)"), {"target": identity}
    )
    # Исторический case сохраняет объект User вместо удаляемого Profile/Photo.
    for case in (
        await session.scalars(
            select(ModerationCase).where(
                or_(
                    ModerationCase.profile_user_id == identity,
                    ModerationCase.photo_id.in_([p.id for p in photos]),
                )
            )
        )
    ).all():
        case.target_user_id, case.profile_user_id, case.photo_id = identity, None, None
        case.object_version = target.version
    await session.flush()
    await session.execute(delete(ProfileInterest).where(ProfileInterest.user_id == identity))
    await session.execute(delete(Profile).where(Profile.user_id == identity))
    await session.execute(delete(PhotoVerification).where(PhotoVerification.user_id == identity))
    await session.execute(delete(Photo).where(Photo.owner_id == identity))
    for model, condition in (
        (
            AnalyticsEvent,
            or_(AnalyticsEvent.actor_id == identity, AnalyticsEvent.entity_id == identity),
        ),
        (IdempotencyRecord, IdempotencyRecord.actor_id == identity),
        (PlaceSelectionRecord, PlaceSelectionRecord.user_id == identity),
    ):
        await session.execute(delete(model).where(condition))
    await session.execute(
        update(UserRestriction)
        .where(or_(UserRestriction.user_id == identity, UserRestriction.imposed_by == identity))
        .values(reason="account_erased")
    )
    await session.execute(
        update(UserRestriction)
        .where(UserRestriction.user_id == identity)
        .values(
            baseline_photo_id=None,
            baseline_profile_version=None,
            baseline_photo_revision=None,
            submitted_profile_version=None,
            review_requested=False,
        )
    )
    await session.execute(
        update(NotificationJob)
        .where(
            NotificationJob.recipient_id == identity,
            NotificationJob.state.in_(("pending", "retry", "leased")),
        )
        .values(
            state="suppressed", safe_error_code="account_erased", lease_owner=None, lease_until=None
        )
    )
    await session.execute(
        update(ErasureEvent)
        .where(
            ErasureEvent.request_id.in_(
                select(ErasureRequest.id).where(ErasureRequest.requester_id == identity)
            )
        )
        .values(reason=None)
    )
    await session.execute(
        update(ErasureRequest).where(ErasureRequest.requester_id == identity).values(reason=None)
    )
    await preserve_quota(session, receipt)
    await session.execute(delete(DailyPlanUsage).where(DailyPlanUsage.user_id == identity))
    return keys


async def execute(session, actor, row, target, settings, database, request_id):
    from poidem.services import admin_permissions
    from poidem.services.erasure_requests import transition

    # Проверка до перехода в processing; отсутствие ключей не блокирует отзыв заявки.
    _, receipts = await anyio.to_thread.run_sync(lambda: journal.read(settings))
    await journal.assert_known(session, receipts)
    if row.state != "processing":
        row.assigned_to = actor.user_id
        await transition(session, row, actor.user_id, "processing")
        await session.commit()
        # После commit восстановить прежние блокировки и перечитать target.
        await admin_permissions.team_lock(session)
        await session.execute(
            text("SELECT pg_advisory_xact_lock(:key)"), {"key": target.telegram_user_id}
        )
        await admin_permissions.require(session, actor, "moderation", write=True)
        target = await session.scalar(
            select(User)
            .where(User.id == target.id)
            .with_for_update(key_share=True)
            .execution_options(populate_existing=True)
        )
        row = await session.scalar(
            select(ErasureRequest)
            .where(ErasureRequest.id == row.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if target.role_code == "owner":
            from poidem.api.errors import AppError

            raise AppError(
                409, "OWNER_ACCOUNT", "Сначала передай права владельца и отзови свою роль"
            )
    # Processing фиксировался отдельным commit: перечитать журнал под восстановленными locks.
    _, receipts = await anyio.to_thread.run_sync(lambda: journal.read(settings))
    await journal.assert_known(session, receipts)
    existing = next((r for r in receipts if r["request_id"] == str(row.id)), None)
    if target.erased_at is not None and row.cleanup_keys:
        from poidem.db.models import MediaDeletion

        # Явный повтор сотрудником, только ключи этой уже исполненной заявки.
        await session.execute(
            update(MediaDeletion)
            .where(MediaDeletion.storage_key.in_(row.cleanup_keys))
            .values(next_attempt_at=datetime.now(UTC))
        )
        session.add(
            AdminAuditLog(
                actor_id=actor.user_id,
                action="erasure_retry",
                target_ref=f"user:{target.id}:erasure:{row.id}",
                reason_code="D73-cleanup-retry",
                request_id=request_id,
            )
        )
        await session.commit()
    if target.erased_at is None:
        deleted_at = datetime.fromisoformat(existing["deleted_at"]) if existing else plans.now()
        expires = deleted_at + timedelta(days=14)
        payload = await snapshot(session, target, settings, expires)
        await anyio.to_thread.run_sync(lambda: journal.save_hold(settings, str(row.id), payload))
        day, _ = plans.quota_calendar(deleted_at)
        own_usage = await session.get(DailyPlanUsage, (target.id, day))
        identity_hash = journal.identity_hash(settings, target.telegram_user_id)
        prior = await session.get(ErasureQuota, (identity_hash, day))
        receipt = existing or {
            "policy": "D73-v1",
            "request_id": str(row.id),
            "user_id": str(target.id),
            "deleted_at": deleted_at.isoformat(),
            "hold_expires_at": expires.isoformat(),
            "identity_hash": identity_hash,
            "quota_day": day.isoformat(),
            "quota_used": min(
                3, (own_usage.used if own_usage else 0) + (prior.used if prior else 0)
            ),
            "media_keys": await personal_media_keys(session, target.id),
        }
        receipt = await anyio.to_thread.run_sync(lambda: journal.append(settings, receipt))
        from poidem.services.journal_remote import mirror

        await anyio.to_thread.run_sync(lambda: mirror(settings))
        keys = await wipe(session, target, receipt, actor.user_id)
        row.hold_key, row.hold_expires_at = str(row.id), expires
        row.cleanup_keys = keys
        session.add(
            AdminAuditLog(
                actor_id=actor.user_id,
                action="erasure_execute",
                target_ref=f"user:{target.id}:erasure:{row.id}",
                reason_code="D73-user-request",
                request_id=request_id,
            )
        )
        await session.commit()
    await try_drain_deletions(database, settings, row.cleanup_keys)
    await finish(session, settings, row)


async def finish(session, settings, row):
    from poidem.db.models import MediaDeletion
    from poidem.services.erasure_requests import transition

    row = await session.scalar(
        select(ErasureRequest)
        .where(ErasureRequest.id == row.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    target = await session.get(User, row.requester_id)
    if not target or target.erased_at is None or row.state != "processing":
        return
    # Поиск физических хвостов через надёжную очередь; не считать ошибку успехом.
    if await session.scalar(
        select(MediaDeletion.storage_key)
        .where(MediaDeletion.storage_key.in_(row.cleanup_keys))
        .limit(1)
    ):
        return
    if await anyio.to_thread.run_sync(
        lambda: any(media_path(settings, key).exists() for key in row.cleanup_keys)
    ):
        return
    await transition(session, row, row.assigned_to or row.requester_id, "completed")
    row.completed_at = plans.now()
    await session.commit()
