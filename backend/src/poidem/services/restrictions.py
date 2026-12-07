"""D81 independent administrative restrictions. No destructive status propagation."""

from sqlalchemy import and_, or_, select, text

from poidem.api.errors import AppError
from poidem.db.models import UserRestriction

# Shared for HTTP writes/delivery, exclusive for moderation commands. Acquired before row locks.
ACCESS_LOCK = 682062091081


async def access_lock(session, *, exclusive=False):
    function = "pg_advisory_xact_lock" if exclusive else "pg_advisory_xact_lock_shared"
    await session.execute(text(f"SELECT {function}(:key)"), {"key": ACCESS_LOCK})


def active(at):
    return and_(
        UserRestriction.kind == "administrative",
        UserRestriction.lifted_at.is_(None),
        or_(UserRestriction.expires_at.is_(None), UserRestriction.expires_at > at),
    )


def blocked_expression(identity, at=None):
    from poidem.services.plans import now

    return (
        select(UserRestriction.id)
        .where(
            UserRestriction.user_id == identity,
            active(at or now()),
            or_(
                UserRestriction.action_code.is_(None),
                UserRestriction.action_code.in_(
                    ("require_profile", "require_photo", "temporary_block", "permanent_block")
                ),
            ),
        )
        .exists()
    )


def hidden_plan(identity, at=None):
    from poidem.db.models import ModerationCase
    from poidem.services.plans import now

    return (
        select(UserRestriction.id)
        .join(ModerationCase, ModerationCase.id == UserRestriction.case_id)
        .where(
            ModerationCase.plan_id == identity,
            active(at or now()),
            UserRestriction.action_code == "hide_plan",
        )
        .exists()
    )


async def blocked(session, identity):
    return bool(await session.scalar(select(blocked_expression(identity))))


async def require_social(session, *identities):
    from poidem.db.models import User

    for identity in sorted(set(identities)):
        user = await session.get(User, identity)
        if not user or user.account_status != "active" or await blocked(session, identity):
            raise AppError(
                403,
                "MODERATION_RESTRICTED",
                "Участник временно недоступен. "
                "Статус и необходимые действия доступны в настройках аккаунта",
            )
