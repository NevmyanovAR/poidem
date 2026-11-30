"""Staff opt-in for the existing Telegram outbox."""

import sqlalchemy as sa
from alembic import op

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "users",
        sa.Column(
            "moderation_notifications_enabled",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )
    op.add_column("users", sa.Column("moderation_notifications_since", sa.DateTime(timezone=True)))


def downgrade():
    op.drop_column("users", "moderation_notifications_since")
    op.drop_column("users", "moderation_notifications_enabled")
