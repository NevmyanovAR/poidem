"""D80: one SQL union, stable global keyset pagination; existing workflows remain authoritative."""

import base64
import json
from datetime import datetime

from sqlalchemy import Text, and_, case, cast, func, literal, select, tuple_, union_all

from poidem.api.errors import AppError
from poidem.db.models import (
    AdminAuditLog,
    ErasureRequest,
    FeedbackAnswer,
    Match,
    ModerationCase,
    ModerationDecision,
    PhotoVerification,
    Plan,
    Profile,
    Report,
    Survey,
    UserRestriction,
)
from poidem.services import admin_permissions, archive, feedback_moderation, plans
from poidem.services.moderation_notifications import queue_queries

KINDS = ("reports", "photos", "places", "reviews", "erasures", "cases")
STATES = (
    "actionable",
    "all",
    "history",
    "pending",
    "reviewed",
    "approved",
    "rejected",
    "cancelled",
    "expired",
    "confirmed",
    "unconfirmed",
    "attention",
    "noted",
    "requested",
    "reviewing",
    "clarification",
    "escalated",
    "processing",
    "completed",
    "withdrawn",
    "blocked",
)


def rows(settings):
    at = plans.now()

    def fields(kind, key, title, state, created, actionable, urgent=None, context=None):
        return (
            literal(kind).label("kind"),
            cast(key, Text).label("id"),
            func.coalesce(cast(title, Text), "Участник без анкеты").label("title"),
            cast(state, Text).label("state"),
            created.label("created_at"),
            actionable.label("actionable"),
            cast(context if context is not None else literal(None), Text).label("context"),
            case((urgent, 0), else_=1).label("priority")
            if urgent is not None
            else literal(1).label("priority"),
        )

    active_photo = queue_queries(at, settings)["photos"]
    reports = select(
        *fields(
            "reports",
            Report.id,
            func.coalesce(
                Report.evidence["title"].astext,
                Report.evidence["name"].astext,
                Report.reason_code,
            ),
            Report.state,
            Report.created_at,
            Report.state == "pending",
            and_(Report.state == "pending", Report.reason_code == "danger"),
            context=select(Profile.name)
            .where(
                Profile.user_id
                == func.coalesce(
                    Report.reported_user_id,
                    select(Plan.author_id)
                    .where(Plan.id == Report.plan_id)
                    .correlate(Report)
                    .scalar_subquery(),
                )
            )
            .correlate(Report)
            .scalar_subquery(),
        )
    )
    photos = (
        select(
            *fields(
                "photos",
                PhotoVerification.id,
                Profile.name,
                PhotoVerification.state,
                PhotoVerification.submitted_at,
                PhotoVerification.id.in_(active_photo),
            )
        )
        .join(Profile, Profile.user_id == PhotoVerification.user_id)
        .where(PhotoVerification.submitted_at.is_not(None))
    )
    places = (
        select(
            *fields(
                "places",
                Plan.id,
                Plan.title,
                Plan.place_check_status,
                Plan.created_at,
                and_(Plan.place_check_status == "pending", ~archive.archived(at)),
                context=Plan.place,
            )
        )
        .join(Profile, Profile.user_id == Plan.author_id)
        .where(Plan.publication_status.in_(("published", "closed")))
    )
    reviews = (
        select(
            *fields(
                "reviews",
                func.concat(FeedbackAnswer.survey_id, ":", FeedbackAnswer.participant_side),
                Plan.title,
                case((FeedbackAnswer.review_attention, "attention"), else_="noted"),
                FeedbackAnswer.submitted_at,
                FeedbackAnswer.review_attention,
            )
        )
        .join(Survey, Survey.id == FeedbackAnswer.survey_id)
        .join(Match, Match.id == Survey.match_id)
        .join(Plan, Plan.id == Match.plan_id)
        .where(*feedback_moderation.access(), FeedbackAnswer.submitted_at.is_not(None))
    )
    erasures = select(
        *fields(
            "erasures",
            ErasureRequest.id,
            Profile.name,
            ErasureRequest.state,
            ErasureRequest.created_at,
            ErasureRequest.state.in_(("requested", "reviewing", "escalated", "processing")),
        )
    ).outerjoin(Profile, Profile.user_id == ErasureRequest.requester_id)
    cases = (
        select(
            *fields(
                "cases",
                ModerationCase.id,
                Profile.name,
                ModerationCase.state,
                func.coalesce(
                    select(func.max(ModerationDecision.decided_at))
                    .where(
                        ModerationDecision.case_id == ModerationCase.id,
                        ModerationDecision.action.in_(("request_review", "submit_correction")),
                    )
                    .correlate(ModerationCase)
                    .scalar_subquery(),
                    ModerationCase.created_at,
                ),
                UserRestriction.review_requested,
            )
        )
        .join(UserRestriction, UserRestriction.case_id == ModerationCase.id)
        .outerjoin(Profile, Profile.user_id == UserRestriction.user_id)
        .where(ModerationCase.source.in_(("moderator", "legacy_review")))
    )
    return union_all(reports, photos, places, reviews, erasures, cases).cte("moderation_tasks")


