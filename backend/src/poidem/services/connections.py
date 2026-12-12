"""Отклики и ровно одна пара на план; все изменения сериализуются строкой плана."""

import hashlib
import json
import re
import uuid
from datetime import timedelta

from sqlalchemy import func, or_, select, tuple_, update

from poidem.api.errors import AppError
from poidem.db.models import (
    Category,
    ChatMessage,
    ChatReadState,
    ChatThread,
    IdempotencyRecord,
    Match,
    Plan,
    PlanResponse,
    User,
)
from poidem.schemas.connections import (
    CapacityDTO,
    ContactDTO,
    MatchDTO,
    MatchPage,
    ParticipantDTO,
    ResponseDTO,
    ResponsePage,
)
from poidem.security.session import lock_actor
from poidem.services import candidates, notifications, plans, safety, surveys

ACTIVE = ("waiting", "accepted")


def missing():
    return AppError(404, "CONNECTION_NOT_FOUND", "Эта запись недоступна")


async def response_record(session, actor, identity):
    entry = await session.get(PlanResponse, identity)
    if not entry or actor.user_id not in (entry.plan_author_id, entry.responder_id):
        raise missing()
    return entry


async def match_record(session, actor, identity):
    await plans.require_active(session, actor, allow_blocked=True)
    entry = await session.get(Match, identity)
    if not entry or actor.user_id not in (entry.author_id, entry.responder_id):
        raise missing()
    return entry


async def optional_profile(session, user_id, url):
    try:
        profile, _ = await candidates.public_profile(session, user_id, url)
        return profile
    except AppError as error:
        if error.status_code != 404:
            raise
        return None


async def response_subject(session, actor, entry):
    await plans.require_active(session, actor)
    if entry.status not in ACTIVE:
        raise candidates.not_found()
    if await safety.blocked(session, entry.plan_author_id, entry.responder_id):
        raise candidates.not_found()
    plan = await session.get(Plan, entry.plan_id)
    if not plan or plan.moderation_status not in plans.VISIBLE_MODERATION:
        raise candidates.not_found()
    if entry.status == "waiting" and (
        plan.publication_status != "published" or plan.starts_at <= plans.now()
    ):
        raise candidates.not_found()
    return entry.responder_id if actor.user_id == entry.plan_author_id else entry.plan_author_id


async def response_profile(session, actor, entry):
    target = await response_subject(session, actor, entry)
    return await candidates.public_profile(
        session, target, f"/api/v1/responses/{entry.id}/profile/photo"
    )


async def response_dto(session, actor, entry):
    from poidem.services.archive import is_archived
    from poidem.services.restrictions import blocked, hidden_plan

    row = (await session.execute(plans.joined_plans().where(Plan.id == entry.plan_id))).first()
    plan = row[0] if row else await session.get(Plan, entry.plan_id)
    own = entry.plan_author_id == actor.user_id
    visible = row is not None and (own or plan.moderation_status in plans.VISIBLE_MODERATION)
    if not own and (entry.status == "rejected" or entry.terminal_reason == "withdrawn"):
        visible = False
    profile = None
    try:
        profile, _ = await response_profile(session, actor, entry)
    except AppError as error:
        if error.status_code != 404:
            raise
    match = await session.scalar(select(Match).where(Match.response_id == entry.id))
    peer_id = entry.responder_id if own else entry.plan_author_id
    peer = await session.get(User, peer_id)
    viewer = await session.get(User, actor.user_id)
    participant_unavailable = bool(peer and peer.account_status == "blocked") or await blocked(
        session, peer_id
    )
    interaction_restricted = (
        participant_unavailable
        or bool(viewer and viewer.account_status == "blocked")
        or await blocked(session, actor.user_id)
        or bool(await session.scalar(select(hidden_plan(entry.plan_id))))
    )
    display_status = response_display_status(entry, plan, plans.now())
    if display_status == "waiting" and await safety.blocked(
        session, entry.plan_author_id, entry.responder_id
    ):
        display_status = "unavailable"
    return ResponseDTO(
        interaction_restricted=interaction_restricted,
        participant_unavailable=participant_unavailable,
        id=entry.id,
        plan_id=entry.plan_id,
        plan=plans.dto(row, actor) if visible else None,
        status=entry.status,
        display_status=display_status,
        version=entry.version,
        created_at=entry.created_at,
        decided_at=entry.decided_at,
        profile=profile,
        match_id=match.id if match else None,
        archived=is_archived(plan) if plan else True,
        viewer_role="author" if own else "responder",
        history_context=entry.history_context,
        match=await match_dto(session, actor, match) if match else None,
    )


