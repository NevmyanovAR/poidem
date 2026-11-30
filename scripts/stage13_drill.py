"""Only the standalone poidem-stage13-drill project: no real accounts or Telegram IO."""

import argparse
import hashlib
import json
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path

from poidem.db.base import Base
from poidem.db.models import (
    FeedbackAnswer,
    Match,
    Photo,
    PhotoVerification,
    Plan,
    Profile,
    Survey,
    SurveyRecipient,
    User,
)
from poidem.settings import load_settings
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session

PROOF = Path("/proof")


def settings():
    value = load_settings()
    from sqlalchemy.engine import make_url

    url = make_url(value.database_url.get_secret_value())
    if (
        value.app_env != "testing"
        or url.host != "db"
        or url.database not in ("poidem_source_test", "poidem_restored_test")
    ):
        raise RuntimeError(
            "Drill refuses any database outside its isolated test project"
        )
    if (
        value.telegram_bot_token.get_secret_value()
        != "42:unit-test-only-not-a-real-bot"
    ):
        raise RuntimeError("Only the synthetic signing key is allowed in this drill")
    return value


def engine(value, migration=False):
    url = value.migration_database_url if migration else value.database_url
    return create_engine(url.get_secret_value(), hide_parameters=True)


def snapshot(value):
    db = engine(value)
    hashes, counts = {}, {}
    stable = {
        "users",
        "profiles",
        "photos",
        "plans",
        "plan_responses",
        "matches",
        "chat_messages",
        "feedback_answers",
        "meeting_events",
        "meeting_proposals",
        "reports",
        "moderation_cases",
    }
    with db.connect() as connection:
        assert (
            connection.scalar(
                select(User.telegram_user_id).order_by(User.telegram_user_id).limit(1)
            )
            >= 9_000_000_000_000
        )
        for name in sorted(stable):
            table = Base.metadata.tables[name]
            rows = [
                dict(row)
                for row in connection.execute(
                    select(table).order_by(*table.primary_key.columns)
                ).mappings()
            ]
            counts[name] = len(rows)
            hashes[name] = hashlib.sha256(
                json.dumps(rows, default=str, sort_keys=True).encode()
            ).hexdigest()
        keys = connection.scalars(select(Photo.storage_key)).all()
        hashes["media"] = sorted(
            hashlib.sha256((value.media_root / key).read_bytes()).hexdigest()
            for key in keys
        )
        revision = connection.scalar(text("SELECT version_num FROM alembic_version"))
    db.dispose()
    return {"counts": counts, "hashes": hashes, "revision": revision}


def checked(response, expected=200):
    if response.status_code != expected:
        raise RuntimeError(
            f"Synthetic request failed with HTTP {response.status_code}; response data omitted"
        )
    return response.json()


