import uuid
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, field_validator

from poidem.api.routers.account import Authenticated, Session, WriteActor
from poidem.api.routers.admin_dashboard import request_id
from poidem.api.routers.plans import check_context
from poidem.services import feedback_moderation

router = APIRouter(
    prefix="/api/v1/admin/meeting-reviews",
    tags=["Отзывы для модерации"],
    dependencies=[Depends(check_context)],
)


class ReviewNote(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_version: StrictInt = Field(ge=1)
    attention: StrictBool
    note: str = Field(min_length=3, max_length=1000)

    @field_validator("note")
    @classmethod
    def clean(cls, value):
        if len(value.strip()) < 3:
            raise ValueError("Укажи внутренний комментарий")
        return value.strip()


@router.get("")
async def page(
    actor: Authenticated,
    session: Session,
    request: Request,
    rating: int | None = Query(None, ge=1, le=5),
    has_comment: bool | None = None,
    since: date | None = None,
    until: date | None = None,
    user: uuid.UUID | None = None,
    has_report: bool | None = None,
    meeting_state: Literal["active", "started", "cancelled"] | None = None,
    outcome: Literal["mutual_yes", "mutual_no", "conflicting", "insufficient", "no_data"]
    | None = None,
    attention: bool | None = None,
    offset: int = Query(0, ge=0, le=100000),
    limit: int = Query(25, ge=1, le=50),
):
    return await feedback_moderation.page(
        session,
        actor,
        request_id(request),
        rating=rating,
        has_comment=has_comment,
        since=since,
        until=until,
        user=user,
        has_report=has_report,
        meeting_state=meeting_state,
        outcome=outcome,
        attention=attention,
        offset=offset,
        limit=limit,
    )


@router.get("/{survey_id}/{side}")
async def detail(
    survey_id: uuid.UUID,
    side: Literal["author", "responder"],
    actor: Authenticated,
    session: Session,
    request: Request,
):
    return await feedback_moderation.detail(session, actor, survey_id, side, request_id(request))


@router.post("/{survey_id}/{side}/note")
async def note(
    survey_id: uuid.UUID,
    side: Literal["author", "responder"],
    payload: ReviewNote,
    actor: WriteActor,
    session: Session,
    request: Request,
):
    return await feedback_moderation.note(
        session, actor, survey_id, side, payload, request_id(request)
    )
