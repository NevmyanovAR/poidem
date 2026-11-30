"""Minimize derived review/report audit copies for erased accounts.

Revision ID: 0018
Revises: 0017
"""

from alembic import op

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None


def upgrade():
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
    DO $$ DECLARE erased_id uuid;
    BEGIN
      FOR erased_id IN SELECT id FROM public.users WHERE erased_at IS NOT NULL LOOP
        PERFORM public.minimize_erased_audit(erased_id);
      END LOOP;
    END $$;
    """)


def downgrade():
    raise RuntimeError("Нельзя вернуть неограниченное хранение личных копий в аудите")
