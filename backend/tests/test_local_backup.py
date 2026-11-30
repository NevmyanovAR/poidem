"""Only temporary synthetic snapshots; no working database or SSH host."""

import io
import json
import os
import subprocess
import sys
import tarfile
from pathlib import Path
from types import SimpleNamespace

import pytest

DEPLOY = Path(__file__).resolve().parents[2] / "deploy"
sys.path.insert(0, str(DEPLOY))
import backup_bundle as bundle  # noqa: E402
import backup_download as download  # noqa: E402
import local_backup as local  # noqa: E402


@pytest.fixture
def fixture(tmp_path):
    root = tmp_path / "app"
    folder = root / "backups/20261130T000000Z-123"
    folder.mkdir(parents=True)
    for name in bundle.CORE | {"journal.tar"}:
        (folder / name).write_bytes(("synthetic " + name).encode())
    (root / "deploy/nginx").mkdir(parents=True)
    (root / "deploy/nginx/app.conf.template").write_text("synthetic nginx")
    (root / "compose.production.yaml").write_text("synthetic compose")
    env = root / "deploy/production.env"
    env.write_text("ERASURE_JOURNAL_KEY=synthetic-test-value\n")
    backup = root / "deploy/backup.env"
    backup.write_text("BACKUP_DESTINATION=local\n")
    return root, folder, env, backup


def archive_fixture(fixture, *, corrupt=False, extra=None):
    root, folder, env, backup = fixture
    sources = bundle.sources(root, folder, env, backup)
    manifest = {
        "format": "poidem-full-v1",
        "snapshot": folder.name,
        "files": {
            n: {"size": p.stat().st_size, "sha256": bundle.sha(p)} for n, p in sources.items()
        },
    }
    if corrupt:
        manifest["files"][next(iter(sources))]["sha256"] = "0" * 64
    target = root / "synthetic.tar"
    with tarfile.open(target, "w") as tar:
        for name, path in sources.items():
            tar.add(path, arcname=name, recursive=False)
        raw = json.dumps(manifest).encode()
        info = tarfile.TarInfo("bundle-manifest.json")
        info.size = len(raw)
        tar.addfile(info, io.BytesIO(raw))
        if extra:
            info = tarfile.TarInfo(extra)
            tar.addfile(info, io.BytesIO())
    return target


def test_full_kit_checksums_configs_and_journal_roundtrip(fixture):
    root, folder, env, _ = fixture
    path = archive_fixture(fixture)
    destination = root / "isolated-recovery"
    restored = bundle.unpack(path, destination)
    assert restored.name == folder.name
    assert (restored / "database.dump").read_bytes() == (folder / "database.dump").read_bytes()
    assert (restored / "media.tar").read_bytes() == (folder / "media.tar").read_bytes()
    assert (destination / "recovery/production.env").read_bytes() == env.read_bytes()
    assert (destination / "recovery/journal.tar").exists()
    with pytest.raises(ValueError):
        bundle.unpack(path, destination)


@pytest.mark.parametrize("change", ["checksum", "traversal", "duplicate"])
def test_invalid_bundle_rejected_before_destination_created(fixture, change):
    path = archive_fixture(
        fixture,
        corrupt=change == "checksum",
        extra={"traversal": "../escape", "duplicate": "bundle-manifest.json"}.get(change),
    )
    destination = fixture[0] / "must-not-exist"
    with pytest.raises(ValueError):
        bundle.unpack(path, destination)
    assert not destination.exists()


def test_offline_identity_cannot_accidentally_enter_full_kit(fixture):
    root, folder, env, backup = fixture
    env.write_text("AGE-SECRET-KEY-not-a-real-key")
    with pytest.raises(ValueError):
        bundle.sources(root, folder, env, backup)


def test_failed_encryption_never_publishes_or_leaves_its_partial(fixture, monkeypatch):
    root, folder, env, backup = fixture
    target = root / "failed.tar.age"

    class BrokenInput(io.BytesIO):
        def write(self, data):
            raise BrokenPipeError("synthetic encryption failure")

        def close(self):
            super().close()
            raise BrokenPipeError("synthetic closed encryption pipe")

    def failed(*args, **kwargs):
        target.with_name(target.name + ".partial").write_bytes(b"incomplete ciphertext")
        return SimpleNamespace(stdin=BrokenInput(), poll=lambda: 1, wait=lambda **kw: 1)

    monkeypatch.setattr(bundle.subprocess, "Popen", failed)
    with pytest.raises((OSError, RuntimeError)):
        bundle.encrypt(
            folder, root, env, backup, root / "public-recipients", target, max_bytes=1000
        )
    assert not target.exists() and not target.with_name(target.name + ".partial").exists()


