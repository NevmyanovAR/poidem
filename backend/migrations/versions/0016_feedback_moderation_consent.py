"""Новые отзывы с информированием; старые навсегда остаются приватными."""

import sqlalchemy as sa
from alembic import op

revision = "0016"
down_revision = "0015"
branch_labels = depends_on = None


def upgrade():
    # Backfill не создаёт согласие и не раскрывает прежние комментарии.
    op.add_column(
        "feedback_answers",
        sa.Column("legacy_private", sa.Boolean(), nullable=False, server_default=sa.true()),
    )
    op.alter_column("feedback_answers", "legacy_private", server_default=sa.false())
    op.add_column("feedback_answers", sa.Column("moderation_consent_version", sa.Text()))
    op.add_column(
        "feedback_answers", sa.Column("moderation_consented_at", sa.DateTime(timezone=True))
    )
    op.add_column(
        "feedback_answers",
        sa.Column("review_attention", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column("feedback_answers", sa.Column("review_note", sa.Text()))
    op.add_column(
        "feedback_answers",
        sa.Column("review_version", sa.Integer(), nullable=False, server_default="1"),
    )


def downgrade():
    raise RuntimeError("Условия доступа и история отзывов не удаляются автоматически")
