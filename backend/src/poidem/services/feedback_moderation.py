"""Только новые, явно разрешённые отзывы; без свободного доступа к чатам/фото."""

from datetime import UTC, datetime, time, timedelta

from sqlalchemy import Text, and_, case, cast, func, or_, select
from sqlalchemy.orm import aliased

from poidem.api.errors import AppError
from poidem.db.models import (
    AdminAuditLog,
    FeedbackAnswer,
    Match,
    MeetingEvent,
    ModerationDecision,
    Plan,
    Profile,
    Report,
    Survey,
)
from poidem.services import admin_permissions, meeting_feedback, plans


def access():
    return (
        FeedbackAnswer.legacy_private.is_(False),
        FeedbackAnswer.moderation_consent_version.in_(
            (meeting_feedback.REVIEW_CONSENT, meeting_feedback.REVIEW_NOTICE)
        ),
        FeedbackAnswer.moderation_consented_at.is_not(None),
        FeedbackAnswer.completion_state == "submitted",
        FeedbackAnswer.rating.is_not(None),
        FeedbackAnswer.met.is_(True),
    )


def relation():
    writer = case(
        (FeedbackAnswer.participant_side == "author", Match.author_id), else_=Match.responder_id
    )
    subject = case(
        (FeedbackAnswer.participant_side == "author", Match.responder_id), else_=Match.author_id
    )
    return writer, subject


def related_report():
    return (
        select(Report.id)
        .where(
            or_(
                Report.evidence["meeting_context"]["match_id"].astext == cast(Match.id, Text),
                Report.target_key.in_(
                    ("match:" + cast(Match.id, Text), "chat:" + cast(Match.id, Text))
                ),
                Report.plan_id == Match.plan_id,
            )
        )
        .correlate(Match)
        .exists()
    )


async def audit(
    session,
    actor,
    action,
    target,
    request_id,
    reason="D71-feedback-moderation",
    version=None,
    status=None,
):
    session.add(
        AdminAuditLog(
            actor_id=actor.user_id,
            action=action,
            target_ref=target,
            reason_code=reason,
            object_version=version,
            new_status=status,
            request_id=request_id,
        )
    )


