"""Isolated versioned store + real test PostgreSQL; no Backblaze credentials."""

import asyncio
import io
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from pydantic import SecretStr
from test_accounts import clients as clients
from test_erasure_safety_stage131 import staff_member
from test_erasure_stage131 import execute, request_removal
from test_plans import members as members

from poidem.api.errors import AppError
from poidem.services import b2_journal as b2
from poidem.services import erasure_journal as journal
from poidem.services import journal_remote
from poidem.services.b2_store import JournalError


class MemoryStore:
    def __init__(self):
        self.data = {}
        self.fail = False
        self.lost_response = False
        self.puts = 0
        self.markers = False

    def preflight(self):
        if self.fail:
            raise OSError("synthetic-secret-provider-error")

    def versions(self):
        self.preflight()
        if self.markers:
            raise JournalError("B2_DELETE_MARKER")
        return sorted(self.data)

    def get(self, name, version):
        return self.data[name, version]

    def extend(self, name, version, until):
        raw, retention = self.data[name, version]
        self.data[name, version] = raw, {**retention, "RetainUntilDate": until}

    def put(self, name, raw, until):
        self.preflight()
        self.puts += 1
        self.data[name, str(uuid.uuid4())] = raw, {"Mode": "COMPLIANCE", "RetainUntilDate": until}
        if self.lost_response:
            self.lost_response = False
            raise TimeoutError("synthetic response lost AFTER commit")


@pytest.fixture
def storage(api_settings, monkeypatch):
    s = api_settings
    s.erasure_journal_backend = "b2_s3"
    s.erasure_b2_endpoint = "https://s3.eu-central-003.backblazeb2.com"
    s.erasure_b2_region = "eu-central-003"
    s.erasure_b2_bucket = "synthetic-poidem-journal-test"
    s.erasure_b2_journal_id = journal.read(s)[0]["journal_id"]
    s.erasure_b2_key_id = SecretStr("synthetic-only-key-id")
    s.erasure_b2_application_key = SecretStr("synthetic-only-key-not-a-real-credential")
    s.erasure_b2_policy_approved = True
    store = MemoryStore()
    monkeypatch.setattr(b2, "Store", lambda settings: store)
    return s, store


def connect(storage):
    s, store = storage
    result = b2.bootstrap(s)
    s.erasure_b2_genesis_sha256 = result["genesis_sha256"]
    return result


def receipt(settings, identity=None):
    return journal.append(
        settings,
        {
            "policy": "D73-v1",
            "request_id": str(identity or uuid.uuid4()),
            "user_id": str(uuid.uuid4()),
        },
    )


def test_existing_identity_and_keys_preserved_and_connection_repeat_is_idempotent(storage):
    s, store = storage
    original = journal.read(s)[0]
    keys = s.erasure_journal_key.get_secret_value(), s.erasure_hold_key.get_secret_value()
    receipt(s)
    result = connect(storage)
    assert result["journal_id"] == original["journal_id"] and result["receipts"] == 1
    count = store.puts
    assert b2.bootstrap(s)["genesis_sha256"] == result["genesis_sha256"]
    assert b2.mirror(s)["verified"] and store.puts == count
    assert keys == (s.erasure_journal_key.get_secret_value(), s.erasure_hold_key.get_secret_value())
    assert not s.erasure_journal_external_ready  # B2 uses real verification, not this SSH boolean.


def test_unbound_nonempty_store_and_wrong_identity_rejected(storage):
    s, store = storage
    result = connect(storage)
    (s.erasure_journal_root / ".b2-bootstrap").unlink()
    with pytest.raises(JournalError, match="B2_REMOTE_NOT_EMPTY"):
        b2.bootstrap(s)
    assert result["journal_id"] == s.erasure_b2_journal_id
    s.erasure_b2_journal_id = str(uuid.uuid4())
    with pytest.raises(JournalError):
        b2.mirror(s)


def test_no_pin_or_forged_ready_flag_cannot_start(storage):
    s, _ = storage
    connect(storage)
    s.erasure_b2_genesis_sha256 = ""
    s.erasure_journal_external_ready = True
    with pytest.raises(AppError):
        journal_remote.mirror(s)


