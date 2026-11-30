"""D71: настоящая PostgreSQL, два участника, границы времени и гонки."""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from bot_helpers import bot_settings as bot_settings
from bot_helpers import clock as clock
from bot_helpers import message, run
from sqlalchemy import func, select
from test_accounts import clients as clients
from test_accounts import headers, login
from test_connections import decide, published, respond
from test_plans import members as members

from poidem.db.models import (
    Match,
    MeetingEvent,
    MeetingProposal,
    NotificationJob,
    Plan,
    PlanResponse,
    Survey,
)
from poidem.services import plans

pytestmark = pytest.mark.database


def matched(members):
    (a, aa), (b, bb) = members
    plan = published(members)
    response = respond(b, bb, plan).json()["response"]
    result = decide(a, aa, response).json()["response"]["match"]
    return plan, result


def meeting(client, match):
    response = client.get(f"/api/v1/matches/{match['id']}/meeting")
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize("draft", [True, False])
def test_unpaired_plan_at_start_does_not_offer_unavailable_cancel(members, monkeypatch, draft):
    from datetime import datetime

    from test_plans import create

    a, aa = members[0]
    plan = create(a, aa).json()["plan"] if draft else published(members)
    monkeypatch.setattr(plans, "now", lambda: datetime.fromisoformat(plan["starts_at"]))
    current = a.get(f"/api/v1/plans/{plan['id']}").json()["plan"]
    assert "cancel" not in current["allowed_actions"]
    assert (
        a.post(
            f"/api/v1/plans/{plan['id']}/cancel",
            json={"expected_version": current["version"]},
            headers=headers(aa),
        ).status_code
        == 409
    )


def action(client, account, match, name, **fields):
    version = meeting(client, match)["version"]
    return client.post(
        f"/api/v1/matches/{match['id']}/{name}",
        json={"expected_version": version, **fields},
        headers=headers(account),
    )


def test_cancel_plan_with_waiting_responses_preserves_history_and_quota(members, migration_engine):
    (a, aa), (b, bb) = members
    plan = published(members)
    reply = respond(b, bb, plan).json()["response"]
    count = a.get("/api/v1/me/quotas").json()
    result = a.post(
        f"/api/v1/plans/{plan['id']}/cancel",
        json={"expected_version": plan["version"]},
        headers=headers(aa),
    )
    assert result.status_code == 200, result.text
    assert result.json()["plan"]["publication_status"] == "cancelled"
    assert a.get("/api/v1/me/quotas").json() == count
    assert decide(a, aa, reply).status_code == 409
    saved = b.get(f"/api/v1/responses/{reply['id']}").json()["response"]
    assert saved["display_status"] == "cancelled" and saved["history_context"]
    with migration_engine.connect() as db:
        assert db.scalar(select(func.count()).select_from(PlanResponse)) == 1


@pytest.mark.parametrize("side", [0, 1])
@pytest.mark.parametrize("seconds,kind", [(7201, "ordinary"), (7200, "late"), (60, "late")])
def test_either_participant_cancels_at_server_boundary(
    members, migration_engine, monkeypatch, side, seconds, kind
):
    plan, match = matched(members)
    client, account = members[side]
    starts = __import__("datetime").datetime.fromisoformat(match["starts_at"])
    monkeypatch.setattr(plans, "now", lambda: starts - timedelta(seconds=seconds))
    result = action(client, account, match, "cancel", reason="plans_changed")
    assert result.status_code == 200, result.text
    assert result.json()["cancellation"]["kind"] == kind
    assert result.json()["allowed_actions"] == []
    assert action(client, account, match, "cancel").status_code == 200
    for other, _ in members:
        assert other.get(f"/api/v1/matches/{match['id']}").json()["match"]["meeting_cancelled"]
        assert other.get(f"/api/v1/matches/{match['id']}/chat").status_code == 200
        assert (
            other.get(f"/api/v1/matches/{match['id']}/survey").json()["availability"] == "cancelled"
        )
        assert other.get("/api/v1/me/reliability").json()["unique_confirmed_partners"] == 0
    with migration_engine.connect() as db:
        assert db.scalar(select(func.count()).select_from(Match)) == 1
        assert (
            db.scalar(
                select(func.count())
                .select_from(MeetingEvent)
                .where(MeetingEvent.kind == "cancelled")
            )
            == 1
        )
        assert set(
            db.scalars(
                select(NotificationJob.state).where(NotificationJob.kind == "post_meeting_survey")
            )
        ) == {"suppressed"}


