import uuid

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import func, select

from poidem.api.routers.account import Authenticated, Session, WriteActor
from poidem.api.routers.plans import check_context
from poidem.db.models import AdminAuditLog, Photo, Plan, Profile, Report, UserRestriction
from poidem.schemas.moderation import Command, Impose, Resolve
from poidem.services import admin_permissions, candidates, photo_verification, restrictions
from poidem.services import moderation_actions as service

router = APIRouter(
    prefix="/api/v1", tags=["Решения модерации"], dependencies=[Depends(check_context)]
)


def request_id(request):
    return uuid.UUID(request.state.request_id)


@router.get("/me/moderation")
async def own(actor: Authenticated, session: Session):
    return await service.own(session, actor)


@router.post("/me/moderation/legacy-review")
async def legacy_review(payload: Command, actor: WriteActor, session: Session, request: Request):
    return await service.legacy_review(session, actor, payload, request_id(request))


@router.post("/me/moderation/{identity}/review")
async def review(
    identity: uuid.UUID, payload: Resolve, actor: WriteActor, session: Session, request: Request
):
    return await service.resolve(
        session, actor, identity, payload, request_id(request), own_request=True
    )


@router.get("/admin/moderation/users/{identity}")
async def user(
    identity: uuid.UUID,
    actor: Authenticated,
    session: Session,
    request: Request,
    plan_id: uuid.UUID | None = None,
):
    staff = await admin_permissions.require(session, actor, "moderation")
    target = await service.target_user(session, identity)
    profile = await session.get(Profile, identity)
    plan = await session.get(Plan, plan_id) if plan_id else None
    if plan_id and (not plan or plan.author_id != identity):
        raise service.missing()
    photo = await session.get(Photo, profile.photo_id) if profile else None
    public_where = (Plan.author_id == identity, Plan.publication_status == "published")
    public_plans = (
        await session.scalars(
            select(Plan).where(*public_where).order_by(Plan.created_at.desc(), Plan.id).limit(10)
        )
    ).all()
    cases = (
        await session.scalars(
            select(UserRestriction.case_id)
            .where(UserRestriction.user_id == identity, UserRestriction.case_id.is_not(None))
            .order_by(UserRestriction.imposed_at.desc())
        )
    ).all()
    self_action = actor.user_id == identity
    staff_action = target.role_code != "user" and staff.role_code != "owner"
    actions = (
        []
        if self_action or staff_action
        else ["warning", "require_profile", "temporary_block", "hide_plan"]
        + (["require_photo"] if photo_verification.enabled(request.app.state.settings) else [])
        + (["permanent_block"] if staff.role_code in ("admin", "owner") else [])
    )
    if (
        target.account_status == "blocked"
        and staff.role_code in ("admin", "owner")
        and not self_action
        and not staff_action
    ):
        actions.append("legacy_lift")
    session.add(
        AdminAuditLog(
            actor_id=actor.user_id,
            action="moderation.participant_read",
            target_ref=f"user:{identity}",
            reason_code="D81-context",
            request_id=request_id(request),
        )
    )
    result = {
        "user_id": str(identity),
        "version": target.version,
        "profile_version": profile.version if profile else None,
        "effective_restricted": target.account_status == "blocked"
        or await restrictions.blocked(session, identity),
        "plan": {"id": str(plan.id), "version": plan.version, "title": plan.title}
        if plan
        else None,
        "name": profile.name if profile else "Без анкеты",
        "age": profile.age if profile else None,
        "bio": profile.bio if profile else None,
        "photo_url": f"/api/v1/admin/moderation/users/{identity}/photo/{photo.id}"
        if photo and photo.owner_id == identity and photo.processing_status == "ready"
        else None,
        "allowed_actions": actions,
        "unavailable_reason": "Свой аккаунт рассматривает другой сотрудник"
        if self_action
        else "Решения в отношении сотрудников доступны только владельцу"
        if staff_action
        else None,
        "photo_requirement_unavailable_reason": None
        if photo_verification.enabled(request.app.state.settings)
        else "Проверка фото выключена или её условия ещё не утверждены. "
        "Требование подтвердить фото сейчас недоступно",
        "cases": [await service.detail(session, actor, case) for case in cases],
        "related_reports": await session.scalar(
            select(func.count())
            .select_from(Report)
            .where(
                (Report.reported_user_id == identity)
                | Report.plan_id.in_(select(Plan.id).where(Plan.author_id == identity))
            )
        ),
        "public_plans": [
            {"id": str(item.id), "title": item.title, "version": item.version}
            for item in public_plans
        ],
        "public_plan_count": await session.scalar(
            select(func.count()).select_from(Plan).where(*public_where)
        ),
    }
    await session.commit()
    return result


@router.get("/admin/moderation/users/{identity}/photo/{photo_id}")
async def image(
    identity: uuid.UUID,
    photo_id: uuid.UUID,
    actor: Authenticated,
    session: Session,
    request: Request,
):
    await admin_permissions.require(session, actor, "moderation")
    await service.target_user(session, identity)
    profile = await session.get(Profile, identity)
    photo = await session.get(Photo, photo_id)
    if (
        not profile
        or profile.photo_id != photo_id
        or not photo
        or photo.owner_id != identity
        or photo.processing_status != "ready"
    ):
        raise service.missing()
    content = await candidates.photo_content(photo, request.app.state.settings)
    session.add(
        AdminAuditLog(
            actor_id=actor.user_id,
            action="moderation.participant_photo_read",
            target_ref=f"user:{identity}",
            reason_code="D81-context",
            request_id=request_id(request),
        )
    )
    await session.commit()
    return Response(
        content,
        media_type="image/jpeg",
        headers={
            "Cache-Control": "no-store",
            "Vary": "Cookie",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post("/admin/moderation/users/{identity}/actions")
async def impose(
    identity: uuid.UUID, payload: Impose, actor: WriteActor, session: Session, request: Request
):
    return await service.impose(
        session, actor, identity, payload, request.app.state.settings, request_id(request)
    )


@router.get("/admin/moderation/cases/{identity}")
async def detail(identity: uuid.UUID, actor: Authenticated, session: Session, request: Request):
    result = await service.detail(session, actor, identity)
    session.add(
        AdminAuditLog(
            actor_id=actor.user_id,
            action="moderation.case_read",
            target_ref=f"case:{identity}",
            reason_code="D81-context",
            request_id=request_id(request),
        )
    )
    await session.commit()
    return result


@router.post("/admin/moderation/restrictions/{identity}/resolve")
async def resolve(
    identity: uuid.UUID, payload: Resolve, actor: WriteActor, session: Session, request: Request
):
    return await service.resolve(session, actor, identity, payload, request_id(request))
