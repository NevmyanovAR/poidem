"""Договорённости D71: Plan → pair → Survey, один прежний Match, без санкций."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import select, tuple_, update

from poidem.api.errors import AppError
from poidem.db.models import (
    FeedbackAnswer,
    Match,
    MeetingEvent,
    MeetingProposal,
    NotificationJob,
    Plan,
    PlanResponse,
    Survey,
    SurveyRecipient,
)
from poidem.security.session import lock_actor
from poidem.services import connections, notifications, plans, safety, surveys
from poidem.services.plan_content import validate_content
from poidem.services.rate_limit import rate_limit


def conflict(message="Договорённость изменилась — открой подробности заново"):
    return AppError(409, "MEETING_CHANGED", message)


def conditions(match, plan):
    return {
        "starts_at": match.meeting_starts_at.isoformat(),
        "time_zone": match.meeting_time_zone,
        "place": match.meeting_place,
        "place_name": plan.place_name,
        "place_address": plan.place_address,
    }


def original(match, plan):
    return match.original_conditions or conditions(match, plan)


def cutoff(match, plan):
    # Первоначальное время остаётся в истории, но не запрещает следующий перенос.
    return match.meeting_starts_at


def proposal_dto(row, match, at):
    return {
        "id": str(row.id),
        "version": row.version,
        "state": "expired" if row.state == "pending" and row.expires_at <= at else row.state,
        "actor_side": "author" if row.actor_id == match.author_id else "responder",
        "previous": row.previous,
        "proposed": row.proposed,
        "expires_at": row.expires_at,
        "created_at": row.created_at,
    }


async def read(session, actor, match_id, cursor=None):
    match = await connections.match_record(session, actor, match_id)
    plan = await session.get(Plan, match.plan_id)
    at = plans.now()
    proposal = await session.scalar(
        select(MeetingProposal)
        .where(MeetingProposal.match_id == match.id)
        .order_by(MeetingProposal.created_at.desc(), MeetingProposal.id.desc())
        .limit(1)
    )
    query = select(MeetingEvent).where(MeetingEvent.match_id == match.id)
    if cursor:
        query = query.where(
            tuple_(MeetingEvent.created_at, MeetingEvent.id) < plans.decode_cursor(cursor)
        )
    events = list(
        (
            await session.scalars(
                query.order_by(MeetingEvent.created_at.desc(), MeetingEvent.id.desc()).limit(51)
            )
        ).all()
    )
    active = plan.publication_status != "cancelled"
    blocked = await safety.blocked(session, match.author_id, match.responder_id)
    eligible = (
        active
        and not blocked
        and at < cutoff(match, plan)
        and plan.moderation_status in plans.VISIBLE_MODERATION
    )
    pending = proposal and proposal.state == "pending" and proposal.expires_at > at
    reported = await session.scalar(
        select(MeetingEvent.id)
        .where(
            MeetingEvent.match_id == match.id,
            MeetingEvent.actor_id == actor.user_id,
            MeetingEvent.kind == "cannot_attend",
        )
        .limit(1)
    )
    return {
        "match_id": str(match.id),
        "version": match.version,
        "server_time": at,
        "current": conditions(match, plan),
        "original": original(match, plan),
        "cancellation": plan.cancellation,
        "late_cancellation_seconds": session.info.get("late_cancellation_seconds", 7200),
        "remaining_seconds": max(0, int((match.meeting_starts_at - at).total_seconds())),
        "allowed_actions": (["cancel"] if active and at < match.meeting_starts_at else [])
        + (["cannot_attend"] if active and at >= match.meeting_starts_at and not reported else [])
        + (["propose"] if eligible and not pending else [])
        + (
            ["accept_proposal", "decline_proposal"]
            if eligible and pending and proposal.actor_id != actor.user_id
            else []
        ),
        "proposal": proposal_dto(proposal, match, at) if proposal else None,
        "events": [
            {
                "id": str(e.id),
                "kind": e.kind,
                "actor_side": "author" if e.actor_id == match.author_id else "responder",
                "created_at": e.created_at,
                "details": e.details,
            }
            for e in events[:50]
        ],
        "next_cursor": plans.encode_cursor(events[49].created_at, events[49].id)
        if len(events) > 50
        else None,
    }


async def locked(session, actor, match_id):
    await lock_actor(session, actor, active=False)
    first = await connections.match_record(session, actor, match_id)
    plan = await session.scalar(
        select(Plan)
        .where(Plan.id == first.plan_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    match = await session.scalar(
        select(Match).where(Match.id == first.id).execution_options(populate_existing=True)
    )
    await safety.lock_pair(session, match.author_id, match.responder_id)
    if match.original_conditions is None:
        match.original_conditions = conditions(match, plan)
    return match, plan


async def event(session, actor, plan, match, kind, details):
    row = MeetingEvent(
        plan_id=plan.id,
        match_id=match.id if match else None,
        actor_id=actor.user_id,
        kind=kind,
        details=details,
        created_at=plans.now(),
    )
    session.add(row)
    await session.flush()
    return row


async def notify(session, row, recipients):
    for recipient in set(recipients) - {row.actor_id}:
        await notifications.enqueue(
            session,
            "meeting_" + row.kind,
            recipient,
            {"event_id": str(row.id)},
            f"meeting:{row.id}:{recipient}",
        )


async def suppress_obsolete(session, match):
    from poidem.services.meeting_reminders import suppress as suppress_reminder

    await suppress_reminder(session, match.id)
    survey = await session.scalar(
        select(Survey).where(Survey.match_id == match.id).with_for_update()
    )
    if survey:
        await session.execute(
            update(NotificationJob)
            .where(
                NotificationJob.kind == "post_meeting_survey",
                NotificationJob.entity_ref["survey_id"].astext == str(survey.id),
                NotificationJob.state.in_(("pending", "retry")),
            )
            .values(state="suppressed", safe_error_code="meeting_changed")
        )
        recipients = (
            await session.scalars(
                select(SurveyRecipient).where(SurveyRecipient.survey_id == survey.id)
            )
        ).all()
        for recipient in recipients:
            recipient.callback_token_hash = recipient.comment_prompt_message_id = None
    return survey


async def cancel_locked(session, actor, plan, match, payload):
    if plan.publication_status == "cancelled":
        return
    expected = match.version if match else plan.version
    if payload.expected_version != expected:
        raise conflict()
    at = plans.now()
    start = match.meeting_starts_at if match else plan.starts_at
    if start <= at:
        raise conflict(
            "Время встречи наступило — используй «Не смогу прийти» в подробностях встречи"
        )
    late = (start - at).total_seconds() <= session.info.get("late_cancellation_seconds", 7200)
    details = {
        "kind": "late" if late else "ordinary",
        "at": at.isoformat(),
        "actor_side": "author" if actor.user_id == plan.author_id else "responder",
        "original_starts_at": original(match, plan)["starts_at"]
        if match
        else plan.starts_at.isoformat(),
        "scheduled_starts_at": start.isoformat(),
        "reason": getattr(payload, "reason", None),
    }
    plan.cancellation, plan.publication_status, plan.archived_at = details, "cancelled", at
    plan.version += 1
    plan.updated_at = at
    waiting = list(
        (
            await session.scalars(
                select(PlanResponse).where(
                    PlanResponse.plan_id == plan.id, PlanResponse.status == "waiting"
                )
            )
        ).all()
    )
    for response in waiting:
        await safety.lock_pair(session, plan.author_id, response.responder_id)
        response.status, response.slot_no, response.decided_at = "closed", None, at
        response.terminal_reason, response.decision_actor_id = "cancelled", None
        response.version += 1
    if match:
        match.version += 1
        await suppress_obsolete(session, match)
        proposals = (
            await session.scalars(
                select(MeetingProposal).where(
                    MeetingProposal.match_id == match.id, MeetingProposal.state == "pending"
                )
            )
        ).all()
        for proposal in proposals:
            proposal.state, proposal.decided_at = "cancelled", at
            proposal.version += 1
    row = await event(session, actor, plan, match, "cancelled", details)
    await notify(
        session,
        row,
        [r.responder_id for r in waiting]
        + ([match.author_id, match.responder_id] if match else []),
    )


async def cancel(session, actor, match_id, payload):
    match, plan = await locked(session, actor, match_id)
    await cancel_locked(session, actor, plan, match, payload)
    await session.commit()
    return await read(session, actor, match_id)


async def cancel_plan(session, actor, plan_id, payload):
    await lock_actor(session, actor)
    plan = await session.scalar(
        select(Plan)
        .where(Plan.id == plan_id, Plan.author_id == actor.user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if not plan:
        raise connections.missing()
    match = await session.scalar(select(Match).where(Match.plan_id == plan_id))
    if match:
        raise conflict("Отменить согласованную встречу можно в её подробностях")
    if plan.publication_status not in ("draft", "published", "cancelled"):
        raise conflict()
    await cancel_locked(session, actor, plan, None, payload)
    await session.commit()
    return await plans.get_plan(session, actor, plan.id)


async def withdraw(session, actor, response_id, payload):
    await lock_actor(session, actor)
    first = await connections.response_record(session, actor, response_id)
    if first.responder_id != actor.user_id:
        raise connections.missing()
    plan = await session.scalar(
        select(Plan)
        .where(Plan.id == first.plan_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    response = await session.scalar(
        select(PlanResponse)
        .where(PlanResponse.id == first.id)
        .execution_options(populate_existing=True)
    )
    if response.terminal_reason == "withdrawn":
        return await connections.response_dto(session, actor, response)
    if response.status != "waiting" or response.version != payload.expected_version:
        raise conflict("Отклик уже рассмотрен — открой его результат")
    await safety.lock_pair(session, plan.author_id, actor.user_id)
    response.status, response.terminal_reason, response.slot_no = "closed", "withdrawn", None
    response.decided_at, response.version = plans.now(), response.version + 1
    await event(session, actor, plan, None, "response_withdrawn", {"response_id": str(response.id)})
    await session.commit()
    return await connections.response_dto(session, actor, response)


async def cannot_attend(session, actor, match_id, payload):
    match, plan = await locked(session, actor, match_id)
    existing = await session.scalar(
        select(MeetingEvent.id).where(
            MeetingEvent.match_id == match.id,
            MeetingEvent.actor_id == actor.user_id,
            MeetingEvent.kind == "cannot_attend",
        )
    )
    if existing:
        return await read(session, actor, match_id)
    if (
        plan.publication_status == "cancelled"
        or plans.now() < match.meeting_starts_at
        or match.version != payload.expected_version
    ):
        raise conflict()
    row = await event(
        session,
        actor,
        plan,
        match,
        "cannot_attend",
        {
            "reason": getattr(payload, "reason", None),
            "scheduled_starts_at": match.meeting_starts_at.isoformat(),
        },
    )
    match.version += 1
    await notify(session, row, [match.author_id, match.responder_id])
    await session.commit()
    return await read(session, actor, match_id)


async def expire(session, match):
    pending = await session.scalar(
        select(MeetingProposal).where(
            MeetingProposal.match_id == match.id, MeetingProposal.state == "pending"
        )
    )
    if pending and pending.expires_at <= plans.now():
        pending.state, pending.decided_at = "expired", plans.now()
        pending.version += 1
        await session.flush()
        return None
    return pending


async def propose(session, actor, match_id, payload):
    from poidem.services.restrictions import require_social

    await require_social(session, actor.user_id)
    match, plan = await locked(session, actor, match_id)
    await safety.require_interaction(session, match.author_id, match.responder_id)
    if (
        plan.publication_status == "cancelled"
        or plans.now() >= cutoff(match, plan)
        or plan.moderation_status not in plans.VISIBLE_MODERATION
    ):
        raise conflict("Предложить перенос можно до начала действующей и первоначальной встречи")
    if match.version != payload.expected_version or await expire(session, match):
        raise conflict("Договорённость изменилась или уже ожидается ответ на перенос")
    if payload.starts_at <= plans.now():
        raise AppError(422, "PLAN_DATE_PAST", "Новые дата и время должны быть в будущем")
    validate_content(
        title=plan.title,
        description=plan.description,
        place=f"{payload.place_name} · {payload.place_address}",
    )
    proposed = payload.model_dump(mode="json", exclude={"expected_version"})
    proposed["place"] = f"{payload.place_name} · {payload.place_address}"
    current = conditions(match, plan)
    if payload.starts_at == match.meeting_starts_at and all(
        proposed[key] == current[key]
        for key in ("time_zone", "place_name", "place_address", "place")
    ):
        raise conflict("Новые условия совпадают с действующими")
    await rate_limit(
        session,
        f"meeting-proposals:{actor.user_id}",
        session.info.get("meeting_proposals_per_minute", 3),
    )
    row = MeetingProposal(
        match_id=match.id,
        actor_id=actor.user_id,
        match_version=match.version,
        previous=conditions(match, plan),
        proposed=proposed,
        expires_at=min(plans.now() + timedelta(hours=24), cutoff(match, plan)),
    )
    session.add(row)
    await session.flush()
    saved = await event(
        session,
        actor,
        plan,
        match,
        "proposed",
        {"proposal_id": str(row.id), "previous": row.previous, "proposed": row.proposed},
    )
    await notify(session, saved, [match.author_id, match.responder_id])
    await session.commit()
    return await read(session, actor, match_id)


async def decide_proposal(session, actor, match_id, proposal_id, payload):
    match, plan = await locked(session, actor, match_id)
    await safety.require_interaction(session, match.author_id, match.responder_id)
    proposal = await session.get(MeetingProposal, proposal_id)
    if not proposal or proposal.match_id != match.id or proposal.actor_id == actor.user_id:
        raise connections.missing()
    target = "accepted" if payload.decision == "accept" else "rejected"
    if proposal.state == target:
        return await read(session, actor, match_id)
    at = plans.now()
    if (
        plan.publication_status == "cancelled"
        or at >= cutoff(match, plan)
        or proposal.state != "pending"
        or proposal.expires_at <= at
        or proposal.version != payload.expected_version
        or proposal.match_version != match.version
    ):
        raise conflict("Предложение уже недоступно — условия встречи не изменились")
    if target == "accepted":
        value = proposal.proposed
        starts = datetime.fromisoformat(value["starts_at"]).astimezone(UTC)
        if starts <= at:
            raise conflict("Предложенное время уже прошло")
        validate_content(title=plan.title, description=plan.description, place=value["place"])
        survey = await suppress_obsolete(session, match)
        if survey and await session.scalar(
            select(FeedbackAnswer.survey_id).where(FeedbackAnswer.survey_id == survey.id).limit(1)
        ):
            raise conflict("По встрече уже есть ответы — перенос не изменит их задним числом")
        if plan.place != value["place"] or (plan.place_name, plan.place_address) != (
            value["place_name"],
            value["place_address"],
        ):
            plan.place_revision += 1
            plan.place_review_version += 1
            plan.place_check_status = "pending"
            plan.place_checked_revision = plan.place_checked_by = plan.place_checked_at = (
                plan.place_check_reason
            ) = None
            plan.venue = None
            plan.place_policy_version = plans.PLACE_POLICY
        plan.starts_at, plan.time_zone, plan.place = starts, value["time_zone"], value["place"]
        plan.place_name, plan.place_address = value["place_name"], value["place_address"]
        plan.version += 1
        plan.updated_at = at
        match.meeting_starts_at, match.meeting_time_zone, match.meeting_place = (
            starts,
            value["time_zone"],
            value["place"],
        )
        match.version += 1
        if survey:
            survey.scheduled_at, survey.meeting_context_version = (
                starts + timedelta(hours=2),
                plan.version,
            )
            for side, user_id in (("author", match.author_id), ("responder", match.responder_id)):
                recipient = await session.get(SurveyRecipient, (survey.id, side))
                recipient.expires_at, recipient.delivery_state = surveys.deadline(match), "pending"
                await notifications.enqueue(
                    session,
                    "post_meeting_survey",
                    user_id,
                    {"survey_id": str(survey.id), "side": side, "context_version": plan.version},
                    f"survey:{survey.id}:{side}:reschedule:{plan.version}",
                    due_at=survey.scheduled_at,
                )
        from poidem.services.meeting_reminders import schedule as schedule_reminder

        await schedule_reminder(session, match)
    proposal.state, proposal.decided_at = target, at
    proposal.version += 1
    saved = await event(
        session,
        actor,
        plan,
        match,
        "reschedule_" + target,
        {
            "proposal_id": str(proposal.id),
            "previous": proposal.previous,
            "proposed": proposal.proposed,
        },
    )
    await notify(session, saved, [match.author_id, match.responder_id])
    await session.commit()
    return await read(session, actor, match_id)
