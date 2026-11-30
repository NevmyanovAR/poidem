"""Восстановленный снимок не восстанавливает старый доступ и доставку."""

import asyncio
import importlib.util
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import select, update
from test_accounts import clients as clients
from test_meeting_management import matched
from test_plans import members as members

from poidem.db.models import AuthSession, NotificationJob, SurveyRecipient
from poidem.runtime import loop_factory

pytestmark = pytest.mark.database


def test_finalize_restore_revokes_access_and_suppresses_only_unfinished_jobs(
    members,
    api_settings,
    migration_engine,
):
    matched(members)
    module_path = Path(__file__).resolve().parents[2] / "deploy/ops/media.py"
    spec = importlib.util.spec_from_file_location("stage13_restore", module_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with migration_engine.begin() as connection:
        connection.execute(
            update(SurveyRecipient).values(
                callback_token_hash=None,
                comment_prompt_message_id=999,
            )
        )
        for state in ("leased", "retry", "sent", "failed", "suppressed"):
            at = datetime.now(UTC)
            connection.execute(
                NotificationJob.__table__.insert().values(
                    id=uuid.uuid4(),
                    kind="test-only",
                    recipient_id=uuid.UUID(members[0][1]["user"]["id"]),
                    entity_ref={},
                    dedupe_key=f"restore-test-{state}",
                    due_at=at,
                    next_attempt_at=at,
                    state=state,
                    lease_owner="synthetic" if state == "leased" else None,
                    lease_until=at + timedelta(seconds=10) if state == "leased" else None,
                    sent_at=at if state == "sent" else None,
                )
            )
    with asyncio.Runner(loop_factory=loop_factory) as runner:
        runner.run(module.finalize_restore(api_settings))
        runner.run(module.finalize_restore(api_settings))
    with migration_engine.connect() as connection:
        assert all(row is not None for row in connection.scalars(select(AuthSession.revoked_at)))
        assert all(
            row is None for row in connection.scalars(select(SurveyRecipient.callback_token_hash))
        )
        assert all(
            row is None
            for row in connection.scalars(select(SurveyRecipient.comment_prompt_message_id))
        )
        jobs = connection.execute(
            select(
                NotificationJob.state, NotificationJob.safe_error_code, NotificationJob.lease_owner
            )
        ).all()
        assert all(state not in ("pending", "retry", "leased") for state, _, _ in jobs)
        assert any(state == "sent" for state, _, _ in jobs)
        assert any(state == "failed" for state, _, _ in jobs)
        assert sum(reason == "backup_restore" for _, reason, _ in jobs) >= 2
        assert all(owner is None for _, _, owner in jobs)
