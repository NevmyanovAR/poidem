import uuid

import pytest
from bot_helpers import clock as clock
from sqlalchemy import func, select, update
from test_accounts import clients as clients
from test_accounts import headers, login
from test_meeting_feedback import answer, status
from test_meeting_feedback import meeting as meeting
from test_places import grant
from test_plans import members as members

from poidem.db.models import AdminAuditLog, FeedbackAnswer, Survey, User
from poidem.services.meeting_feedback import REVIEW_CONSENT, REVIEW_NOTICE

pytestmark = pytest.mark.database


def staff(clients, engine, role="moderator"):
    client = clients()
    account = login(client, 777333)
    grant(engine, account, role)
    return client, account


def write(client, account, identity, **fields):
    return client.post(
        f"/api/v1/matches/{identity}/feedback",
        json={"met": True, **fields},
        headers=headers(account),
    )


def test_primary_answer_independent_from_rating_and_consent(
    members, meeting, clients, migration_engine
):
    _, identity = meeting
    a, aa = members[0]
    assert (
        write(a, aa, identity, rating=1, comment="Приватный текст без согласия").status_code == 422
    )
    assert write(a, aa, identity).status_code == 200
    own = status(a, identity)["own_answer"]
    assert own["met"] and own["submitted"] and own["rating"] is None
    moderator, _ = staff(clients, migration_engine)
    assert moderator.get("/api/v1/admin/meeting-reviews").json()["total"] == 0


def test_new_notice_saves_rating_without_checkbox_and_preserves_private_partner_view(
    members,
    meeting,
    clients,
    migration_engine,
):
    _, identity = meeting
    (a, aa), (b, _) = members
    response = write(
        a,
        aa,
        identity,
        rating=2,
        comment="Новый тестовый отзыв",
        review_notice_version=REVIEW_NOTICE,
    )
    assert response.status_code == 200
    assert response.json()["review_notice_version"] == REVIEW_NOTICE
    moderator, _ = staff(clients, migration_engine)
    page = moderator.get("/api/v1/admin/meeting-reviews").json()
    assert page["total"] == 1
    row = page["items"][0]
    assert (
        moderator.get(f"/api/v1/admin/meeting-reviews/{row['survey_id']}/{row['side']}").json()[
            "comment"
        ]
        == "Новый тестовый отзыв"
    )
    assert "Новый тестовый отзыв" not in b.get(f"/api/v1/matches/{identity}/survey").text


@pytest.mark.parametrize(
    "role,allowed",
    [("user", False), ("analyst", False), ("moderator", True), ("admin", True), ("owner", True)],
)
def test_review_access_roles_and_no_partner_disclosure(
    members, meeting, clients, migration_engine, role, allowed
):
    _, identity = meeting
    assert (
        answer(
            members[0], identity, rating=1, comment="Синтетический личный комментарий"
        ).status_code
        == 200
    )
    reader, _ = staff(clients, migration_engine, role)
    response = reader.get("/api/v1/admin/meeting-reviews")
    assert response.status_code == (200 if allowed else 403)
    if allowed:
        row = response.json()["items"][0]
        detail = reader.get(f"/api/v1/admin/meeting-reviews/{row['survey_id']}/{row['side']}")
        assert detail.status_code == 200, detail.text
        assert detail.json()["comment"] == "Синтетический личный комментарий"
        assert detail.json()["consent_version"] == REVIEW_CONSENT
        assert "photo" not in detail.json() and "messages" not in detail.json()
        with migration_engine.connect() as db:
            assert (
                db.scalar(
                    select(func.count())
                    .select_from(AdminAuditLog)
                    .where(AdminAuditLog.action == "admin_feedback_read")
                )
                == 1
            )
    partner = status(members[1][0], identity)
    assert "Синтетический личный комментарий" not in str(partner)
    assert partner["own_answer"] is None


