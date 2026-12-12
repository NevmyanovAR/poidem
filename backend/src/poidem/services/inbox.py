"""Проекции прежних чатов и откликов. Никаких новых переписок или счётчиков в БД."""

import base64
import json
import uuid
from datetime import datetime

from sqlalchemy import and_, func, select, true, tuple_

from poidem.api.errors import AppError
from poidem.db.models import ChatMessage, Match, Plan, PlanResponse
from poidem.schemas.inbox import DialogDTO, DialogPage, LastMessageDTO, NavigationDTO
from poidem.services import archive, chat, connections, plans, safety


def actionable(at):
    return and_(
        PlanResponse.status == "waiting",
        Plan.publication_status == "published",
        Plan.moderation_status.in_(plans.VISIBLE_MODERATION),
        Plan.starts_at > at,
        ~archive.archived(at),
        ~safety.blocked_expression(PlanResponse.plan_author_id, PlanResponse.responder_id),
    )


def pending_for_plan(at):
    return (
        select(func.count())
        .select_from(PlanResponse)
        .where(PlanResponse.plan_id == Plan.id, actionable(at))
        .correlate(Plan)
        .scalar_subquery()
    )


def membership(actor):
    return (Match.author_id == actor.user_id) | (Match.responder_id == actor.user_id)


async def navigation(session, actor):
    await plans.require_active(session, actor, allow_blocked=True)
    unread = chat.unread_messages(actor).with_only_columns(
        func.count(ChatMessage.id), func.count(func.distinct(ChatMessage.match_id))
    )
    messages, dialogs = (await session.execute(unread)).one()
    pending = await session.scalar(
        select(func.count())
        .select_from(PlanResponse)
        .join(Plan, Plan.id == PlanResponse.plan_id)
        .where(PlanResponse.plan_author_id == actor.user_id, actionable(plans.now()))
    )
    return NavigationDTO(
        pending_responses=pending, unread_messages=messages, unread_dialogs=dialogs
    )


async def dialogs(session, actor, *, cursor=None, limit=20):
    await plans.require_active(session, actor, allow_blocked=True)
    last = (
        select(ChatMessage.body, ChatMessage.sender_id, ChatMessage.created_at)
        .where(ChatMessage.match_id == Match.id)
        .order_by(ChatMessage.sequence.desc())
        .limit(1)
        .correlate(Match)
        .lateral()
    )
    stamp = func.coalesce(last.c.created_at, Match.created_at)
    query = (
        select(Match, stamp.label("activity_at"), last.c.body, last.c.sender_id, last.c.created_at)
        .outerjoin(last, true())
        .where(membership(actor))
    )
    if cursor:
        try:
            owner, date, identity = json.loads(
                base64.b64decode(cursor, altchars=b"-_", validate=True)
            )
            date = datetime.fromisoformat(date)
            if owner != str(actor.user_id) or date.tzinfo is None:
                raise ValueError
            query = query.where(tuple_(stamp, Match.id) < (date, uuid.UUID(identity)))
        except (ValueError, TypeError, UnicodeError) as error:
            raise AppError(422, "CURSOR_INVALID", "Некорректная страница переписок") from error
    rows = (
        await session.execute(query.order_by(stamp.desc(), Match.id.desc()).limit(limit + 1))
    ).all()
    page = rows[:limit]
    matches = await connections.match_dtos(session, actor, [row[0] for row in page])
    items = [
        DialogDTO(
            match=pair,
            last_message=LastMessageDTO(
                text=row.body,
                sender="self" if row.sender_id == actor.user_id else "other",
                created_at=row.created_at,
            )
            if row.created_at is not None
            else None,
            last_activity_at=row.activity_at,
        )
        for pair, row in zip(matches, page, strict=True)
    ]
    following = None
    if len(rows) > limit:
        match, activity_at = page[-1][:2]
        following = base64.urlsafe_b64encode(
            json.dumps([str(actor.user_id), activity_at.isoformat(), str(match.id)]).encode()
        ).decode()
    return DialogPage(items=items, next_cursor=following)