def test_withdraw_is_final_frees_slot_and_cannot_be_accepted(members, migration_engine):
    (a, aa), (b, bb) = members
    plan = published(members)
    reply = respond(b, bb, plan).json()["response"]
    url = f"/api/v1/responses/{reply['id']}/withdraw"
    assert a.post(url, json={"expected_version": 1}, headers=headers(aa)).status_code == 404
    for _ in range(2):
        result = b.post(url, json={"expected_version": reply["version"]}, headers=headers(bb))
        assert result.status_code == 200, result.text
        assert result.json()["response"]["display_status"] == "withdrawn"
    assert decide(a, aa, reply).status_code == 409
    assert respond(b, bb, plan).status_code in (404, 409)
    with migration_engine.connect() as db:
        assert db.scalar(select(PlanResponse.slot_no)) is None
        assert db.scalar(select(func.count()).select_from(PlanResponse)) == 1


def test_after_start_is_notice_not_cancellation_or_negative_result(
    members, migration_engine, monkeypatch
):
    _, match = matched(members)
    from datetime import datetime

    starts = datetime.fromisoformat(match["starts_at"])
    monkeypatch.setattr(plans, "now", lambda: starts)
    a, aa = members[0]
    assert action(a, aa, match, "cancel").status_code == 409
    first = action(a, aa, match, "cannot-attend")
    assert first.status_code == 200, first.text
    assert first.json()["cancellation"] is None
    assert first.json()["current"]["starts_at"] == match["starts_at"].replace("Z", "+00:00")
    assert action(a, aa, match, "cannot-attend").status_code == 200
    with migration_engine.connect() as db:
        assert (
            db.scalar(
                select(func.count())
                .select_from(MeetingEvent)
                .where(MeetingEvent.kind == "cannot_attend")
            )
            == 1
        )
        assert db.scalar(select(Plan.publication_status)) == "closed"


def new_conditions(client, match):
    from datetime import datetime

    return {
        "expected_version": meeting(client, match)["version"],
        "starts_at": (datetime.fromisoformat(match["starts_at"]) + timedelta(days=1)).isoformat(),
        "time_zone": "Europe/Moscow",
        "place_name": "Музей",
        "place_address": "Тестовый город, улица Примерная, 1",
    }


def test_transfer_rate_limit_is_server_side_after_declines(members):
    _, match = matched(members)
    (a, aa), (b, bb) = members
    for _ in range(3):
        result = a.post(
            f"/api/v1/matches/{match['id']}/proposals",
            json=new_conditions(a, match),
            headers=headers(aa),
        )
        assert result.status_code == 200
        proposal = result.json()["proposal"]
        assert (
            b.post(
                f"/api/v1/matches/{match['id']}/proposals/{proposal['id']}/decision",
                json={"expected_version": proposal["version"], "decision": "decline"},
                headers=headers(bb),
            ).status_code
            == 200
        )
    assert (
        a.post(
            f"/api/v1/matches/{match['id']}/proposals",
            json=new_conditions(a, match),
            headers=headers(aa),
        ).status_code
        == 429
    )


