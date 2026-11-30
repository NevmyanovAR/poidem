"""D73: заявки на удаление, обезличенная сторона истории и сохранение квоты."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0017"
down_revision = "0016"
branch_labels = depends_on = None


def upgrade():
    op.add_column("users", sa.Column("erased_at", sa.DateTime(timezone=True)))
    op.alter_column("users", "telegram_user_id", nullable=True)
    op.drop_constraint(op.f("ck_users_account_status"), "users", type_="check")
    op.create_check_constraint(
        op.f("ck_users_account_status"), "users", "account_status IN ('active','blocked','erased')"
    )
    op.create_check_constraint(
        op.f("ck_users_erasure_identity"),
        "users",
        "(erased_at IS NULL AND telegram_user_id IS NOT NULL) OR "
        "(erased_at IS NOT NULL AND telegram_user_id IS NULL "
        "AND private_username IS NULL AND account_status = 'erased')",
    )
    op.add_column(
        "admin_audit_log",
        sa.Column(
            "context_data",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )
    op.create_table(
        "erasure_requests",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "requester_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("state", sa.String(13), nullable=False, server_default="requested"),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("assigned_to", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("reason", sa.Text()),
        sa.Column("hold_key", sa.Text()),
        sa.Column("hold_expires_at", sa.DateTime(timezone=True)),
        sa.Column(
            "cleanup_keys",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint("version > 0", name=op.f("ck_erasure_requests_version_positive")),
        sa.CheckConstraint(
            "state IN ('requested','reviewing','clarification','escalated',"
            "'processing','completed','withdrawn')",
            name=op.f("ck_erasure_requests_erasure_state"),
        ),
    )
    op.create_index(
        "ix_erasure_requests_state_created", "erasure_requests", ["state", "created_at", "id"]
    )
    op.create_index(
        "uq_erasure_requests_active",
        "erasure_requests",
        ["requester_id"],
        unique=True,
        postgresql_where=sa.text("state NOT IN ('completed','withdrawn')"),
    )
    op.create_table(
        "erasure_events",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "request_id",
            sa.Uuid(),
            sa.ForeignKey("erasure_requests.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "actor_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
        ),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("reason", sa.Text()),
    )
    op.create_index(
        "ix_erasure_events_request_created", "erasure_events", ["request_id", "created_at"]
    )
    op.create_table(
        "erasure_quotas",
        sa.Column("identity_hash", sa.Text(), primary_key=True),
        sa.Column("quota_day", sa.Date(), primary_key=True),
        sa.Column("used", sa.Integer(), nullable=False, server_default="0"),
        sa.CheckConstraint("used BETWEEN 0 AND 3", name=op.f("ck_erasure_quotas_usage_range")),
    )
    op.execute(
        "GRANT SELECT, INSERT, UPDATE, DELETE ON erasure_requests, erasure_events, "
        "erasure_quotas TO poidem_app"
    )
    # Единственное узкое исключение append-only: минимизация уже стёртого
    # аккаунта. Runtime по-прежнему не получает UPDATE/DELETE всего аудита.
    op.execute("""
    CREATE FUNCTION public.minimize_erased_audit(target uuid) RETURNS void
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public AS $$
    DECLARE refs text[];
    BEGIN
      IF NOT EXISTS(SELECT 1 FROM public.users WHERE id=target AND erased_at IS NOT NULL)
      THEN RAISE EXCEPTION 'Account is not erased'; END IF;
      SELECT array_agg(ref) INTO refs FROM (
        SELECT target::text AS ref
        UNION SELECT id::text FROM public.plans WHERE author_id=target
        UNION SELECT id::text FROM public.photos WHERE owner_id=target
        UNION SELECT id::text FROM public.photo_verifications WHERE user_id=target
        UNION SELECT id::text FROM public.reports
          WHERE reporter_id=target OR reported_user_id=target
      ) q;
      UPDATE public.admin_audit_log a
        SET reason_code='personal_data_erased', context_data='{}'::jsonb
      WHERE a.actor_id=target OR EXISTS(
        SELECT 1 FROM unnest(refs) r WHERE position(r IN a.target_ref)>0);
      UPDATE public.moderation_decisions d SET reason='Личные данные удалены'
      WHERE d.actor_id=target OR d.case_id IN (
        SELECT c.id FROM public.moderation_cases c
          WHERE c.target_user_id=target OR c.profile_user_id=target
        OR c.photo_id IN (SELECT id FROM public.photos WHERE owner_id=target)
        OR c.plan_id IN (SELECT id FROM public.plans WHERE author_id=target)
      );
    END $$;
    REVOKE ALL ON FUNCTION public.minimize_erased_audit(uuid) FROM PUBLIC;
    GRANT EXECUTE ON FUNCTION public.minimize_erased_audit(uuid) TO poidem_app;
    """)


def downgrade():
    raise RuntimeError("Обезличивание и историю заявок нельзя откатить восстановлением личности")