def response_display_status(entry, plan, at):
    """Только представление. Время не превращает принятие/отказ в другой результат."""
    if entry.terminal_reason in ("withdrawn", "cancelled", "participant_erased"):
        return entry.terminal_reason
    if entry.status != "waiting":
        return entry.status
    if plan and plan.publication_status == "cancelled":
        return "cancelled"
    if plan and plan.starts_at <= at:
        return "expired"
    if (
        not plan
        or plan.publication_status != "published"
        or plan.moderation_status not in plans.VISIBLE_MODERATION
    ):
        return "unavailable"
    return "waiting"


async def capacity(session, actor, plan_id):
    plan = await plans.get_plan(session, actor, plan_id)
    count = await session.scalar(
        select(func.count())
        .select_from(PlanResponse)
        .where(PlanResponse.plan_id == plan_id, PlanResponse.status == "waiting")
    )
    own = await session.scalar(
        select(PlanResponse.id).where(
            PlanResponse.plan_id == plan_id,
            PlanResponse.responder_id == actor.user_id,
            PlanResponse.status.in_(ACTIVE),
        )
    )
    allowed = not plan.own and own is None and count < 15 and plan.publication_status == "published"
    if allowed:
        allowed = not await safety.blocked(session, actor.user_id, plan.author.id)
    if allowed:
        try:
            await candidates.visible_profile(session, actor.user_id)
            await candidates.visible_profile(session, plan.author.id)
        except AppError:
            allowed = False
    return CapacityDTO(
        count=count, remaining=max(0, 15 - count), can_respond=allowed, own_response_id=own
    )