@pytest.mark.parametrize("operation", ["bootstrap", "append"])
def test_timeout_after_successful_upload_resolves_without_duplicate_version(storage, operation):
    s, store = storage
    if operation == "append":
        connect(storage)
        receipt(s)
    store.lost_response = True
    if operation == "bootstrap":
        connect(storage)
    else:
        b2.mirror(s)
    count = store.puts
    assert b2.mirror(s)["verified"] and store.puts == count
    assert len({name for name, _ in store.data}) == len(store.data)


def test_offline_error_is_redacted_and_preserves_pending_receipt(storage):
    s, store = storage
    connect(storage)
    record = receipt(s)
    store.fail = True
    with pytest.raises(AppError) as error:
        journal_remote.mirror(s)
    assert "synthetic-secret" not in error.value.message
    assert (s.erasure_journal_root / (record["request_id"] + ".receipt")).exists()
    store.fail = False
    assert b2.mirror(s)["verified"]


@pytest.mark.parametrize(
    "attack", ["hash", "signature", "gap", "fork", "marker", "expiry", "governance", "tail"]
)
def test_remote_corruption_and_rollback_fail_closed(storage, attack):
    s, store = storage
    connect(storage)
    receipt(s)
    b2.mirror(s)
    latest = max(store.data)
    raw, retention = store.data[latest]
    if attack == "marker":
        store.markers = True
    elif attack == "gap":
        del store.data[min(store.data)]
    elif attack == "tail":
        del store.data[latest]
    elif attack == "signature":
        store.data[latest] = raw[:-3] + b"bad", retention
    elif attack == "hash":
        value = b2.decode(s, raw)
        data = {**value["data"], "sha256": "0" * 64}
        store.data[latest] = (
            b2.node(s, value["sequence"], value["previous"], "receipt", data, value["until"]),
            retention,
        )
    elif attack == "fork":
        value = b2.decode(s, raw)
        alternative = b2.node(
            s, value["sequence"], value["previous"], "renewal", {}, value["until"]
        )
        store.data[latest[0], "conflict"] = alternative, retention
    elif attack == "expiry":
        store.data[latest] = raw, {**retention, "RetainUntilDate": b2.now() - timedelta(seconds=1)}
    else:
        store.data[latest] = raw, {**retention, "Mode": "GOVERNANCE"}
    with pytest.raises(AppError):
        journal_remote.mirror(s)


def test_identical_duplicate_versions_are_safe_and_etag_is_not_used(storage):
    s, store = storage
    connect(storage)
    old = min(store.data)
    store.data[old[0], "identical-retry"] = store.data[old]
    assert b2.mirror(s)["verified"]


def test_parallel_deletions_use_existing_volume_lock_and_one_chain(storage):
    s, store = storage
    connect(storage)

    def action(_):
        receipt(s)
        return b2.mirror(s)

    with ThreadPoolExecutor(max_workers=5) as pool:
        results = list(pool.map(action, range(10)))
    assert all(r["verified"] for r in results)
    chain = b2.scan(store, s, genesis=s.erasure_b2_genesis_sha256)
    assert len(chain["entries"]) == 10 and len(chain["nodes"]) == 11


def test_signed_horizon_and_all_versions_are_extended_before_expiry(storage, monkeypatch):
    s, store = storage
    connect(storage)
    old = b2.now()
    monkeypatch.setattr(b2, "now", lambda: old + timedelta(days=320))
    result = b2.mirror(s)
    assert result["sequence"] == 1
    chain = b2.scan(store, s)
    assert chain["nodes"][-1]["kind"] == "renewal"
    assert all(r["RetainUntilDate"] >= chain["nodes"][-1]["until"] for _, r in store.data.values())
    monkeypatch.setattr(b2, "now", lambda: old + timedelta(days=800))
    with pytest.raises(JournalError, match="B2_EXPIRED"):
        b2.mirror(s)


def test_local_rollback_and_loss_require_explicit_recovery_of_same_journal(storage):
    s, _ = storage
    connect(storage)
    original_anchor = (s.erasure_journal_root / ".anchor").read_bytes()
    record = receipt(s)
    b2.mirror(s)
    (s.erasure_journal_root / (record["request_id"] + ".receipt")).unlink()
    (s.erasure_journal_root / ".anchor").write_bytes(original_anchor)
    with pytest.raises(JournalError, match="B2_LOCAL_ROLLBACK"):
        b2.mirror(s)
    assert b2.restore(s)["receipts"] == 1
    for path in s.erasure_journal_root.iterdir():
        if path.is_file():
            path.unlink()
    with pytest.raises(FileNotFoundError):
        b2.mirror(s)
    assert b2.restore(s)["journal_id"] == s.erasure_b2_journal_id
    assert b2.mirror(s)["verified"]