def decode(raw, kind, state):
    try:
        value = json.loads(base64.urlsafe_b64decode(raw.encode()))
        if (
            value["filters"] != [kind, state]
            or type(value["priority"]) is not int
            or value["priority"] not in (0, 1)
        ):
            raise ValueError
        at = datetime.fromisoformat(value["at"])
        if not at.tzinfo or value["kind"] not in KINDS or not isinstance(value["id"], str):
            raise ValueError
        return value["priority"], at, value["kind"], value["id"]
    except (ValueError, KeyError, TypeError, UnicodeError):
        raise AppError(
            422, "MODERATION_CURSOR_INVALID", "Обнови очередь с выбранными фильтрами"
        ) from None


async def page(
    session, actor, settings, request_id, *, kind="all", state="actionable", cursor=None, limit=20
):
    await admin_permissions.require(session, actor, "moderation")
    if kind not in (*KINDS, "all") or state not in STATES:
        raise AppError(422, "MODERATION_FILTER_INVALID", "Выбери доступный тип и состояние")
    source = rows(settings)
    filtered = select(source)
    if state == "actionable":
        filtered = filtered.where(source.c.actionable)
    elif state == "history":
        filtered = filtered.where(~source.c.actionable)
    elif state != "all":
        filtered = filtered.where(source.c.state == state)
    counted = filtered.subquery()
    counts = dict(
        (await session.execute(select(counted.c.kind, func.count()).group_by(counted.c.kind))).all()
    )
    # Counts and paging are server-side across all five complete relations.
    if kind != "all":
        filtered = filtered.where(source.c.kind == kind)
    if cursor:
        filtered = filtered.where(
            tuple_(source.c.priority, source.c.created_at, source.c.kind, source.c.id)
            > decode(cursor, kind, state)
        )
    result = (
        (
            await session.execute(
                filtered.order_by(
                    source.c.priority,
                    source.c.created_at,
                    source.c.kind,
                    source.c.id,
                ).limit(limit + 1)
            )
        )
        .mappings()
        .all()
    )
    next_cursor = None
    if len(result) > limit:
        last = result[limit - 1]
        next_cursor = base64.urlsafe_b64encode(
            json.dumps(
                {
                    "filters": [kind, state],
                    "priority": last["priority"],
                    "at": last["created_at"].isoformat(),
                    "kind": last["kind"],
                    "id": last["id"],
                }
            ).encode()
        ).decode()
    now = plans.now()
    items = [
        {
            **row,
            "waiting_minutes": max(0, int((now - row["created_at"]).total_seconds() // 60)),
            "urgent": row["priority"] == 0,
        }
        for row in result[:limit]
    ]
    session.add(
        AdminAuditLog(
            actor_id=actor.user_id,
            action="moderation_queue_read",
            target_ref="moderation:queue",
            reason_code="D80-queue",
            request_id=request_id,
        )
    )
    await session.commit()
    return {
        "items": items,
        "counts": {key: counts.get(key, 0) for key in KINDS},
        "total": sum(counts.values()) if kind == "all" else counts.get(kind, 0),
        "next_cursor": next_cursor,
        "server_time": now,
    }
