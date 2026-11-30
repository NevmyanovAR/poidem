"""Честная проверка удаления, изоляция и отсутствие частичного удаления B13."""

from concurrent.futures import ThreadPoolExecutor

import pytest
from test_accounts import clients as clients
from test_accounts import headers, login, moderated_delete
from test_connections import published, respond
from test_plans import members as members

pytestmark = pytest.mark.database


def test_preview_is_retired_and_moderation_deletion_does_not_restore_profile(
    members, clients, migration_engine
):
    (a, aa), (b, bb) = members
    assert a.get("/api/v1/me/deletion-preview").status_code == 410
    assert clients().get("/api/v1/me/deletion-preview").status_code == 401
    other = b.get("/api/v1/me").json()
    removed = moderated_delete(clients, migration_engine, a, aa)
    assert removed.status_code == 200, removed.text
    assert removed.json()["state"] == "completed"
    assert a.get("/api/v1/me").status_code == 401
    assert a.delete("/api/v1/me", headers=headers(aa)).status_code == 401
    again = login(a, 101)
    assert again["user"]["id"] != aa["user"]["id"]
    assert a.get("/api/v1/me").json()["profile"] is None
    assert b.get("/api/v1/me").json()["profile"] == other["profile"]
    assert bb["user"]["id"] == other["user"]["id"]


def test_direct_delete_cannot_bypass_moderation_request(members):
    (a, aa), (b, bb) = members
    plan = published(members)
    reply = respond(b, bb, plan).json()["response"]
    ids = []
    for client, account in members:
        assert client.delete("/api/v1/me", headers=headers(account)).status_code == 409
        requested = client.post(
            "/api/v1/me/deletion-request", json={"confirmed": True}, headers=headers(account)
        )
        assert requested.status_code == 200
        ids.append(requested.json()["request"]["id"])
        assert client.get("/api/v1/me").json()["profile"] is not None
    assert ids[0] != ids[1]
    assert a.get(f"/api/v1/plans/{plan['id']}/responses").json()["items"][0]["id"] == reply["id"]
    assert (
        b.get("/api/v1/me/deletion-request?user_id=" + aa["user"]["id"]).json()["request"]["id"]
        == ids[1]
    )


def test_concurrent_requests_are_one_and_preserve_other_account(members):
    (a, aa), (b, _) = members
    other = b.get("/api/v1/me").json()["profile"]
    with ThreadPoolExecutor(2) as pool:
        results = list(
            pool.map(
                lambda _: a.post(
                    "/api/v1/me/deletion-request", json={"confirmed": True}, headers=headers(aa)
                ),
                range(2),
            )
        )
    assert all(result.status_code == 200 for result in results)
    assert len({result.json()["request"]["id"] for result in results}) == 1
    assert b.get("/api/v1/me").json()["profile"] == other
