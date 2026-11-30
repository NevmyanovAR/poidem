import base64
import uuid
from datetime import datetime
from typing import Literal

import anyio
from fastapi import APIRouter, Depends, Query, Request, Response

from poidem.api.errors import AppError
from poidem.api.routers.account import Authenticated, Session, WriteActor
from poidem.api.routers.admin_dashboard import request_id
from poidem.api.routers.plans import check_context
from poidem.db.models import AdminAuditLog, ErasureRequest
from poidem.schemas.erasure import (
    ErasureCreate,
    ErasureDecision,
    ErasureOwnAction,
    ErasureReceiptRead,
)
from poidem.services import admin_permissions, erasure_journal, erasure_requests, plans

router = APIRouter(
    prefix="/api/v1", tags=["account-erasure"], dependencies=[Depends(check_context)]
)
public_router = APIRouter(prefix="/api/v1", tags=["account-erasure-status"])


@router.get("/me/deletion-request")
async def own(actor: Authenticated, session: Session, request: Request):
    return await erasure_requests.own(session, actor, request.app.state.settings)


@router.post("/me/deletion-request")
async def create(payload: ErasureCreate, actor: WriteActor, session: Session, request: Request):
    return await erasure_requests.create(session, actor, request.app.state.settings)


@router.post("/me/deletion-request/{identity}/action")
async def own_action(
    identity: uuid.UUID,
    payload: ErasureOwnAction,
    actor: WriteActor,
    session: Session,
    request: Request,
):
    return await erasure_requests.own_action(
        session, actor, identity, payload, request.app.state.settings
    )


@public_router.post("/account-deletion/status")
async def status(payload: ErasureReceiptRead, session: Session, request: Request):
    # Capability передаётся в теле, не в URL/логах; без имён, Telegram ID и фото.
    return await erasure_requests.receipt(session, payload.token, request.app.state.settings)


@router.get("/admin/erasure-requests")
async def listing(
    actor: Authenticated,
    session: Session,
    request: Request,
    state: Literal[
        "requested",
        "reviewing",
        "clarification",
        "escalated",
        "processing",
        "completed",
        "withdrawn",
    ]
    | None = None,
    offset: int = Query(0, ge=0, le=100000),
    limit: int = Query(20, ge=1, le=50),
):
    return await erasure_requests.listing(session, actor, state, offset, limit, request_id(request))


@router.get("/admin/erasure-requests/{identity}")
async def detail(identity: uuid.UUID, actor: Authenticated, session: Session, request: Request):
    return await erasure_requests.detail(
        session, actor, identity, request_id(request), request.app.state.settings
    )


@router.post("/admin/erasure-requests/{identity}/action")
async def decide(
    identity: uuid.UUID,
    payload: ErasureDecision,
    actor: WriteActor,
    session: Session,
    request: Request,
):
    return await erasure_requests.decision(
        session,
        actor,
        identity,
        payload,
        request_id(request),
        request.app.state.settings,
        request.app.state.database,
    )


async def held(session, actor, identity, request):
    await admin_permissions.require(session, actor, "moderation")
    row = await session.get(ErasureRequest, identity)
    if not row or not row.hold_key or row.hold_expires_at <= plans.now():
        raise AppError(404, "ERASURE_HOLD_EXPIRED", "Срок закрытой карточки истёк")
    settings = request.app.state.settings
    try:
        data = await anyio.to_thread.run_sync(
            lambda: erasure_journal.read_hold(settings, row.hold_key)
        )
    except OSError:
        raise AppError(404, "ERASURE_HOLD_UNAVAILABLE", "Закрытая карточка недоступна") from None
    if datetime.fromisoformat(data["expires_at"]) <= plans.now():
        raise AppError(404, "ERASURE_HOLD_EXPIRED", "Срок закрытой карточки истёк")
    session.add(
        AdminAuditLog(
            actor_id=actor.user_id,
            action="erasure_hold_read",
            target_ref=f"user:{row.requester_id}:erasure:{row.id}",
            reason_code="D73-retained-profile",
            request_id=request_id(request),
        )
    )
    await session.commit()
    return data


@router.get("/admin/erasure-requests/{identity}/retained-profile")
async def retained(identity: uuid.UUID, actor: Authenticated, session: Session, request: Request):
    data = await held(session, actor, identity, request)
    return {
        "name": data["name"],
        "profile": data["profile"],
        "expires_at": data["expires_at"],
        "label": "Аккаунт удалён",
        "photo_url": f"/api/v1/admin/erasure-requests/{identity}/retained-photo"
        if data.get("photo")
        else None,
    }


@router.get("/admin/erasure-requests/{identity}/retained-photo")
async def retained_photo(
    identity: uuid.UUID, actor: Authenticated, session: Session, request: Request
):
    data = await held(session, actor, identity, request)
    if not data.get("photo"):
        raise AppError(404, "ERASURE_PHOTO_UNAVAILABLE", "Фото недоступно")
    return Response(base64.b64decode(data["photo"], validate=True), media_type="image/jpeg")