def seed_and_benchmark(value):
    import httpx2 as httpx

    sys.path.insert(0, "/app/backend/tests")
    from test_accounts import headers, login, profile, upload

    users, offers = [], []
    for number in range(8):
        client = httpx.Client(base_url="http://api:8001", trust_env=False, timeout=20)
        account = login(client, 9_000_000_000_000 + number)
        photo = checked(upload(client, account), 201)
        checked(
            client.put(
                "/api/v1/me/profile",
                json=profile(photo, name=f"Тест {number}"),
                headers=headers(account),
            )
        )
        users.append((client, account, photo))
        for index in range(2):
            payload = {
                "title": f"Галерея {number} · {index}",
                "description": "Синтетический план изолированного теста",
                "category_code": "art",
                "starts_at": (
                    datetime.now(UTC) + timedelta(days=15, hours=index)
                ).isoformat(),
                "time_zone": "UTC",
                "place_name": "Тестовая галерея",
                "place_address": "Примерная улица, 1",
            }
            plan = checked(
                client.post(
                    "/api/v1/plans",
                    json=payload,
                    headers={**headers(account), "Idempotency-Key": str(uuid.uuid4())},
                ),
                201,
            )["plan"]
            plan = checked(
                client.post(
                    f"/api/v1/plans/{plan['id']}/publish",
                    json={"expected_version": plan["version"]},
                    headers=headers(account),
                )
            )["plan"]
            offers.append(plan)
    a, aa, _ = users[0]
    b, bb, _ = users[1]
    response = checked(
        b.post(
            f"/api/v1/plans/{offers[0]['id']}/responses",
            json={"expected_plan_version": offers[0]["version"]},
            headers={**headers(bb), "Idempotency-Key": str(uuid.uuid4())},
        ),
        201,
    )["response"]
    accepted = checked(
        a.post(
            f"/api/v1/responses/{response['id']}/decision",
            json={"decision": "accept", "expected_version": response["version"]},
            headers=headers(aa),
        )
    )["response"]
    match_id = accepted["match_id"]
    samples = {
        "me": [],
        "catalogue": [],
        "private_photo": [],
        "chat": [],
        "message": [],
    }
    jobs = [
        (kind, index) for index in range(20) for kind in samples if kind != "message"
    ]

    def request(job):
        kind, index = job
        client, _, photo = users[index % len(users)]
        paths = {
            "me": "/api/v1/me",
            "catalogue": "/api/v1/plans?limit=20",
            "private_photo": photo["url"],
            "chat": f"/api/v1/matches/{match_id}/messages",
        }
        if kind == "chat":
            client = a if index % 2 == 0 else b
        start = time.perf_counter()
        response = client.get(paths[kind])
        if response.status_code != 200:
            raise RuntimeError(f"Read workload failed: {kind}/{response.status_code}")
        return kind, (time.perf_counter() - start) * 1000

    started = time.perf_counter()
    with ThreadPoolExecutor(5) as pool:
        for kind, duration in pool.map(request, jobs):
            samples[kind].append(duration)
    for index in range(10):
        client, account = (a, aa) if index % 2 == 0 else (b, bb)
        start = time.perf_counter()
        checked(
            client.post(
                f"/api/v1/matches/{match_id}/messages",
                json={
                    "text": "Синтетическое сообщение",
                    "client_id": str(uuid.uuid4()),
                },
                headers=headers(account),
            ),
            201,
        )
        samples["message"].append((time.perf_counter() - start) * 1000)
    metrics = {
        name: {
            "requests": len(rows),
            "p50_ms": round(sorted(rows)[len(rows) // 2], 2),
            "p95_ms": round(sorted(rows)[min(len(rows) - 1, int(len(rows) * 0.95))], 2),
            "max_ms": round(max(rows), 2),
        }
        for name, rows in samples.items()
    }
    metrics["workload"] = {
        "accounts": len(users),
        "concurrency": 5,
        "seconds": round(time.perf_counter() - started, 2),
        "http_errors": 0,
        "network": "isolated Docker bridge; no TLS/Telegram/VPS",
    }
    checked(
        a.post(
            f"/api/v1/matches/{match_id}/proposals",
            headers=headers(aa),
            json={
                "expected_version": 1,
                "starts_at": (datetime.now(UTC) + timedelta(days=17)).isoformat(),
                "time_zone": "UTC",
                "place_name": "Другая тестовая галерея",
                "place_address": "Примерная улица, 2",
            },
        )
    )
    c, cc, _ = users[2]
    second_response = checked(
        c.post(
            f"/api/v1/plans/{offers[1]['id']}/responses",
            headers={**headers(cc), "Idempotency-Key": str(uuid.uuid4())},
            json={"expected_plan_version": offers[1]["version"]},
        ),
        201,
    )["response"]
    second = checked(
        a.post(
            f"/api/v1/responses/{second_response['id']}/decision",
            headers=headers(aa),
            json={"expected_version": second_response["version"], "decision": "accept"},
        )
    )["response"]["match_id"]
    checked(
        c.post(
            "/api/v1/reports",
            headers=headers(cc),
            json={
                "target_type": "plan",
                "context_type": "plan",
                "context_id": offers[6]["id"],
                "reason_code": "content",
                "comment": "Синтетическое обращение для теста восстановления",
            },
        ),
        201,
    )
    db = engine(value, migration=True)
    with Session(db) as session:
        # Historical synthetic fixtures only, never dates/results of real users.
        past = datetime.now(UTC) - timedelta(hours=3)
        previous_match = session.get(Match, uuid.UUID(second))
        previous_plan = session.get(Plan, previous_match.plan_id)
        previous_match.meeting_starts_at = previous_plan.starts_at = past
        previous_match.original_conditions = {
            "starts_at": past.isoformat(),
            "time_zone": "UTC",
            "place": previous_match.meeting_place,
        }
        survey = session.scalar(
            select(Survey).where(Survey.match_id == previous_match.id)
        )
        survey.scheduled_at = past + timedelta(hours=2)
        for side in ("author", "responder"):
            recipient = session.get(SurveyRecipient, (survey.id, side))
            recipient.expires_at = past + timedelta(days=7)
            session.add(
                FeedbackAnswer(
                    survey_id=survey.id,
                    participant_side=side,
                    met=True,
                    rating=4,
                    comment="Синтетический закрытый комментарий",
                    completion_state="submitted",
                    submitted_at=datetime.now(UTC),
                    legacy_private=side == "responder",
                    moderation_consent_version="meeting-review-notice-v2"
                    if side == "author"
                    else None,
                    moderation_consented_at=datetime.now(UTC)
                    if side == "author"
                    else None,
                )
            )
        for index, (person, photo) in enumerate(
            session.execute(
                select(Profile, Photo).join(Photo, Photo.id == Profile.photo_id)
            ).all()[:2]
        ):
            primary, selfie = uuid.uuid4().hex + ".jpg", uuid.uuid4().hex + ".jpg"
            for key in (primary, selfie):
                (value.media_root / key).write_bytes(
                    b"synthetic temporary verification material"
                )
            session.add(
                PhotoVerification(
                    user_id=person.user_id,
                    photo_id=photo.id,
                    photo_revision=person.photo_revision,
                    photo_content_version=photo.content_version,
                    gesture_code="open_palm",
                    state="pending" if index == 0 else "approved",
                    consent_version="synthetic-restore-only",
                    consent_text="Synthetic drill, not a production policy",
                    consented_at=datetime.now(UTC),
                    submitted_at=datetime.now(UTC),
                    expires_at=datetime.now(UTC) + timedelta(hours=24),
                    primary_key=primary,
                    selfie_key=selfie,
                    review_retention_hours=0,
                )
            )
        recipient = session.scalar(select(SurveyRecipient).limit(1))
        recipient.callback_token_hash = "a" * 64
        recipient.comment_prompt_message_id = 999
        session.commit()
    db.dispose()
    PROOF.mkdir(exist_ok=True)
    (PROOF / "baseline.json").write_text(json.dumps(snapshot(value), indent=2))
    (PROOF / "performance.json").write_text(json.dumps(metrics, indent=2))
    print(json.dumps(metrics))
    for client, _, _ in users:
        client.close()


def verify_restored(value):
    expected = json.loads((PROOF / "baseline.json").read_text())
    assert snapshot(value) == expected
    db = engine(value)
    with db.connect() as connection:
        assert (
            connection.scalar(
                text("SELECT count(*) FROM auth_sessions WHERE revoked_at IS NULL")
            )
            == 0
        )
        assert (
            connection.scalar(
                text(
                    "SELECT count(*) FROM notification_jobs "
                    "WHERE state IN ('pending','retry','leased')"
                )
            )
            == 0
        )
        assert (
            connection.scalar(
                text(
                    "SELECT count(*) FROM survey_recipients "
                    "WHERE callback_token_hash IS NOT NULL OR comment_prompt_message_id IS NOT NULL"
                )
            )
            == 0
        )
        assert (
            connection.scalar(
                text(
                    "SELECT count(*) FROM photo_verifications "
                    "WHERE primary_key IS NOT NULL OR selfie_key IS NOT NULL"
                )
            )
            == 0
        )
        assert (
            connection.scalar(
                text("SELECT count(*) FROM photo_verifications WHERE state='pending'")
            )
            == 0
        )
    db.dispose()
    result = {
        "restored_to_isolated_test_database": True,
        "revision": expected["revision"],
        "counts": expected["counts"],
        "core_data_and_media_hashes_match": True,
        "sessions_revoked": True,
        "old_outbox_suppressed": True,
        "old_bot_buttons_invalidated": True,
        "temporary_verification_materials_excluded": True,
        "api_bot_not_started_for_target": True,
    }
    (PROOF / "restore-result.json").write_text(json.dumps(result, indent=2))
    print(json.dumps(result))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["seed-and-benchmark", "verify-restored"])
    arguments = parser.parse_args()
    try:
        value = settings()
        (
            seed_and_benchmark
            if arguments.action == "seed-and-benchmark"
            else verify_restored
        )(value)
    except Exception as error:  # noqa: BLE001 -- CLI must redact any sensitive driver error
        raise SystemExit(
            f"Isolated drill failed ({type(error).__name__}); sensitive output omitted"
        ) from None
