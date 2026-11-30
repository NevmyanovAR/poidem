"""Управление договорённостями без удаления истории или повторного мэтча."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision = "0015"
down_revision = "0014"
branch_labels = depends_on = None


def upgrade():
    op.add_column("plans", sa.Column("cancellation", pg.JSONB(), nullable=True))
    op.add_column("plan_responses", sa.Column("terminal_reason", sa.Text(), nullable=True))
    op.add_column("matches", sa.Column("version", sa.Integer(), server_default="1", nullable=False))
    op.add_column("matches", sa.Column("original_conditions", pg.JSONB(), nullable=True))
    op.execute(
        "UPDATE matches SET original_conditions = jsonb_build_object("
        "'starts_at', meeting_starts_at, 'time_zone', meeting_time_zone, 'place', meeting_place)"
    )
    op.create_table(
        "meeting_events",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "plan_id", sa.Uuid(), sa.ForeignKey("plans.id", ondelete="RESTRICT"), nullable=False
        ),
        sa.Column("match_id", sa.Uuid(), sa.ForeignKey("matches.id", ondelete="RESTRICT")),
        sa.Column(
            "actor_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
        ),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("details", pg.JSONB(), nullable=False),
    )
    op.create_index(
        "ix_meeting_events_plan_created", "meeting_events", ["plan_id", "created_at", "id"]
    )
    op.create_table(
        "meeting_proposals",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "match_id", sa.Uuid(), sa.ForeignKey("matches.id", ondelete="RESTRICT"), nullable=False
        ),
        sa.Column(
            "actor_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
        ),
        sa.Column("state", sa.Text(), nullable=False, server_default="pending"),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("match_version", sa.Integer(), nullable=False),
        sa.Column("previous", pg.JSONB(), nullable=False),
        sa.Column("proposed", pg.JSONB(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(
            "state IN ('pending','accepted','rejected','expired','cancelled')", name="state_valid"
        ),
        sa.CheckConstraint("version > 0 AND match_version > 0", name="versions_positive"),
    )
    op.create_index(
        "uq_meeting_proposals_pending",
        "meeting_proposals",
        ["match_id"],
        unique=True,
        postgresql_where=sa.text("state = 'pending'"),
    )
    op.create_index(
        "ix_meeting_proposals_match_created", "meeting_proposals", ["match_id", "created_at", "id"]
    )
    op.execute(
        "GRANT SELECT, INSERT, UPDATE, DELETE ON meeting_events, meeting_proposals TO poidem_app"
    )


def downgrade():
    raise RuntimeError(
        "История договорённостей не удаляется автоматически; откат требует восстановления копии"
    )