def test_legacy_private_never_upgraded_by_new_edit(members, meeting, clients, migration_engine):
    _, identity = meeting
    assert answer(members[0], identity, comment="Старый приватный отзыв").status_code == 200
    with migration_engine.begin() as db:
        survey = db.scalar(select(Survey.id))
        db.execute(
            update(FeedbackAnswer).values(
                legacy_private=True, moderation_consent_version=None, moderation_consented_at=None
            )
        )
    moderator, _ = staff(clients, migration_engine)
    assert moderator.get("/api/v1/admin/meeting-reviews").json()["total"] == 0
    assert moderator.get(f"/api/v1/admin/meeting-reviews/{survey}/author").status_code == 404
    assert (
        answer(members[0], identity, comment="Исправленный, всё ещё приватный").status_code == 200
    )
    assert status(members[0][0], identity)["own_answer"]["legacy_private"]
    assert moderator.get(f"/api/v1/admin/meeting-reviews/{survey}/author").status_code == 404
    assert moderator.get("/api/v1/admin/meeting-reviews").json()["items"] == []


def test_pagination_filters_note_audit_versions_and_immutable_review(
    members, meeting, clients, migration_engine
):
    _, identity = meeting
    assert (
        answer(members[0], identity, rating=1, comment="Текст исходного отзыва").status_code == 200
    )
    assert answer(members[1], identity, rating=5).status_code == 200
    moderator, account = staff(clients, migration_engine)
    first = moderator.get("/api/v1/admin/meeting-reviews?limit=1").json()
    assert first["total"] == 2 and first["next_offset"] == 1
    second = moderator.get("/api/v1/admin/meeting-reviews?limit=1&offset=1").json()
    assert first["items"][0]["side"] != second["items"][0]["side"]
    page = moderator.get(
        "/api/v1/admin/meeting-reviews?rating=1&has_comment=true&meeting_state=started&has_report=false"
    ).json()
    assert page["total"] == 1
    row = page["items"][0]
    url = f"/api/v1/admin/meeting-reviews/{row['survey_id']}/{row['side']}"
    detail = moderator.get(url).json()
    payload = {
        "expected_version": detail["version"],
        "attention": True,
        "note": "Учитывать только в контексте обращения",
    }
    assert moderator.post(url + "/note", json=payload).status_code == 403
    saved = moderator.post(url + "/note", json=payload, headers=headers(account))
    assert saved.status_code == 200, saved.text
    assert saved.json()["attention"] and saved.json()["rating"] == 1
    assert saved.json()["comment"] == "Текст исходного отзыва"
    assert moderator.post(url + "/note", json=payload, headers=headers(account)).status_code == 200
    assert (
        moderator.post(
            url + "/note", json={**payload, "rating": 5}, headers=headers(account)
        ).status_code
        == 422
    )
    assert (
        moderator.post(
            url + "/note", json={**payload, "note": "Другая пометка"}, headers=headers(account)
        ).status_code
        == 409
    )
    assert moderator.get("/api/v1/admin/meeting-reviews?attention=true").json()["total"] == 1
    with migration_engine.connect() as db:
        assert (
            db.scalar(
                select(func.count())
                .select_from(AdminAuditLog)
                .where(AdminAuditLog.action == "admin_feedback_note")
            )
            == 1
        )
        assert (
            db.scalar(
                select(User.account_status).where(User.id == uuid.UUID(members[0][1]["user"]["id"]))
            )
            == "active"
        )


def test_no_consent_version_forgery_no_export_and_no_other_old_private_answers(
    members, meeting, clients, migration_engine
):
    _, identity = meeting
    a, aa = members[0]
    assert (
        write(
            a,
            aa,
            identity,
            rating=4,
            moderation_consent_accepted=True,
            moderation_consent_version="made-up",
        ).status_code
        == 422
    )
    assert write(a, aa, identity, rating=4, legacy_private=True).status_code == 422
    moderator, _ = staff(clients, migration_engine)
    assert moderator.get("/api/v1/admin/meeting-reviews/export").status_code in (404, 405)