async def page(
    session,
    actor,
    request_id,
    *,
    rating=None,
    has_comment=None,
    since=None,
    until=None,
    user=None,
    has_report=None,
    meeting_state=None,
    outcome=None,
    attention=None,
    offset=0,
    limit=25,
):
    await admin_permissions.require(session, actor, "moderation")
    writer_id, subject_id = relation()
    writer, subject = aliased(Profile), aliased(Profile)
    query = (
        select(FeedbackAnswer, Survey, Match, Plan, writer.name, subject.name)
        .join(Survey, Survey.id == FeedbackAnswer.survey_id)
        .join(Match, Match.id == Survey.match_id)
        .join(Plan, Plan.id == Match.plan_id)
        .outerjoin(writer, writer.user_id == writer_id)
        .outerjoin(subject, subject.user_id == subject_id)
        .where(*access())
    )
    if rating is not None:
        query = query.where(FeedbackAnswer.rating == rating)
    if has_comment is not None:
        query = query.where(
            FeedbackAnswer.comment.is_not(None) if has_comment else FeedbackAnswer.comment.is_(None)
        )
    if since:
        query = query.where(FeedbackAnswer.submitted_at >= datetime.combine(since, time.min, UTC))
    if until:
        query = query.where(
            FeedbackAnswer.submitted_at < datetime.combine(until + timedelta(days=1), time.min, UTC)
        )
    if user:
        query = query.where((writer_id == user) | (subject_id == user))
    if has_report is not None:
        query = query.where(related_report() if has_report else ~related_report())
    if meeting_state == "cancelled":
        query = query.where(Plan.publication_status == "cancelled")
    elif meeting_state == "active":
        query = query.where(
            Plan.publication_status != "cancelled", Match.meeting_starts_at > plans.now()
        )
    elif meeting_state == "started":
        query = query.where(
            Plan.publication_status != "cancelled", Match.meeting_starts_at <= plans.now()
        )
    if attention is not None:
        query = query.where(FeedbackAnswer.review_attention == attention)
    if outcome:

        def met(side):
            answer = aliased(FeedbackAnswer)
            return (
                select(answer.met)
                .where(
                    answer.survey_id == Survey.id,
                    answer.participant_side == side,
                    answer.completion_state == "submitted",
                )
                .correlate(Survey)
                .scalar_subquery()
            )

        a, b = met("author"), met("responder")
        result = case(
            (and_(a.is_(True), b.is_(True)), "mutual_yes"),
            (and_(a.is_(False), b.is_(False)), "mutual_no"),
            (and_(a.is_not(None), b.is_not(None)), "conflicting"),
            (or_(a.is_not(None), b.is_not(None)), "insufficient"),
            else_="no_data",
        )
        query = query.where(result == outcome)
    total = await session.scalar(select(func.count()).select_from(query.subquery()))
    rows = (
        await session.execute(
            query.order_by(
                FeedbackAnswer.submitted_at.desc(),
                FeedbackAnswer.survey_id.desc(),
                FeedbackAnswer.participant_side,
            )
            .offset(offset)
            .limit(limit)
        )
    ).all()
    result = []
    for answer, survey, match, plan, author_name, subject_name in rows:
        result.append(
            {
                "survey_id": str(survey.id),
                "side": answer.participant_side,
                "match_id": str(match.id),
                "plan_id": str(plan.id),
                "plan_title": plan.title,
                "author": {
                    "id": str(
                        match.author_id
                        if answer.participant_side == "author"
                        else match.responder_id
                    ),
                    "name": author_name or "Анкета недоступна",
                },
                "subject": {
                    "id": str(
                        match.responder_id
                        if answer.participant_side == "author"
                        else match.author_id
                    ),
                    "name": subject_name or "Анкета недоступна",
                },
                "rating": int(answer.rating),
                "has_comment": bool(answer.comment),
                "submitted_at": answer.submitted_at,
                "meeting_starts_at": match.meeting_starts_at,
                "time_zone": match.meeting_time_zone,
                "meeting_cancelled": plan.publication_status == "cancelled",
                "result": await meeting_feedback.review(session, match),
                "attention": answer.review_attention,
                "version": answer.review_version,
            }
        )
    await audit(session, actor, "admin_feedback_list", "feedback:list", request_id)
    await session.commit()
    return {
        "items": result,
        "total": total,
        "next_offset": offset + limit if offset + len(rows) < total else None,
    }


async def record(session, survey_id, side):
    row = (
        await session.execute(
            select(FeedbackAnswer, Survey, Match, Plan)
            .join(Survey, Survey.id == FeedbackAnswer.survey_id)
            .join(Match, Match.id == Survey.match_id)
            .join(Plan, Plan.id == Match.plan_id)
            .where(
                FeedbackAnswer.survey_id == survey_id,
                FeedbackAnswer.participant_side == side,
                *access(),
            )
        )
    ).first()
    if not row:
        raise AppError(404, "REVIEW_NOT_FOUND", "Этот отзыв недоступен")
    return row