def test_export_requires_fresh_b2_confirmation_without_ssh_ack(storage):
    s, store = storage
    connect(storage)
    target = io.BytesIO()
    journal_remote.export_current(s, target)
    assert target.getvalue() and not (s.erasure_journal_root / ".mirror-ack").exists()
    store.fail = True
    with pytest.raises(AppError):
        journal_remote.export_current(s, io.BytesIO())


@pytest.mark.parametrize("available", [True, False, "ambiguous"])
def test_real_erasure_waits_for_b2_and_retry_is_idempotent(
    storage, members, clients, migration_engine, available
):
    s, store = storage
    connect(storage)
    staff = staff_member(clients, migration_engine)
    removal = request_removal(members[0]) | {"user_id": members[0][1]["user"]["id"]}
    store.fail = not available
    original_put = store.put
    if available == "ambiguous":

        def lost(*args):
            original_put(*args)
            store.fail = True
            raise TimeoutError("synthetic response lost and reads unavailable")

        store.put = lost
    result = execute(staff, removal)
    if not available or available == "ambiguous":
        assert result.status_code == 503
        assert members[0][0].get("/api/v1/me").json()["profile"] is not None
        store.fail = False
        store.put = original_put
        removal = staff[0].get(f"/api/v1/admin/erasure-requests/{removal['id']}").json()
        result = execute(staff, removal)
    assert result.status_code == 200 and result.json()["state"] == "completed", result.text
    assert members[0][0].get("/api/v1/me").status_code == 401
    count = store.puts
    execute(staff, result.json())
    assert b2.mirror(s)["verified"] and store.puts == count


def test_missing_remote_store_is_never_reinitialized(storage):
    s, store = storage
    connect(storage)
    writes = store.puts
    store.data.clear()
    with pytest.raises(JournalError):
        b2.mirror(s)
    assert store.puts == writes


def test_parallel_account_erasure_commits_both_against_one_b2_chain(
    storage, members, clients, migration_engine
):
    s, store = storage
    connect(storage)
    staff = staff_member(clients, migration_engine)
    removals = [
        request_removal(member) | {"user_id": member[1]["user"]["id"]} for member in members
    ]
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda value: execute(staff, value), removals))
    assert all(r.status_code == 200 and r.json()["state"] == "completed" for r in results)
    chain = b2.scan(store, s, genesis=s.erasure_b2_genesis_sha256)
    assert set(chain["entries"]) == {r["id"] for r in removals}
    assert len(chain["nodes"]) == 3
    assert all(member[0].get("/api/v1/me").status_code == 401 for member in members)


def test_crash_after_upload_before_checkpoint_is_recoverable(storage, monkeypatch):
    s, store = storage
    connect(storage)
    receipt(s)
    real = b2.checkpoint
    monkeypatch.setattr(
        b2, "checkpoint", lambda *a: (_ for _ in ()).throw(OSError("synthetic crash"))
    )
    with pytest.raises(OSError):
        b2.mirror(s)
    writes = store.puts
    monkeypatch.setattr(b2, "checkpoint", real)
    assert b2.mirror(s)["verified"] and store.puts == writes


def test_daily_maintenance_reuses_network_verification_and_retries(storage, monkeypatch):
    s, store = storage
    connect(storage)
    calls = []
    real = b2.mirror

    def checked(settings):
        calls.append(True)
        return real(settings)

    monkeypatch.setattr(b2, "mirror", checked)
    assert asyncio.run(b2.maintenance(s, 100, 99)) == 100
    assert not calls
    assert asyncio.run(b2.maintenance(s, 100, 100)) == 86500
    assert len(calls) == 1
    store.fail = True
    assert asyncio.run(b2.maintenance(s, 100, 101)) == 401
    assert len(calls) == 2
    s.erasure_journal_backend = "ssh"
    assert asyncio.run(b2.maintenance(s, 100, 102)) == 100
    assert len(calls) == 2
