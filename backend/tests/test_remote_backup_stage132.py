import hashlib
import importlib.util
import io
import json
import uuid
from pathlib import Path

import pytest
from test_accounts import clients as clients
from test_plans import members as members

from poidem.api.errors import AppError
from poidem.services import erasure_journal as journal
from poidem.services import journal_remote


def module(name):
    spec = importlib.util.spec_from_file_location(
        name, Path(__file__).parents[2] / "deploy" / f"{name}.py"
    )
    value = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(value)
    return value


def put(receiver, root, name, data, *, kind="backup", journal_id=None, digest=None):
    digest = digest or hashlib.sha256(data).hexdigest()
    return receiver.receive(
        root, kind, f"put {name} {len(data)} {digest}", io.BytesIO(data), journal_id=journal_id
    )


def test_append_only_receiver_is_idempotent_and_upload_key_cannot_delete(tmp_path):
    receiver = module("backup_receiver")
    root = tmp_path / "daily"
    root.mkdir(mode=0o700)
    name = "poidem-20261130T000000Z-" + uuid.uuid4().hex + ".tar.age"
    data = b"synthetic-encrypted-archive"
    assert put(receiver, root, name, data)["verified"]
    assert put(receiver, root, name, data)["verified"]
    with pytest.raises(ValueError):
        put(receiver, root, name, b"replacement")
    with pytest.raises(ValueError):
        put(receiver, root, name + "other", data)
    for command in (
        "rm -rf /",
        "sh",
        "prune 1",
        "head",
        "scp -t /tmp/file",
        "put ../escape 3 " + "0" * 64,
    ):
        with pytest.raises(ValueError):
            receiver.receive(root, "backup", command, io.BytesIO())
    assert (root / name).read_bytes() == data
    assert not list(root.glob(".upload-*"))


def test_corrupted_and_incomplete_uploads_never_commit(tmp_path):
    receiver = module("backup_receiver")
    root = tmp_path / "daily"
    root.mkdir(mode=0o700)
    name = "poidem-20261130T000000Z-" + uuid.uuid4().hex + ".tar.age"
    with pytest.raises(ValueError):
        put(receiver, root, name, b"corrupted", digest="0" * 64)
    with pytest.raises(ValueError):
        receiver.receive(root, "backup", f"put {name} 100 " + "0" * 64, io.BytesIO(b"short"))
    assert not (root / name).exists() and not list(root.glob(".upload-*"))


def test_storage_owner_retention_uses_received_time_and_preserves_journal(tmp_path):
    receiver = module("backup_receiver")
    retention = module("storage_retention")
    root = tmp_path / "daily"
    root.mkdir(mode=0o700)
    name = "poidem-19990101T000000Z-" + uuid.uuid4().hex + ".tar.age"
    put(receiver, root, name, b"synthetic")
    received = json.loads((root / (name + ".receipt.json")).read_text())["received_at"]
    assert retention.prune(root, at=received + 13 * 86400) == 0
    journal_file = root / "journal-must-not-expire.tar"
    journal_file.write_bytes(b"private encrypted receipt")
    assert retention.prune(root, at=received + 15 * 86400) == 1
    assert journal_file.exists()


def test_journal_generations_reject_rollback_without_sending_keys(
    api_settings, tmp_path, monkeypatch
):
    receiver = module("backup_receiver")
    root = tmp_path / "independent-journal"
    root.mkdir(mode=0o700)
    api_settings.erasure_journal_ssh_config = tmp_path / "ssh_config"
    api_settings.erasure_journal_external_ready = True
    identity = journal.read(api_settings)[0]["journal_id"]
    sent = []

    def upload(path, *args, **kwargs):
        raw = path.read_bytes()
        sent.append((path.name, raw))
        return put(receiver, root, path.name, raw, kind="journal", journal_id=identity)

    monkeypatch.setattr(journal_remote, "upload", upload)
    assert journal_remote.mirror(api_settings)["sequence"] == 1
    request = str(uuid.uuid4())
    journal.append(
        api_settings, {"policy": "D73-v1", "request_id": request, "user_id": str(uuid.uuid4())}
    )
    assert journal_remote.mirror(api_settings)["sequence"] == 2
    assert journal_remote.mirror(api_settings)["sequence"] == 2
    assert len(sent) == 2  # Cached encrypted acknowledgement avoids another upload.
    assert journal_remote.mirror(api_settings, force=True)["sequence"] == 2
    assert len(sent) == 3  # Restore freshness must consult independent storage again.
    assert api_settings.erasure_journal_key.get_secret_value().encode() not in sent[-1][1]
    with pytest.raises(ValueError):
        put(receiver, root, sent[0][0], sent[0][1], kind="journal", journal_id=identity)
    assert (
        receiver.receive(root, "journal", "head", io.BytesIO(), journal_id=identity)["sequence"]
        == 2
    )


def test_production_journal_requires_config_and_confirmed_storage(
    api_settings, tmp_path, monkeypatch
):
    api_settings.app_env = "production"
    with pytest.raises(AppError):
        journal_remote.mirror(api_settings)
    api_settings.erasure_journal_ssh_config = tmp_path / "ssh"
    with pytest.raises(AppError):
        journal_remote.mirror(api_settings)
    api_settings.erasure_journal_external_ready = True

    def failed(*a, **k):
        raise OSError("synthetic-secret-error")

    monkeypatch.setattr(journal_remote, "upload", failed)
    with pytest.raises(AppError) as error:
        journal_remote.mirror(api_settings)
    assert "synthetic-secret" not in error.value.message


def test_full_export_never_substitutes_local_ack_for_production(api_settings):
    api_settings.app_env = "production"
    output = io.BytesIO()
    with pytest.raises(AppError):
        journal_remote.export_current(api_settings, output)
    assert output.getvalue() == b""


@pytest.mark.parametrize("body", [b"[]", b"null", b"true", b"{}"])
def test_malformed_storage_ack_never_succeeds(tmp_path, monkeypatch, body):
    from types import SimpleNamespace

    from poidem import ssh_transport

    archive = tmp_path / ("poidem-20261130T000000Z-" + uuid.uuid4().hex + ".tar.age")
    archive.write_bytes(b"synthetic ciphertext")
    config = tmp_path / "ssh"
    config.write_text("synthetic configuration")
    monkeypatch.setattr(
        ssh_transport.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=0, stdout=body)
    )
    with pytest.raises(RuntimeError):
        ssh_transport.upload(archive, config, "synthetic")
    assert archive.exists()


def test_missing_remote_ack_cannot_erase_real_profile(
    members, clients, migration_engine, api_settings, tmp_path, monkeypatch
):
    from test_erasure_safety_stage131 import staff_member
    from test_erasure_stage131 import execute, request_removal

    staff = staff_member(clients, migration_engine)
    row = request_removal(members[0]) | {"user_id": members[0][1]["user"]["id"]}
    api_settings.erasure_journal_ssh_config = tmp_path / "synthetic-ssh"
    api_settings.erasure_journal_external_ready = True

    def unavailable(*args, **kwargs):
        raise OSError("synthetic-sensitive-network-details")

    monkeypatch.setattr(journal_remote, "upload", unavailable)
    response = execute(staff, row)
    assert response.status_code == 503
    assert "synthetic-sensitive" not in response.text
    assert members[0][0].get("/api/v1/me").json()["profile"] is not None
    detail = staff[0].get(f"/api/v1/admin/erasure-requests/{row['id']}").json()
    assert detail["state"] == "processing" and not detail["erased"]
