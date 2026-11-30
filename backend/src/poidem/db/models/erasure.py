"""Заявки на удаление и минимальная защита дневной квоты после регистрации."""

import uuid
from datetime import date, datetime

from sqlalchemy import CheckConstraint, Date, DateTime, ForeignKey, Index, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from poidem.db.base import Base, CreatedMixin, IdentityMixin
from poidem.db.models.common import state_type


class ErasureRequest(IdentityMixin, CreatedMixin, Base):
    __tablename__ = "erasure_requests"
    __table_args__ = (
        Index("ix_erasure_requests_state_created", "state", "created_at", "id"),
        Index(
            "uq_erasure_requests_active",
            "requester_id",
            unique=True,
            postgresql_where=text("state NOT IN ('completed','withdrawn')"),
        ),
        CheckConstraint("version > 0", name="version_positive"),
    )
    requester_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    state: Mapped[str] = mapped_column(
        state_type(
            "erasure_state",
            "requested",
            "reviewing",
            "clarification",
            "escalated",
            "processing",
            "completed",
            "withdrawn",
        ),
        server_default="requested",
    )
    version: Mapped[int] = mapped_column(server_default="1")
    assigned_to: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    reason: Mapped[str | None] = mapped_column(Text)
    hold_key: Mapped[str | None] = mapped_column(Text)
    cleanup_keys: Mapped[list] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    hold_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )


class ErasureEvent(IdentityMixin, CreatedMixin, Base):
    __tablename__ = "erasure_events"
    __table_args__ = (Index("ix_erasure_events_request_created", "request_id", "created_at"),)
    request_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("erasure_requests.id", ondelete="RESTRICT")
    )
    actor_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    state: Mapped[str] = mapped_column(Text)
    reason: Mapped[str | None] = mapped_column(Text)


class ErasureQuota(Base):
    __tablename__ = "erasure_quotas"
    __table_args__ = (CheckConstraint("used BETWEEN 0 AND 3", name="usage_range"),)
    identity_hash: Mapped[str] = mapped_column(Text, primary_key=True)
    quota_day: Mapped[date] = mapped_column(Date, primary_key=True)
    used: Mapped[int] = mapped_column(server_default="0")