@pytest.mark.parametrize(
    "value,expected",
    [
        ("2027-03-28T01:30:00+01:00", "2027-03-28T00:30:00+00:00"),
        ("2027-10-31T02:30:00+02:00", "2027-10-31T00:30:00+00:00"),
        ("2027-10-31T02:30:00+01:00", "2027-10-31T01:30:00+00:00"),
    ],
)
def test_transfer_preserves_aware_instant_across_dst(value, expected):
    from poidem.schemas.meetings import ProposalWrite

    data = ProposalWrite(
        expected_version=1,
        starts_at=value,
        time_zone="Europe/Berlin",
        place_name="Музей",
        place_address="Примерная улица, 1",
    )
    assert data.starts_at.isoformat() == expected
    assert data.time_zone == "Europe/Berlin"


@pytest.mark.parametrize(
    "field,value",
    [
        ("starts_at", 1900000000),
        ("place_name", "bad\x00name"),
        ("place_address", "\ud800"),
        ("place_name", "   "),
    ],
)
def test_transfer_rejects_invalid_free_place_and_timestamp(members, field, value):
    _, match = matched(members)
    a, aa = members[0]
    data = {**new_conditions(a, match), field: value}
    assert (
        a.post(
            f"/api/v1/matches/{match['id']}/proposals",
            content=json.dumps(data),
            headers={**headers(aa), "Content-Type": "application/json"},
        ).status_code
        == 422
    )


def test_transfer_normalizes_free_place_and_accepts_existing_address_limit(members):
    _, match = matched(members)
    a, aa = members[0]
    data = {
        **new_conditions(a, match),
        "place_name": "  Музей   рядом  ",
        "place_address": "А" * 300,
    }
    response = a.post(f"/api/v1/matches/{match['id']}/proposals", json=data, headers=headers(aa))
    assert response.status_code == 200, response.text
    assert response.json()["proposal"]["proposed"]["place_name"] == "Музей рядом"


@pytest.mark.parametrize(
    "operation", ["cancel", "late", "cannot-attend", "propose", "accept", "decline", "optout"]
)
def test_meeting_notifications_use_existing_worker(members, bot_settings, clock, operation):
    from datetime import datetime

    _, match = matched(members)
    (a, aa), (b, bb) = members

    async def connect(db, bot, handler, worker):
        await handler.process(message(9201))
        await handler.process(message(9202, 202))
        for _ in range(10):
            if not await worker.run_once():
                break

    run(bot_settings, connect)
    if operation in ("late", "cannot-attend"):
        clock[0] = datetime.fromisoformat(match["starts_at"]) - timedelta(
            seconds=60 if operation == "late" else 0
        )
    if operation in ("propose", "accept", "decline"):
        proposed = a.post(
            f"/api/v1/matches/{match['id']}/proposals",
            json=new_conditions(a, match),
            headers=headers(aa),
        )
        assert proposed.status_code == 200
        if operation != "propose":
            proposal = proposed.json()["proposal"]
            assert (
                b.post(
                    f"/api/v1/matches/{match['id']}/proposals/{proposal['id']}/decision",
                    json={"expected_version": proposal["version"], "decision": operation},
                    headers=headers(bb),
                ).status_code
                == 200
            )
    else:
        assert (
            action(
                a, aa, match, "cannot-attend" if operation == "cannot-attend" else "cancel"
            ).status_code
            == 200
        )

    async def deliver(db, bot, handler, worker):
        # Прежний worker соблюдает межсообщительный интервал одного private-чата.
        clock[0] += timedelta(seconds=2)
        if operation == "optout":
            await handler.process(message(9203, 202, text="/notifications_off"))
        bot.sent.clear()
        for _ in range(15):
            if not await worker.run_once():
                break
        expected = 101 if operation in ("accept", "decline") else 202
        sent = [item for item in bot.sent if item["chat_id"] == expected]
        assert len(sent) == (0 if operation == "optout" else 1)
        if sent:
            assert (
                f"match/{match['id']}" in sent[0]["reply_markup"].inline_keyboard[0][0].web_app.url
            )
            assert sent[0]["parse_mode"] == "HTML"
            assert "test_user" not in sent[0]["text"]

    run(bot_settings, deliver)


