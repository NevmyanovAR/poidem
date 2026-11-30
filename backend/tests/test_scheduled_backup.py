import hashlib
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest


def module():
    path = Path(__file__).resolve().parents[2] / "deploy/scheduled_backup.py"
    spec = importlib.util.spec_from_file_location("scheduled_backup_test", path)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


def values(tmp_path):
    recipients, config = tmp_path / "recipients", tmp_path / "ssh-config"
    recipients.write_text("age1synthetic-public-recipient\n")
    config.write_text("Host synthetic-backup\n  Hostname backup.invalid\n")
    for path in (recipients, config):
        path.chmod(0o600)
    return {
        "BACKUP_POLICY_APPROVED": "true",
        "BACKUP_APPEND_ONLY_APPROVED": "true",
        "BACKUP_LOCAL_RETENTION_DAYS": "14",
        "BACKUP_REMOTE_RETENTION_DAYS": "14",
        "BACKUP_RECIPIENTS_FILE": str(recipients),
        "BACKUP_SSH_CONFIG": str(config),
        "BACKUP_SSH_HOST": "synthetic-backup",
        "BACKUP_REMOTE_DIRECTORY": "/srv/poidem-backups",
    }


@pytest.mark.parametrize(
    "change",
    [
        {"BACKUP_POLICY_APPROVED": "false"},
        {"BACKUP_APPEND_ONLY_APPROVED": "false"},
        {"BACKUP_LOCAL_RETENTION_DAYS": ""},
        {"BACKUP_REMOTE_RETENTION_DAYS": "0"},
        {"BACKUP_REMOTE_RETENTION_DAYS": "30"},
        {"BACKUP_LOCAL_RETENTION_DAYS": "7"},
        {"BACKUP_SSH_HOST": "host;echo unsafe"},
        {"BACKUP_REMOTE_DIRECTORY": "/"},
        {"BACKUP_REMOTE_DIRECTORY": "/srv/../etc"},
        {"BACKUP_REMOTE_DIRECTORY": "/srv/$(unsafe)"},
    ],
)
def test_scheduler_has_no_unapproved_retention_or_shell_defaults(tmp_path, change):
    with pytest.raises(ValueError):
        module().configuration(values(tmp_path) | change)


def test_scheduler_accepts_only_configured_public_recipients(tmp_path):
    backup = module()
    config = values(tmp_path)
    assert backup.configuration(config) == {
        key: value
        for key, value in config.items()
        if key not in ("BACKUP_POLICY_APPROVED", "BACKUP_APPEND_ONLY_APPROVED")
    }
    Path(config["BACKUP_RECIPIENTS_FILE"]).write_text("AGE-SECRET-KEY-synthetic\n")
    with pytest.raises(ValueError):
        backup.configuration(config)


def test_upload_pins_host_key_and_requires_remote_hash_before_cleanup(tmp_path, monkeypatch):
    backup = module()
    archive = tmp_path / ("poidem-20261129T000000Z-" + "a" * 32 + ".tar.age")
    archive.write_bytes(b"synthetic encrypted archive")
    calls = []

    def execute(args, **kwargs):
        calls.append(args)
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        return SimpleNamespace(
            returncode=0, stdout=json.dumps({"verified": True, "sha256": digest}).encode()
        )

    from poidem import ssh_transport

    monkeypatch.setattr(ssh_transport.subprocess, "run", execute)
    backup.upload(archive, values(tmp_path))
    assert [row[0] for row in calls] == ["ssh"]
    assert all("StrictHostKeyChecking=yes" in row and "BatchMode=yes" in row for row in calls)
    assert calls[0][-1].startswith("put ")
    monkeypatch.setattr(
        ssh_transport.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=0, stdout=b"{}")
    )
    with pytest.raises(RuntimeError):
        backup.upload(archive, values(tmp_path))
    assert archive.exists()


def test_scheduler_refuses_backup_outside_its_named_root(tmp_path, monkeypatch):
    backup = module()
    monkeypatch.setattr(backup, "ROOT", tmp_path)
    foreign = tmp_path / "foreign"
    foreign.mkdir()
    (foreign / "COMPLETE").write_text("not ours")
    with pytest.raises(ValueError):
        backup.source_folder(f"Backup complete: {foreign}\n".encode())
    assert foreign.exists()


def test_backup_errors_do_not_echo_secrets(monkeypatch):
    from types import SimpleNamespace

    backup = module()
    monkeypatch.setattr(
        backup.subprocess,
        "run",
        lambda *a, **k: SimpleNamespace(
            returncode=1, stdout=b"synthetic-secret", stderr=b"synthetic-secret"
        ),
    )
    with pytest.raises(RuntimeError) as error:
        backup.run(["irrelevant"])
    assert "synthetic-secret" not in str(error.value)


def test_corrupted_source_and_encrypted_retry_are_refused(tmp_path):
    backup = module()
    names = ("database.dump", "media.tar", "erasure-reference.json")
    for name in names:
        (tmp_path / name).write_bytes(b"synthetic-" + name.encode())
    lines = []
    for name in names:
        lines.append(hashlib.sha256((tmp_path / name).read_bytes()).hexdigest() + "  " + name)
    (tmp_path / "SHA256SUMS").write_text("\n".join(lines) + "\n")
    backup.verify_source(tmp_path)
    (tmp_path / "database.dump").write_bytes(b"corrupted")
    with pytest.raises(ValueError):
        backup.verify_source(tmp_path)
    encrypted = tmp_path / "test.tar.age"
    encrypted.write_bytes(b"synthetic ciphertext")
    encrypted.with_name(encrypted.name + ".sha256").write_text(
        hashlib.sha256(encrypted.read_bytes()).hexdigest()
    )
    backup.verify_encrypted(encrypted)
    encrypted.write_bytes(b"damaged")
    with pytest.raises(ValueError):
        backup.verify_encrypted(encrypted)


def test_check_reads_env_as_data_without_running_shell(tmp_path, monkeypatch, capsys):
    backup = module()
    config = values(tmp_path)
    env_file = tmp_path / "backup.env"
    env_file.write_text(
        "\n".join(key + "=" + value for key, value in config.items())
        + "\nUNUSED=$(this_must_not_execute)\n"
    )
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "deploy"))
    monkeypatch.setattr("sys.argv", ["scheduled_backup.py", "--check", "--env-file", str(env_file)])
    monkeypatch.setattr(backup, "run", lambda args: pytest.fail("No commands in check mode"))
    backup.main()
    assert "no transfer or pruning" in capsys.readouterr().out
