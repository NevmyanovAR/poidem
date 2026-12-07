"""D81: direct moderation and independent correction requirements."""

import sqlalchemy as sa
from alembic import op

revision = "0021"
down_revision = "0020"
branch_labels = depends_on = None


def upgrade():
    op.add_column(
        "moderation_cases", sa.Column("source", sa.Text(), nullable=False, server_default="report")
    )
    op.add_column(
        "moderation_cases", sa.Column("version", sa.Integer(), nullable=False, server_default="1")
    )
    op.add_column("moderation_decisions", sa.Column("internal_note", sa.Text()))
    op.add_column("moderation_decisions", sa.Column("command_id", sa.Uuid()))
    op.add_column("moderation_decisions", sa.Column("request_fingerprint", sa.Text()))
    op.create_unique_constraint(
        "uq_moderation_decision_command", "moderation_decisions", ["actor_id", "command_id"]
    )
    for column in (
        sa.Column("case_id", sa.Uuid(), sa.ForeignKey("moderation_cases.id")),
        sa.Column("action_code", sa.Text()),
        sa.Column("expires_at", sa.DateTime(timezone=True)),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("baseline_profile_version", sa.Integer()),
        sa.Column("baseline_photo_id", sa.Uuid()),
        sa.Column("baseline_photo_revision", sa.Integer()),
        sa.Column("submitted_profile_version", sa.Integer()),
        sa.Column("review_requested", sa.Boolean(), nullable=False, server_default="false"),
    ):
        op.add_column("user_restrictions", column)
    op.create_index("ix_user_restrictions_case_id", "user_restrictions", ["case_id"])
    op.create_index(
        "ix_user_restrictions_active_admin",
        "user_restrictions",
        ["user_id", "expires_at"],
        postgresql_where=sa.text("kind='administrative' AND lifted_at IS NULL"),
    )
    op.create_check_constraint(
        op.f("ck_user_restrictions_action_valid"),
        "user_restrictions",
        "action_code IS NULL OR (kind='administrative' AND case_id IS NOT NULL AND "
        "action_code IN ('warning','require_profile','require_photo','temporary_block',"
        "'permanent_block','hide_plan','legacy_lift','legacy_review'))",
    )
    op.create_check_constraint(
        op.f("ck_user_restrictions_expiry_valid"),
        "user_restrictions",
        "expires_at IS NULL OR expires_at > imposed_at",
    )
    op.create_check_constraint(
        op.f("ck_user_restrictions_version_positive"), "user_restrictions", "version > 0"
    )
    op.create_check_constraint(
        op.f("ck_moderation_cases_case_version_positive"), "moderation_cases", "version > 0"
    )

    op.execute("""
    CREATE OR REPLACE FUNCTION public.minimize_erased_audit(target uuid) RETURNS void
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
        UNION SELECT id::text FROM public.matches WHERE author_id=target OR responder_id=target
        UNION SELECT id::text FROM public.reports
          WHERE reporter_id=target OR reported_user_id=target
          OR plan_id IN (SELECT id FROM public.plans WHERE author_id=target)
        UNION SELECT id::text FROM public.moderation_cases
          WHERE target_user_id=target OR profile_user_id=target
          OR photo_id IN (SELECT id FROM public.photos WHERE owner_id=target)
          OR plan_id IN (SELECT id FROM public.plans WHERE author_id=target)
        UNION SELECT 'feedback:' || s.id::text || ':' ||
          CASE WHEN m.author_id=target THEN 'author' ELSE 'responder' END
          FROM public.surveys s JOIN public.matches m ON m.id=s.match_id
          WHERE m.author_id=target OR m.responder_id=target
      ) q;
      UPDATE public.admin_audit_log a
        SET reason_code='personal_data_erased', context_data='{}'::jsonb
      WHERE a.actor_id=target OR EXISTS(
        SELECT 1 FROM unnest(refs) r WHERE position(r IN a.target_ref)>0);
      UPDATE public.moderation_decisions d
        SET internal_note=NULL, request_fingerprint=NULL, reason='Личные данные удалены'
      WHERE d.actor_id=target OR d.case_id IN (
        SELECT c.id FROM public.moderation_cases c
          WHERE c.target_user_id=target OR c.profile_user_id=target
        OR c.photo_id IN (SELECT id FROM public.photos WHERE owner_id=target)
        OR c.plan_id IN (SELECT id FROM public.plans WHERE author_id=target)
      );
    END $$;
    REVOKE ALL ON FUNCTION public.minimize_erased_audit(uuid) FROM PUBLIC;
    GRANT EXECUTE ON FUNCTION public.minimize_erased_audit(uuid) TO poidem_app;
    DO $$ DECLARE erased_id uuid;
    BEGIN
      FOR erased_id IN SELECT id FROM public.users WHERE erased_at IS NOT NULL LOOP
        PERFORM public.minimize_erased_audit(erased_id);
      END LOOP;
    END $$;
    """)


def downgrade():
    raise RuntimeError("D81 audit privacy requires coordinated restore, not automatic downgrade")