async def send(session, actor, plan_id, payload, key):
    await lock_actor(session, actor)
    await plans.require_active(session, actor, profile=True)
    path = f"/api/v1/plans/{plan_id}/responses"
    fingerprint = hashlib.sha256(
        json.dumps(payload.model_dump(), sort_keys=True).encode()
    ).hexdigest()
    replay = await session.get(IdempotencyRecord, (actor.user_id, "POST", path, key))
    if replay:
        if replay.request_fingerprint != fingerprint:
            raise AppError(
                409, "IDEMPOTENCY_CONFLICT", "Ключ повтора уже использован для другого отклика"
            )
        entry = await response_record(session, actor, uuid.UUID(replay.result_resource_ref))
        if entry.status == "rejected":
            raise AppError(409, "RESPONSE_REJECTED", "Отклик отклонён — выбери другой план")
        return await response_dto(session, actor, entry), False
    plan = await session.scalar(
        select(Plan)
        .where(Plan.id == plan_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if not plan:
        raise missing()
    if plan.author_id == actor.user_id:
        raise AppError(409, "OWN_PLAN_RESPONSE", "Нельзя откликнуться на собственный план")
    await safety.require_interaction(session, actor.user_id, plan.author_id)
    previous = await session.scalar(
        select(PlanResponse).where(
            PlanResponse.plan_id == plan_id, PlanResponse.responder_id == actor.user_id
        )
    )
    if previous and previous.status == "rejected":
        raise AppError(409, "RESPONSE_REJECTED", "Отклик отклонён — выбери другой план")
    if previous and previous.status == "closed":
        raise AppError(409, "RESPONSE_ALREADY_DECIDED", "Для этого плана уже выбрана пара")
    # Тот же набор публичной доступности, что у каталога, плюс проверка фото обоих.
    await plans.get_plan(session, actor, plan_id)
    responder_profile, _ = await candidates.visible_profile(session, actor.user_id)
    author_profile, _ = await candidates.visible_profile(session, plan.author_id)
    if plan.version != payload.expected_plan_version:
        raise AppError(409, "PLAN_VERSION_CONFLICT", "План изменился — открой его заново")
    entry = await session.scalar(
        select(PlanResponse).where(
            PlanResponse.plan_id == plan_id,
            PlanResponse.responder_id == actor.user_id,
            PlanResponse.status.in_(ACTIVE),
        )
    )
    created = entry is None
    if created:
        occupied = set(
            (
                await session.scalars(
                    select(PlanResponse.slot_no).where(
                        PlanResponse.plan_id == plan_id, PlanResponse.slot_no.is_not(None)
                    )
                )
            ).all()
        )
        free = next((number for number in range(1, 16) if number not in occupied), None)
        if free is None:
            raise AppError(409, "PLAN_RESPONSE_LIMIT", "На этот план уже ожидают ответа 15 человек")
        entry = PlanResponse(
            plan_id=plan.id,
            plan_author_id=plan.author_id,
            responder_id=actor.user_id,
            agreed_plan_version=plan.version,
            status="waiting",
            slot_no=free,
            version=1,
            history_context={
                "plan_title": plan.title,
                "author_name": author_profile.name,
                "responder_name": responder_profile.name,
                "responder_age": responder_profile.age,
                "captured_at": plans.now().isoformat(),
                "source": "response",
            },
        )
        session.add(entry)
        await session.flush()
        await notifications.response_event(session, entry, "response_received")
    session.add(
        IdempotencyRecord(
            actor_id=actor.user_id,
            method="POST",
            path=path,
            key=key,
            request_fingerprint=fingerprint,
            result_resource_ref=str(entry.id),
            expires_at=plans.now() + timedelta(days=1),
        )
    )
    await session.commit()
    return await response_dto(session, actor, entry), created


async def decide(session, actor, response_id, payload):
    from poidem.services.restrictions import hidden_plan

    await lock_actor(session, actor)
    initial = await response_record(session, actor, response_id)
    if initial.plan_author_id != actor.user_id:
        raise missing()
    plan = await session.scalar(
        select(Plan)
        .where(Plan.id == initial.plan_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    entry = await session.scalar(
        select(PlanResponse)
        .where(PlanResponse.id == response_id)
        .execution_options(populate_existing=True)
    )
    target = "accepted" if payload.decision == "accept" else "rejected"
    if entry.status == target:
        return await response_dto(session, actor, entry)
    if entry.status != "waiting":
        raise AppError(409, "RESPONSE_ALREADY_DECIDED", "Ответ уже изменился — обнови список")
    if target == "accepted" and await session.scalar(select(hidden_plan(plan.id))):
        raise AppError(403, "PLAN_MODERATION_RESTRICTED", "План временно недоступен")
    await safety.require_interaction(
        session, actor.user_id, entry.responder_id, allow_restricted=target == "rejected"
    )
    if entry.version != payload.expected_version:
        raise AppError(409, "RESPONSE_VERSION_CONFLICT", "Отклик изменился — обнови список")
    if plan.publication_status != "published" or plan.starts_at <= plans.now():
        raise AppError(409, "PLAN_NOT_AVAILABLE", "Этот план уже закрыт или встреча началась")
    if plan.moderation_status not in plans.VISIBLE_MODERATION:
        raise AppError(409, "PLAN_NOT_AVAILABLE", "Этот план недоступен для знакомства")
    if target == "accepted":
        await candidates.visible_profile(session, actor.user_id)
        await candidates.visible_profile(session, entry.responder_id)
        if entry.agreed_plan_version != plan.version:
            raise AppError(
                409, "PLAN_VERSION_CONFLICT", "Условия плана изменились — нужно новое согласие"
            )
        if await session.scalar(select(Match.id).where(Match.plan_id == plan.id)):
            raise AppError(409, "PLAN_ALREADY_MATCHED", "Для этого плана уже выбрана пара")
        match = Match(
            response_id=entry.id,
            plan_id=plan.id,
            author_id=plan.author_id,
            responder_id=entry.responder_id,
            accepted_plan_version=plan.version,
            meeting_starts_at=plan.starts_at,
            meeting_time_zone=plan.time_zone,
            meeting_place=plan.place,
            original_conditions={
                "starts_at": plan.starts_at.isoformat(),
                "time_zone": plan.time_zone,
                "place": plan.place,
                "place_name": plan.place_name,
                "place_address": plan.place_address,
            },
        )
        session.add(match)
        await session.flush()
        session.add(ChatThread(match_id=match.id))
        await session.flush()
        session.add_all(
            [ChatReadState(match_id=match.id, role=role) for role in ("author", "responder")]
        )
        # Не выдаём автоматическое закрытие за персональный отказ автора.
        closed_rows = await session.execute(
            update(PlanResponse)
            .where(
                PlanResponse.plan_id == plan.id,
                PlanResponse.id != entry.id,
                PlanResponse.status == "waiting",
            )
            .values(
                status="closed",
                slot_no=None,
                decided_at=plans.now(),
                decision_actor_id=None,
                version=PlanResponse.version + 1,
            )
            .returning(PlanResponse)
        )
        for closed in closed_rows.scalars():
            await notifications.response_event(session, closed, "response_closed")
        await notifications.response_event(session, entry, "response_accepted")
        await surveys.schedule(session, match)
        plan.publication_status = "closed"
        plan.version += 1
        plan.updated_at = plans.now()
    else:
        entry.slot_no = None
    entry.status = target
    entry.decision_actor_id = actor.user_id
    entry.decided_at = plans.now()
    entry.version += 1
    if target == "rejected":
        await notifications.response_event(session, entry, "response_rejected")
    await session.commit()
    return await response_dto(session, actor, entry)


async def list_responses(session, actor, *, incoming, plan_id=None, cursor=None, limit=20):
    await plans.require_active(session, actor, allow_blocked=True)
    if plan_id is not None:
        plan = await session.get(Plan, plan_id)
        if not plan or plan.author_id != actor.user_id:
            raise missing()
    query = select(PlanResponse).where(
        PlanResponse.plan_author_id == actor.user_id
        if incoming
        else PlanResponse.responder_id == actor.user_id
    )
    if plan_id is not None:
        query = query.where(PlanResponse.plan_id == plan_id)
    if cursor:
        query = query.where(
            tuple_(PlanResponse.created_at, PlanResponse.id) < plans.decode_cursor(cursor)
        )
    rows = (
        await session.scalars(
            query.order_by(PlanResponse.created_at.desc(), PlanResponse.id.desc()).limit(limit + 1)
        )
    ).all()
    page = rows[:limit]
    return ResponsePage(
        items=[await response_dto(session, actor, entry) for entry in page],
        next_cursor=plans.encode_cursor(page[-1].created_at, page[-1].id)
        if len(rows) > limit
        else None,
    )


async def match_dtos(session, actor, entries):
    from poidem.services import archive, chat
    from poidem.services.restrictions import blocked_expression

    if not entries:
        return []
    if any(actor.user_id not in (entry.author_id, entry.responder_id) for entry in entries):
        raise missing()
    plan_rows = await session.execute(
        select(Plan, Category.cover_asset_key)
        .join(Category, Category.code == Plan.category_code)
        .where(Plan.id.in_([entry.plan_id for entry in entries]))
    )
    plans_by_id = {plan.id: (plan, cover) for plan, cover in plan_rows}
    identities = {uid for entry in entries for uid in (entry.author_id, entry.responder_id)}
    states = {
        uid: (deleted, restricted)
        for uid, deleted, restricted in await session.execute(
            select(
                User.id,
                User.erased_at.is_not(None),
                (User.account_status == "blocked") | blocked_expression(User.id),
            ).where(User.id.in_(identities))
        )
    }
    profiles = await candidates.public_profiles(
        session,
        {
            uid
            for entry in entries
            if plans_by_id[entry.plan_id][0].moderation_status in plans.VISIBLE_MODERATION
            for uid in (entry.author_id, entry.responder_id)
        },
    )
    counts = dict(
        (
            await session.execute(
                chat.unread_messages(actor)
                .with_only_columns(ChatMessage.match_id, func.count(ChatMessage.id))
                .where(ChatMessage.match_id.in_([entry.id for entry in entries]))
                .group_by(ChatMessage.match_id)
            )
        ).all()
    )
    items = []
    for entry in entries:
        plan, cover = plans_by_id[entry.plan_id]
        participants = []
        for role, uid in (("author", entry.author_id), ("responder", entry.responder_id)):
            profile = (
                profiles.get(uid) if plan.moderation_status in plans.VISIBLE_MODERATION else None
            )
            deleted, restricted = states[uid]
            participants.append(
                ParticipantDTO(
                    role=role,
                    profile=profile.dto(f"/api/v1/matches/{entry.id}/photo/{role}")
                    if profile
                    else None,
                    deleted=deleted,
                    restricted=restricted,
                )
            )
        items.append(
            MatchDTO(
                id=entry.id,
                plan_id=plan.id,
                title=plan.title,
                image=cover,
                starts_at=entry.meeting_starts_at,
                time_zone=entry.meeting_time_zone,
                place=entry.meeting_place,
                place_check_status=plan.place_check_status
                if plan.place_checked_revision == plan.place_revision
                and plan.place == entry.meeting_place
                else "pending",
                created_at=entry.created_at,
                participants=participants,
                archived=archive.is_archived(plan),
                meeting_cancelled=plan.publication_status == "cancelled",
                unread_count=counts.get(entry.id, 0),
                viewer_role="author" if actor.user_id == entry.author_id else "responder",
            )
        )
    return items


async def match_dto(session, actor, entry):
    return (await match_dtos(session, actor, [entry]))[0]


async def list_matches(session, actor, *, cursor=None, limit=20):
    await plans.require_active(session, actor, allow_blocked=True)
    query = select(Match).where(
        or_(Match.author_id == actor.user_id, Match.responder_id == actor.user_id)
    )
    if cursor:
        query = query.where(tuple_(Match.created_at, Match.id) < plans.decode_cursor(cursor))
    rows = (
        await session.scalars(
            query.order_by(Match.created_at.desc(), Match.id.desc()).limit(limit + 1)
        )
    ).all()
    page = rows[:limit]
    return MatchPage(
        items=await match_dtos(session, actor, page),
        next_cursor=plans.encode_cursor(page[-1].created_at, page[-1].id)
        if len(rows) > limit
        else None,
    )


async def match_subject(session, actor, match_id, role):
    entry = await match_record(session, actor, match_id)
    plan = await session.get(Plan, entry.plan_id)
    if plan.moderation_status not in plans.VISIBLE_MODERATION:
        raise missing()
    return entry.author_id if role == "author" else entry.responder_id


async def match_photo(session, actor, match_id, role):
    user_id = await match_subject(session, actor, match_id, role)
    return await candidates.public_profile(
        session, user_id, f"/api/v1/matches/{match_id}/photo/{role}"
    )


async def contact(session, actor, match_id):
    entry = await match_record(session, actor, match_id)
    if await safety.blocked(session, entry.author_id, entry.responder_id):
        return ContactDTO(available=False, reason="unavailable")
    plan = await session.get(Plan, entry.plan_id)
    if plan.moderation_status not in plans.VISIBLE_MODERATION:
        raise missing()
    other = entry.responder_id if actor.user_id == entry.author_id else entry.author_id
    if (
        await optional_profile(session, other, "") is None
        or await optional_profile(session, actor.user_id, "") is None
    ):
        raise missing()
    user = await session.get(User, other)
    username = user.private_username
    reserved = {
        "share",
        "login",
        "proxy",
        "socks",
        "contact",
        "joinchat",
        "addstickers",
        "addemoji",
        "invoice",
        "boost",
        "setlanguage",
        "addlist",
        "m",
        "nft",
        "web",
        "auth",
    }
    if not username:
        return ContactDTO(available=False, reason="username_missing")
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,63}", username) or username.lower() in reserved:
        return ContactDTO(available=False, reason="username_unavailable")
    return ContactDTO(available=True, telegram_url=f"https://t.me/{username}")