@pytest.mark.parametrize("decision", ["accept", "decline"])
def test_reschedule_requires_other_consent_and_updates_survey_and_place(
    members, migration_engine, decision
):
    _, match = matched(members)
    (a, aa), (b, bb) = members
    data = new_conditions(a, match)
    result = a.post(f"/api/v1/matches/{match['id']}/proposals", json=data, headers=headers(aa))
    assert result.status_code == 200, result.text
    proposal = result.json()["proposal"]
    assert result.json()["current"]["starts_at"] == match["starts_at"].replace("Z", "+00:00")
    url = f"/api/v1/matches/{match['id']}/proposals/{proposal['id']}/decision"
    body = {"expected_version": proposal["version"], "decision": decision}
    assert a.post(url, json=body, headers=headers(aa)).status_code == 404
    saved = b.post(url, json=body, headers=headers(bb))
    assert saved.status_code == 200, saved.text
    assert b.post(url, json=body, headers=headers(bb)).status_code == 200
    state = meeting(a, match)
    assert state["proposal"]["state"] == ("accepted" if decision == "accept" else "rejected")
    assert state["original"]["starts_at"] == match["starts_at"].replace("Z", "+00:00")
    if decision == "accept":
        from datetime import datetime

        assert datetime.fromisoformat(state["current"]["starts_at"]) == datetime.fromisoformat(
            data["starts_at"]
        )
        assert (
            a.get(f"/api/v1/matches/{match['id']}").json()["match"]["place"]
            == "Музей · Тестовый город, улица Примерная, 1"
        )
        with migration_engine.connect() as db:
            assert db.scalar(select(Survey.scheduled_at)) == datetime.fromisoformat(
                data["starts_at"]
            ) + timedelta(hours=2)
            assert db.scalar(select(Plan.place_check_status)) == "pending"
            jobs = db.execute(
                select(NotificationJob.state, NotificationJob.safe_error_code).where(
                    NotificationJob.kind == "post_meeting_survey"
                )
            ).all()
            assert (
                sum(state == "suppressed" and reason == "meeting_changed" for state, reason in jobs)
                == 2
            )
            assert sum(state == "pending" for state, reason in jobs) == 2
    else:
        assert state["current"]["starts_at"] == match["starts_at"].replace("Z", "+00:00")


def test_expiry_cancel_and_parallel_proposals(members, migration_engine, monkeypatch):
    _, match = matched(members)
    (a, aa), (b, bb) = members

    def propose(pair):
        client, account = pair
        return client.post(
            f"/api/v1/matches/{match['id']}/proposals",
            json=new_conditions(client, match),
            headers=headers(account),
        )

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(propose, members))
    assert sorted(r.status_code for r in results) == [200, 409]
    pending = meeting(a, match)["proposal"]
    from datetime import datetime

    at = datetime.fromisoformat(pending["expires_at"])
    monkeypatch.setattr(plans, "now", lambda: at)
    assert meeting(a, match)["proposal"]["state"] == "expired"
    other, account = (b, bb) if pending["actor_side"] == "author" else (a, aa)
    assert (
        other.post(
            f"/api/v1/matches/{match['id']}/proposals/{pending['id']}/decision",
            json={"expected_version": 1, "decision": "accept"},
            headers=headers(account),
        ).status_code
        == 409
    )
    assert action(a, aa, match, "cancel").status_code == 200
    with migration_engine.connect() as db:
        assert db.scalar(select(MeetingProposal.state)) == "cancelled"


def test_no_authorization_or_third_party_access(members, clients):
    _, match = matched(members)
    outsider = clients()
    assert outsider.get(f"/api/v1/matches/{match['id']}/meeting").status_code == 401
    login(outsider, 999333)
    assert outsider.get(f"/api/v1/matches/{match['id']}/meeting").status_code == 404


