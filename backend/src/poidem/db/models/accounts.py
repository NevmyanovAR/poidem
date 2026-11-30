import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from poidem.db.base import Base, CreatedMixin, IdentityMixin
from poidem.db.models.common import state_type

if TYPE_CHECKING:
    from poidem.db.models.plans import Plan
    from poidem.db.models.profiles import Photo, Profile


class User(IdentityMixin, CreatedMixin, Base):
    __tablename__ = "users"
    __table_args__ = (
        Index("ix_users_created_id", "created_at", "id"),
        UniqueConstraint("telegram_user_id"),
        UniqueConstraint("id", "telegram_user_id", name="uq_users_id_telegram_user_id"),
        CheckConstraint("telegram_user_id > 0", name="telegram_id_positive"),
        CheckConstraint("version > 0", name="version_positive"),
        CheckConstraint(
            "(erased_at IS NULL AND telegram_user_id IS NOT NULL) OR "
            "(erased_at IS NOT NULL AND telegram_user_id IS NULL "
            "AND private_username IS NULL AND account_status = 'erased')",
            name="erasure_identity",
        ),
    )
    telegram_user_id: Mapped[int | None] = mapped_column(BigInteger)
    erased_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    private_username: Mapped[str | None] = mapped_column(Text)
    account_status: Mapped[str] = mapped_column(
        state_type("account_status", "active", "blocked", "erased"), server_default="active"
    )
    role_code: Mapped[str] = mapped_column(
        state_type("role_code", "user", "analyst", "moderator", "admin", "owner"),
        server_default="user",
    )
    version: Mapped[int] = mapped_column(server_default="1")
    moderation_notifications_enabled: Mapped[bool] = mapped_column(Boolean, server_default="false")
    moderation_notifications_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    profile: Mapped["Profile | None"] = relationship(viewonly=True, lazy="raise")
    plans: Mapped[list["Plan"]] = relationship(
        viewonly=True, lazy="raise", foreign_keys="Plan.author_id"
    )
    photos: Mapped[list["Photo"]] = relationship(viewonly=True, lazy="raise")


class AuthSession(IdentityMixin, Base):
    __tablename__ = "auth_sessions"
    __table_args__ = (
        CheckConstraint("length(token_hash) = 64", name="token_hash_length"),
        CheckConstraint("expires_at > authenticated_at", name="expiry_after_auth"),
        Index("ix_auth_sessions_user_expires", "user_id", "expires_at"),
    )
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    token_hash: Mapped[str] = mapped_column(Text, unique=True)
    csrf_token: Mapped[str] = mapped_column(Text)
    authenticated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
