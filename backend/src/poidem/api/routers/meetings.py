import uuid

from fastapi import APIRouter, Depends, Query

from poidem.api.routers.account import Authenticated, Session, WriteActor
from poidem.api.routers.plans import check_context
from poidem.schemas.meetings import MeetingCommand, ProposalDecision, ProposalWrite
from poidem.services import meetings

router = APIRouter(prefix="/api/v1", tags=["Договорённости"], dependencies=[Depends(check_context)])


@router.get("/matches/{match_id}/meeting")
async def detail(
    match_id: uuid.UUID,
    actor: Authenticated,
    session: Session,
    cursor: str | None = Query(None, max_length=512),
):
    return await meetings.read(session, actor, match_id, cursor)


@router.post("/matches/{match_id}/cancel")
async def cancel(match_id: uuid.UUID, payload: MeetingCommand, actor: WriteActor, session: Session):
    return await meetings.cancel(session, actor, match_id, payload)


@router.post("/matches/{match_id}/cannot-attend")
async def cannot_attend(
    match_id: uuid.UUID, payload: MeetingCommand, actor: WriteActor, session: Session
):
    return await meetings.cannot_attend(session, actor, match_id, payload)


@router.post("/responses/{response_id}/withdraw")
async def withdraw(
    response_id: uuid.UUID, payload: MeetingCommand, actor: WriteActor, session: Session
):
    return {"response": await meetings.withdraw(session, actor, response_id, payload)}


@router.post("/matches/{match_id}/proposals")
async def propose(match_id: uuid.UUID, payload: ProposalWrite, actor: WriteActor, session: Session):
    return await meetings.propose(session, actor, match_id, payload)


@router.post("/matches/{match_id}/proposals/{proposal_id}/decision")
async def decide(
    match_id: uuid.UUID,
    proposal_id: uuid.UUID,
    payload: ProposalDecision,
    actor: WriteActor,
    session: Session,
):
    return await meetings.decide_proposal(session, actor, match_id, proposal_id, payload)
