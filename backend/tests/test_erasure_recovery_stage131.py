"""D73: совместная история, квоты и fail-closed восстановление настоящей PostgreSQL."""

import uuid

import pytest
from bot_helpers import run
from cryptography.fernet import InvalidToken
from sqlalchemy import select, text, update
from test_accounts import clients as clients
from test_accounts import headers, login
from test_chat_archive import send
from test_erasure_safety_stage131 import staff_member
from test_erasure_stage131 import execute, request_removal
from test_meeting_management import matched
from test_plans import members as members
from test_safety import context, report

from poidem.db.models import AdminAuditLog, AuthSession, Photo, Profile, Report, User
from poidem.services import erasure_journal as journal
from poidem.services import erasure_recovery as recovery

pytestmark = pytest.mark.database


def test_cancelled_own_plan_is_also_minimized(members, clients, migration_engine):
    from test_connections import published

    from poidem.db.models import Plan

    a, aa = members[0]
    plan = published(members)
    assert (
        a.post(
            f"/api/v1/plans/{plan['id']}/cancel",
            json={"expected_version": plan["version"]},
            headers=headers(aa),
        ).status_code
        == 200
    )
    staff = staff_member(clients, migration_engine)
    request = request_removal(members[0]) | {"user_id": aa["user"]["id"]}
    assert execute(staff, request).json()["state"] == "completed"
    with migration_engine.connect() as conn:
        saved = (
            conn.execute(select(Plan.__table__).where(Plan.id == uuid.UUID(plan["id"])))
            .mappings()
            .one()
        )
        assert saved["title"] == "План удалённого пользователя"
        assert saved["place"] == "Место удалено"


def test_file_failure_is_processing_and_explicit_retry_finishes(
    members, clients, migration_engine, api_settings, monkeypatch
):
    from pathlib import Path

    staff = staff_member(clients, migration_engine)
    request = request_removal(members[0]) | {"user_id": members[0][1]["user"]["id"]}
    original = Path.unlink

    def unavailable(path, *args, **kwargs):
        if path.parent == api_settings.media_root and path.suffix == ".jpg":
            raise OSError("Synthetic media failure")
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", unavailable)
    result = execute(staff, request)
    assert result.status_code == 200 and result.json()["state"] == "processing"
    assert members[0][0].get("/api/v1/me").status_code == 401
    monkeypatch.setattr(Path, "unlink", original)
    retry = execute(staff, result.json())
    assert retry.status_code == 200 and retry.json()["state"] == "completed"
    with migration_engine.connect() as conn:
        assert conn.scalar(select(AdminAuditLog.id).where(AdminAuditLog.action == "erasure_retry"))


def test_erasure_removes_own_review_and_preserves_peer_review(
    members, clients, migration_engine, monkeypatch
):
    from test_meeting_feedback import answer

    from poidem.db.models import FeedbackAnswer, Survey
    from poidem.services import plans

    _, match = matched(members)
    with migration_engine.connect() as conn:
        opens = conn.scalar(select(Survey.scheduled_at))
    monkeypatch.setattr(plans, "now", lambda: opens)
    for member in members:
        result = answer(member, match["id"], comment="Собственный синтетический отзыв")
        assert result.status_code == 200, result.text
    staff = staff_member(clients, migration_engine)
    with migration_engine.connect() as conn:
        survey_id = conn.scalar(select(Survey.id))
    for side in ("author", "responder"):
        review = staff[0].get(f"/api/v1/admin/meeting-reviews/{survey_id}/{side}")
        assert review.status_code == 200, review.text
        noted = staff[0].post(
            f"/api/v1/admin/meeting-reviews/{survey_id}/{side}/note",
            headers=headers(staff[1]),
            json={
                "expected_version": review.json()["version"],
                "attention": False,
                "note": f"Synthetic private {side} note",
            },
        )
        assert noted.status_code == 200, noted.text
    request = request_removal(members[0]) | {"user_id": members[0][1]["user"]["id"]}
    assert execute(staff, request).json()["state"] == "completed"
    with migration_engine.connect() as conn:
        assert list(conn.scalars(select(FeedbackAnswer.participant_side))) == ["responder"]
        notes = dict(
            conn.execute(
                select(AdminAuditLog.target_ref, AdminAuditLog.reason_code).where(
                    AdminAuditLog.action == "admin_feedback_note"
                )
            ).all()
        )
        assert notes[f"feedback:{survey_id}:author"] == "personal_data_erased"
        assert notes[f"feedback:{survey_id}:responder"] == "Synthetic private responder note"
    own = members[1][0].get(f"/api/v1/matches/{match['id']}/survey").json()["own_answer"]
    assert own["comment"] == "Собственный синтетический отзыв"


