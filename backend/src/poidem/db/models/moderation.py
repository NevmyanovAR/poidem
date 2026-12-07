import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from poidem.db.base import Base, CreatedMixin, IdentityMixin
from poidem.db.models.common import state_type


class ModerationCase(IdentityMixin, CreatedMixin, Base):
    __tablename__ = "moderation_cases"
    __table_args__ = (
        CheckConstraint(
            "num_nonnulls(target_user_id, profile_user_id, photo_id, plan_id) = 1",
            name="exactly_one_target",
        ),
        CheckConstraint("object_version > 0", name="version_positive"),
        CheckConstraint("version > 0", name="case_version_positive"),
        Index("ix_moderation_cases_state_created", "state", "created_at"),
    )
    target_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), index=True
    )
    profile_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("profiles.user_id", ondelete="RESTRICT"), index=True
    )
    photo_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("photos.id", ondelete="RESTRICT"), index=True
    )
    plan_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("plans.id", ondelete="RESTRICT"), index=True
    )
    object_version: Mapped[int]
    workflow_version: Mapped[str] = mapped_column(Text)
    source: Mapped[str] = mapped_column(Text, server_default="report")
    version: Mapped[int] = mapped_column(server_default="1")
    state: Mapped[str] = mapped_column(
        state_type("case_state", "pending", "approved", "rejected", "blocked"),
        server_default="pending",
    )


class ModerationDecision(IdentityMixin, Base):
    __tablename__ = "moderation_decisions"
    __table_args__ = (
        CheckConstraint("object_version > 0", name="version_positive"),
        UniqueConstraint("actor_id", "command_id", name="uq_moderation_decision_command"),
    )
    case_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("moderation_cases.id", ondelete="RESTRICT"), index=True
    )
    actor_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), index=True
    )
    step_key: Mapped[str] = mapped_column(Text)
    action: Mapped[str] = mapped_column(Text)
    reason: Mapped[str] = mapped_column(Text)
    internal_note: Mapped[str | None] = mapped_column(Text)
    command_id: Mapped[uuid.UUID | None]
    request_fingerprint: Mapped[str | None] = mapped_column(Text)
    object_version: Mapped[int]
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Report(IdentityMixin, CreatedMixin, Base):
    __tablename__ = "reports"
    __table_args__ = (
        CheckConstraint("num_nonnulls(reported_user_id, plan_id) = 1", name="exactly_one_target"),
        Index("ix_reports_state_created", "state", "created_at"),
        UniqueConstraint("reporter_id", "target_key", name="uq_reports_reporter_target"),
    )
    reporter_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), index=True
    )
    reported_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), index=True
    )
    plan_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("plans.id", ondelete="RESTRICT"), index=True
    )
    reason_code: Mapped[str] = mapped_column(Text)
    comment: Mapped[str | None] = mapped_column(Text)
    target_key: Mapped[str | None] = mapped_column(Text)
    target_type: Mapped[str] = mapped_column(Text, server_default="legacy")
    case_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("moderation_cases.id", ondelete="RESTRICT"), index=True
    )
    # Только разрешённый контекст, а не свободный доступ к переписке.
    evidence: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    state: Mapped[str] = mapped_column(
        state_type("report_state", "pending", "reviewed"), server_default="pending"
    )


class UserRestriction(IdentityMixin, Base):
    __tablename__ = "user_restrictions"
    __table_args__ = (
        CheckConstraint("(lifted_at IS NULL) = (lifted_by IS NULL)", name="lift_pair"),
        CheckConstraint("lifted_at IS NULL OR lifted_at >= imposed_at", name="lift_after_impose"),
        CheckConstraint("kind IN ('administrative','personal')", name="kind_valid"),
        CheckConstraint(
            "action_code IS NULL OR (kind='administrative' AND case_id IS NOT NULL AND "
            "action_code IN ('warning','require_profile','require_photo','temporary_block',"
            "'permanent_block','hide_plan','legacy_lift','legacy_review'))",
            name="action_valid",
        ),
        CheckConstraint("expires_at IS NULL OR expires_at > imposed_at", name="expiry_valid"),
        CheckConstraint("version > 0", name="version_positive"),
        CheckConstraint("kind <> 'personal' OR user_id <> imposed_by", name="personal_not_self"),
        Index(
            "uq_personal_block_active",
            "imposed_by",
            "user_id",
            unique=True,
            postgresql_where=text("kind = 'personal' AND lifted_at IS NULL"),
        ),
        Index(
            "ix_user_restrictions_active_admin",
            "user_id",
            "expires_at",
            postgresql_where=text("kind='administrative' AND lifted_at IS NULL"),
        ),
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), index=True
    )
    imposed_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    reason: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(Text, server_default="administrative")
    imposed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    lifted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lifted_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    case_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("moderation_cases.id"), index=True)
    action_code: Mapped[str | None] = mapped_column(Text)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    version: Mapped[int] = mapped_column(server_default="1")
    baseline_profile_version: Mapped[int | None]
    baseline_photo_id: Mapped[uuid.UUID | None]
    baseline_photo_revision: Mapped[int | None]
    submitted_profile_version: Mapped[int | None]
    review_requested: Mapped[bool] = mapped_column(Boolean, server_default="false")