def test_withdraw_and_accept_share_one_lock(members, migration_engine):
    (a, aa), (b, bb) = members
    plan = published(members)
    response = respond(b, bb, plan).json()["response"]

    def withdraw():
        return b.post(
            f"/api/v1/responses/{response['id']}/withdraw",
            json={"expected_version": response["version"]},
            headers=headers(bb),
        )

    with ThreadPoolExecutor(2) as pool:
        withdrawal = pool.submit(withdraw)
        acceptance = pool.submit(decide, a, aa, response)
        codes = [withdrawal.result().status_code, acceptance.result().status_code]
    assert sorted(codes) == [200, 409]
    with migration_engine.connect() as db:
        status = db.scalar(select(PlanResponse.status))
        assert db.scalar(select(func.count()).select_from(Match)) == int(status == "accepted")


def test_plan_cancel_and_accept_are_atomic(members, migration_engine):
    (a, aa), (b, bb) = members
    plan = published(members)
    response = respond(b, bb, plan).json()["response"]
    with ThreadPoolExecutor(2) as pool:
        cancellation = pool.submit(
            a.post,
            f"/api/v1/plans/{plan['id']}/cancel",
            json={"expected_version": plan["version"]},
            headers=headers(aa),
        )
        acceptance = pool.submit(decide, a, aa, response)
        codes = [cancellation.result().status_code, acceptance.result().status_code]
    assert sorted(codes) == [200, 409]
    with migration_engine.connect() as db:
        status = db.scalar(select(Plan.publication_status))
        assert db.scalar(select(func.count()).select_from(Match)) == int(status == "closed")


def test_match_cancel_and_transfer_accept_are_atomic(members, migration_engine):
    _, match = matched(members)
    (a, aa), (b, bb) = members
    initial = meeting(a, match)
    proposal = a.post(
        f"/api/v1/matches/{match['id']}/proposals",
        json=new_conditions(a, match),
        headers=headers(aa),
    ).json()["proposal"]
    with ThreadPoolExecutor(2) as pool:
        cancellation = pool.submit(
            a.post,
            f"/api/v1/matches/{match['id']}/cancel",
            json={"expected_version": initial["version"]},
            headers=headers(aa),
        )
        acceptance = pool.submit(
            b.post,
            f"/api/v1/matches/{match['id']}/proposals/{proposal['id']}/decision",
            json={"expected_version": proposal["version"], "decision": "accept"},
            headers=headers(bb),
        )
        codes = [cancellation.result().status_code, acceptance.result().status_code]
    assert sorted(codes) == [200, 409]
    with migration_engine.connect() as db:
        status = db.scalar(select(Plan.publication_status))
        assert db.scalar(select(MeetingProposal.state)) == (
            "cancelled" if status == "cancelled" else "accepted"
        )


def test_notice_after_completed_survey_keeps_answers_and_experience(
    members, migration_engine, monkeypatch
):
    from datetime import datetime

    from test_meeting_feedback import answer

    _, match = matched(members)
    at = datetime.fromisoformat(match["starts_at"]) + timedelta(hours=2)
    monkeypatch.setattr(plans, "now", lambda: at)
    for member in members:
        assert answer(member, match["id"]).status_code == 200
    a, aa = members[0]
    before = a.get(f"/api/v1/matches/{match['id']}/survey").json()["own_answer"]
    assert action(a, aa, match, "cannot-attend").status_code == 200
    assert a.get(f"/api/v1/matches/{match['id']}/survey").json()["own_answer"] == before
    assert a.get("/api/v1/me/reliability").json()["unique_confirmed_partners"] == 1


def test_block_does_not_prevent_cancel_and_old_survey_job_cannot_return(members, migration_engine):
    _, match = matched(members)
    (a, aa), _ = members
    result = a.post(
        "/api/v1/me/blocks",
        json={"target_type": "match", "context_type": "match", "context_id": match["id"]},
        headers=headers(aa),
    )
    assert result.status_code in (200, 201), result.text
    assert action(a, aa, match, "cancel").status_code == 200
    with migration_engine.connect() as db:
        assert set(
            db.scalars(
                select(NotificationJob.state).where(NotificationJob.kind == "post_meeting_survey")
            )
        ) == {"suppressed"}