def test_insufficient_space_rejects_without_deleting_previous_copy():
    metrics = {
        "database_bytes": 1000,
        "media_bytes": 1000,
        "journal_bytes": 1000,
        "disk_total_bytes": 10**10,
        "disk_free_bytes": 10**8,
        "encrypted_archives_bytes": 0,
    }
    with pytest.raises(local.BackupError, match="Недостаточно места"):
        local.space(metrics, {})
    metrics["disk_free_bytes"] = 8 * 10**9
    assert local.space(metrics, {})[0] > 0
    with pytest.raises(local.BackupError):
        local.space(metrics, {"BACKUP_MAX_BYTES": "1"})


def test_measure_accepts_existing_preflight_output(tmp_path, monkeypatch):
    monkeypatch.setattr(local, "ROOT", tmp_path)
    monkeypatch.setattr(
        local.previous,
        "run",
        lambda *a: (
            b'Configuration valid\n{"database_bytes":10,"media_bytes":20,"journal_bytes":30}\n'
        ),
    )
    result = local.measure()
    assert result["database_bytes"] == 10 and result["latest_archive_bytes"] is None


def completed(root, *, marker="a", age=0):
    path = root / ("poidem-20261130T000000Z-" + marker * 32 + ".tar.age")
    path.write_bytes(b"age-encryption.org/v1\nsynthetic-encrypted-bytes")
    row = {
        "name": path.name,
        "size": path.stat().st_size,
        "sha256": bundle.sha(path),
        "format": "poidem-full-v1",
        "created_at": "2026-11-30T00:00:00+00:00",
    }
    path.with_name(path.name + ".json").write_text(json.dumps(row))
    path.with_name(path.name + ".sha256").write_text(row["sha256"])
    if age:
        os.utime(path, (age, age))
    return path


def test_descriptor_ignores_partial_and_refuses_modified_archive(tmp_path):
    root = tmp_path / "app"
    backups = root / "backups"
    backups.mkdir(parents=True)
    (backups / "unfinished.partial").write_bytes(b"not a backup")
    with pytest.raises(ValueError):
        download.describe(root)
    path = completed(backups)
    (backups / "incomplete.tar.age.json").write_text('{"unfinished":')
    assert download.describe(root)["name"] == path.name
    path.write_bytes(b"corrupt")
    with pytest.raises(ValueError):
        download.describe(root)


def test_rotation_only_completed_expired_and_never_newest(tmp_path):
    old = completed(tmp_path, age=1)
    newest = completed(tmp_path, marker="b", age=1)
    partial = tmp_path / "incomplete.partial"
    partial.write_bytes(b"do not delete unrelated files")
    local.rotate(tmp_path, 3, newest, at=10 * 86400)
    assert not old.exists() and newest.exists() and partial.exists()


def test_missing_public_key_fails_before_any_process(fixture, monkeypatch):
    root, _, env, backup = fixture
    monkeypatch.setenv("POIDEM_PRODUCTION_ENV", str(env))
    monkeypatch.setattr(local, "ROOT", root)
    monkeypatch.setattr(
        subprocess, "run", lambda *a, **k: pytest.fail("Must fail before process launch")
    )
    args = SimpleNamespace(
        measure=False, retry_archive=None, trial=True, check=False, env_file=backup
    )
    with pytest.raises(local.BackupError):
        local.execute({"BACKUP_RECIPIENTS_FILE": str(root / "missing")}, args)


@pytest.mark.parametrize("code", [0, 1])
def test_create_new_uses_existing_systemd_unit_and_never_falls_back(fixture, monkeypatch, code):
    root = fixture[0]
    monkeypatch.setattr(download, "ROOT", root)
    monkeypatch.setattr("sys.argv", ["backup_download.py", "describe", "--create"])
    calls = []

    def invoke(args, **kwargs):
        calls.append(args)
        return SimpleNamespace(returncode=code)

    monkeypatch.setattr(download.subprocess, "run", invoke)
    monkeypatch.setattr(
        download,
        "describe",
        lambda: (
            {"format": "poidem-full-v1"}
            if code == 0
            else pytest.fail("No fallback after failed backup")
        ),
    )
    if code:
        with pytest.raises(ValueError):
            download.main()
    else:
        download.main()
    assert calls == [["sudo", "-n", "/usr/bin/systemctl", "start", "poidem-backup.service"]]


def test_temporary_cleanup_rejects_foreign_or_symlinked_files(fixture, monkeypatch):
    root, folder, *_ = fixture
    monkeypatch.setattr(local, "ROOT", root)
    (folder / "unexpected").write_text("preserve")
    with pytest.raises(ValueError):
        local.cleanup(folder)
    assert (folder / "unexpected").exists()
    (folder / "unexpected").unlink()
    local.cleanup(folder)
    assert not folder.exists()