def test_peer_history_and_complaint_evidence_remove_only_deleted_side(
    members, clients, migration_engine
):
    _, match = matched(members)
    (a, aa), (b, bb) = members
    assert send(a, aa, match["id"], "Личный текст удаляемой стороны").status_code == 201
    assert send(b, bb, match["id"], "Собственный текст второго участника").status_code == 201
    complaint = report(b, bb, context(match["id"], "chat", "match"))
    assert complaint.status_code == 201, complaint.text
    staff = staff_member(clients, migration_engine)
    row = request_removal(members[0]) | {"user_id": aa["user"]["id"]}
    result = execute(staff, row)
    assert result.status_code == 200, result.text
    messages = b.get(f"/api/v1/matches/{match['id']}/messages")
    assert messages.status_code == 200, messages.text
    assert "Собственный текст второго участника" in messages.text
    assert "Личный текст удаляемой стороны" not in messages.text
    assert "Сообщение удалено" in messages.text
    assert b.get(f"/api/v1/matches/{match['id']}/chat").json()["can_send"] is False
    assert send(b, bb, match["id"]).status_code == 403
    archive = b.get("/api/v1/me/activity?scope=archive").json()
    participants = archive["items"][0]["match"]["participants"]
    assert any(
        participant["deleted"] and participant["profile"] is None for participant in participants
    )
    with migration_engine.connect() as conn:
        evidence = conn.scalar(select(Report.evidence))
        assert "Личный текст удаляемой стороны" not in str(evidence)
        assert "Собственный текст второго участника" in str(evidence)


def test_deleted_registration_cannot_reset_moscow_daily_quota(members, clients, migration_engine):
    from test_connections import published

    published(members)
    a, aa = members[0]
    assert a.get("/api/v1/me/quotas").json()["remaining"] == 2
    staff = staff_member(clients, migration_engine)
    row = request_removal(members[0]) | {"user_id": aa["user"]["id"]}
    assert execute(staff, row).status_code == 200
    fresh = login(a, 101)
    assert fresh["user"]["id"] != aa["user"]["id"]
    assert a.get("/api/v1/me/quotas").json()["remaining"] == 2


def test_runtime_restore_gate_requires_current_receipts_and_matching_proof(
    members, clients, migration_engine, api_settings
):
    reference = recovery.reference(api_settings)
    staff = staff_member(clients, migration_engine)
    a, aa = members[0]
    identity = uuid.UUID(aa["user"]["id"])
    with migration_engine.connect() as conn:
        originals = {
            model: [
                dict(row)
                for row in conn.execute(select(model.__table__).where(field == identity)).mappings()
            ]
            for model, field in (
                (User, User.id),
                (Profile, Profile.user_id),
                (Photo, Photo.owner_id),
                (AuthSession, AuthSession.user_id),
            )
        }
    old_photo = originals[Photo][0]
    content = (api_settings.media_root / old_photo["storage_key"]).read_bytes()
    row = request_removal(members[0]) | {"user_id": str(identity)}
    assert execute(staff, row).json()["state"] == "completed"
    # Имитируем старую копию отдельными SQL-записями; полный pg_dump/restore — отдельный drill.
    with migration_engine.begin() as conn:
        old_user = dict(originals[User][0])
        old_user.pop("id")
        conn.execute(update(User).where(User.id == identity).values(**old_user))
        for model in (Photo, Profile, AuthSession):
            conn.execute(model.__table__.insert(), originals[model])
    path = api_settings.media_root / old_photo["storage_key"]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)

    async def check(db, *_):
        async with db.sessions() as session:
            await recovery.mark_restored(session)
            await session.commit()
        with pytest.raises(RuntimeError):
            await recovery.runtime_guard(db, api_settings)
        with pytest.raises(RuntimeError):
            await recovery.runtime_guard(db, api_settings, bot=True)
        with pytest.raises(ValueError):
            await recovery.reconcile(db, api_settings, reference)
        result = await recovery.reconcile(db, api_settings, reference, confirmed_current=True)
        assert result["reconciled"] and not result["api_or_bot_started"]
        await recovery.runtime_guard(db, api_settings)
        await recovery.runtime_guard(db, api_settings, bot=True)
        recovery.proof_path(api_settings).write_bytes(b"damaged-test-proof")
        with pytest.raises(InvalidToken):
            await recovery.runtime_guard(db, api_settings)

    run(api_settings, check)
    assert not path.exists()
    assert a.get("/api/v1/me").status_code == 401
    assert members[1][0].get("/api/v1/me").status_code == 200


