import uuid

import pytest
from sqlalchemy import select
from test_accounts import clients as clients
from test_accounts import headers
from test_photo_verification import decide, role, sent, start
from test_photo_verification import ready as ready
from test_plans import members as members

from poidem.db.models import PhotoVerification

pytestmark = pytest.mark.database


def test_shutdown_keeps_status_withdrawal_owner_review_and_original_consent(
    ready, migration_engine
):
    (client, account), (owner, owner_account) = ready
    entry = sent(ready)
    identity = uuid.UUID(entry["id"])
    with migration_engine.connect() as connection:
        original = connection.execute(
            select(
                PhotoVerification.consent_text,
                PhotoVerification.consent_version,
                PhotoVerification.expires_at,
                PhotoVerification.review_retention_hours,
            ).where(PhotoVerification.id == identity)
        ).one()
    settings = client.app.state.settings
    settings.photo_verification_enabled = False
    settings.photo_verification_policy_approved = False
    settings.photo_verification_consent_text = "Different synthetic draft, not an approved policy"
    settings.photo_verification_reviewed_retention_hours = 12
    status = client.get("/api/v1/me/photo-verification").json()
    assert status["available"] is False and status["state"] == "pending"
    assert status["request"]["id"] == entry["id"]
    assert status["unavailable_reason"]
    assert start(client, account).status_code == 503
    role(migration_engine, owner_account, "owner")
    role(migration_engine, account, "owner")
    own = decide(client, account, entry)
    assert own.status_code == 403
    result = decide(owner, owner_account, entry)
    assert result.status_code == 200, result.text
    with migration_engine.connect() as connection:
        assert (
            connection.execute(
                select(
                    PhotoVerification.consent_text,
                    PhotoVerification.consent_version,
                    PhotoVerification.expires_at,
                    PhotoVerification.review_retention_hours,
                ).where(PhotoVerification.id == identity)
            ).one()
            == original
        )
    status = client.get("/api/v1/me/photo-verification").json()
    assert status["photo_verified"] is True
    withdrawn = client.post(
        f"/api/v1/me/photo-verification/{entry['id']}/withdraw",
        json={"expected_version": status["request"]["version"]},
        headers=headers(account),
    )
    assert withdrawn.status_code == 200, withdrawn.text
    assert client.get("/api/v1/me/photo-verification").json()["photo_verified"] is False