async def detail(session, actor, survey_id, side, request_id):
    await admin_permissions.require(session, actor, "moderation")
    answer, survey, match, plan = await record(session, survey_id, side)

    async def person(identity):
        profile = await session.get(Profile, identity)
        return {"id": str(identity), "name": profile.name if profile else "Анкета недоступна"}

    reports = (
        await session.scalars(
            select(Report)
            .where(
                or_(
                    Report.evidence["meeting_context"]["match_id"].astext == str(match.id),
                    Report.target_key.in_((f"match:{match.id}", f"chat:{match.id}")),
                    Report.plan_id == plan.id,
                )
            )
            .order_by(Report.created_at.desc())
            .limit(50)
        )
    ).all()
    events = (
        await session.scalars(
            select(MeetingEvent)
            .where(MeetingEvent.match_id == match.id)
            .order_by(MeetingEvent.created_at.desc())
            .limit(50)
        )
    ).all()
    notes = (
        await session.scalars(
            select(AdminAuditLog)
            .where(
                AdminAuditLog.target_ref == f"feedback:{survey.id}:{side}",
                AdminAuditLog.action == "admin_feedback_note",
            )
            .order_by(AdminAuditLog.occurred_at.desc())
            .limit(50)
        )
    ).all()
    decisions = (
        await session.scalars(
            select(ModerationDecision)
            .where(ModerationDecision.case_id.in_([r.case_id for r in reports if r.case_id]))
            .order_by(ModerationDecision.decided_at.desc())
            .limit(50)
        )
    ).all()
    result = {
        "survey_id": str(survey.id),
        "side": side,
        "match_id": str(match.id),
        "plan_id": str(plan.id),
        "plan_title": plan.title,
        "author": await person(match.author_id if side == "author" else match.responder_id),
        "subject": await person(match.responder_id if side == "author" else match.author_id),
        "rating": int(answer.rating),
        "comment": answer.comment,
        "submitted_at": answer.submitted_at,
        "updated_at": answer.updated_at,
        "meeting_starts_at": match.meeting_starts_at,
        "time_zone": match.meeting_time_zone,
        "place": match.meeting_place,
        "meeting_cancelled": plan.publication_status == "cancelled",
        "result": await meeting_feedback.review(session, match),
        "attention": answer.review_attention,
        "note": answer.review_note,
        "version": answer.review_version,
        "consent_version": answer.moderation_consent_version,
        "consented_at": answer.moderation_consented_at,
        "reports": [
            {"id": str(r.id), "state": r.state, "reason_code": r.reason_code} for r in reports
        ],
        "meeting_events": [
            {
                "id": str(e.id),
                "kind": e.kind,
                "actor_side": "author" if e.actor_id == match.author_id else "responder",
                "created_at": e.created_at,
                "details": e.details,
            }
            for e in events
        ],
        "report_decisions": [
            {"action": d.action, "reason": d.reason, "decided_at": d.decided_at} for d in decisions
        ],
        "notes": [
            {"created_at": n.occurred_at, "text": n.reason_code, "attention": n.new_status}
            for n in notes
        ],
    }
    await audit(session, actor, "admin_feedback_read", f"feedback:{survey.id}:{side}", request_id)
    await session.commit()
    return result


async def note(session, actor, survey_id, side, payload, request_id):
    await admin_permissions.require(session, actor, "moderation", write=True)
    _, survey, _, _ = await record(session, survey_id, side)
    await session.scalar(select(Survey).where(Survey.id == survey.id).with_for_update())
    answer, _, _, _ = await record(session, survey_id, side)
    await session.refresh(answer)
    if (answer.review_attention, answer.review_note or "") == (
        payload.attention,
        payload.note.strip(),
    ):
        return await detail(session, actor, survey_id, side, request_id)
    if answer.review_version != payload.expected_version:
        raise AppError(409, "REVIEW_VERSION_CONFLICT", "Отзыв изменился — открой его заново")
    if (answer.review_attention, answer.review_note or "") != (
        payload.attention,
        payload.note.strip(),
    ):
        answer.review_attention, answer.review_note = (
            payload.attention,
            payload.note.strip() or None,
        )
        answer.review_version += 1
        await audit(
            session,
            actor,
            "admin_feedback_note",
            f"feedback:{survey.id}:{side}",
            request_id,
            reason=payload.note.strip(),
            version=answer.review_version,
            status="attention" if payload.attention else "reviewed",
        )
        # Числовая оценка и пользовательский текст не копируются в журнал и не меняются.
    await session.commit()
    return await detail(session, actor, survey_id, side, request_id)