def test_missing_or_modified_receipt_never_passes_verification(
    members, clients, migration_engine, api_settings
):
    staff = staff_member(clients, migration_engine)
    row = request_removal(members[0]) | {"user_id": members[0][1]["user"]["id"]}
    assert execute(staff, row).status_code == 200
    path = api_settings.erasure_journal_root / (row["id"] + ".receipt")
    path.write_bytes(b"damaged-synthetic-receipt")
    with pytest.raises(ValueError):
        journal.read(api_settings)
    with pytest.raises(ValueError):
        journal.repair_index(api_settings, confirmed=True)


def test_authenticated_stale_journal_cannot_omit_known_erasure(
    members, clients, migration_engine, api_settings, monkeypatch
):
    original_root = api_settings.erasure_journal_root
    anchor = original_root / ".anchor"
    old_anchor = anchor.read_bytes()
    staff = staff_member(clients, migration_engine)
    first = request_removal(members[0]) | {"user_id": members[0][1]["user"]["id"]}
    assert execute(staff, first).json()["state"] == "completed"

    stale_root = original_root.parent / "stale-authenticated-journal"
    stale_root.mkdir(mode=0o700)
    (stale_root / ".anchor").write_bytes(old_anchor)
    monkeypatch.setattr(api_settings, "erasure_journal_root", stale_root)
    assert journal.read(api_settings)[1] == []
    with pytest.raises(ValueError, match="known completed erasures"):
        recovery.reference(api_settings)

    async def check(db, *_):
        with pytest.raises(ValueError, match="known completed erasures"):
            await recovery.verify_rows(db, api_settings, [])

    run(api_settings, check)
    second = request_removal(members[1]) | {"user_id": members[1][1]["user"]["id"]}
    assert execute(staff, second).status_code == 500
    assert members[1][0].get("/api/v1/me").status_code == 200


def test_runtime_cannot_modify_audit_or_minimize_live_account(
    members, migration_engine, api_settings
):
    from sqlalchemy.exc import DBAPIError

    async def check(db, *_):
        async with db.sessions() as session:
            with pytest.raises(DBAPIError):
                await session.execute(update(AdminAuditLog).values(reason_code="not-permitted"))
            await session.rollback()
            with pytest.raises(DBAPIError):
                await session.execute(
                    text("SELECT public.minimize_erased_audit(:id)"),
                    {"id": uuid.UUID(members[0][1]["user"]["id"])},
                )
            await session.rollback()

    run(api_settings, check)


def test_blocked_user_can_authenticate_only_for_restricted_privacy_workflow(
    members, migration_engine
):
    a, aa = members[0]
    with migration_engine.begin() as conn:
        conn.execute(
            update(User)
            .where(User.id == uuid.UUID(aa["user"]["id"]))
            .values(account_status="blocked")
        )
    fresh = login(a, 101)
    assert fresh["user"]["id"] == aa["user"]["id"]
    request_removal((a, fresh))
    assert a.get("/api/v1/plans").status_code == 403
    assert (
        a.post(
            "/api/v1/me/deletion-request", headers=headers(fresh), json={"confirmed": True}
        ).status_code
        == 200
    )
