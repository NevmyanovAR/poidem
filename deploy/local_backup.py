"""Local destination for the existing scheduled backup, not another scheduler."""

import json
import os
import re
import shutil
import subprocess
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

import backup_bundle as bundle
import scheduled_backup as previous

ROOT = Path(__file__).resolve().parents[1]


class BackupError(RuntimeError):
    safe_backup_error = True


def measure():
    rows = (
        previous.run(["bash", "deploy/production.sh", "backup-size"])
        .decode()
        .splitlines()
    )
    sizes = json.loads(rows[-1])
    if set(sizes) != {"database_bytes", "media_bytes", "journal_bytes"} or any(
        not isinstance(n, int) or isinstance(n, bool) or n < 0 for n in sizes.values()
    ):
        raise ValueError("Invalid backup size measurement")
    root = ROOT / "backups"
    root.mkdir(mode=0o700, exist_ok=True)
    usage = shutil.disk_usage(root)
    archives = [
        p
        for p in root.iterdir()
        if p.is_file()
        and not p.is_symlink()
        and re.fullmatch(bundle.ARCHIVE_NAME, p.name)
    ]
    return sizes | {
        "disk_total_bytes": usage.total,
        "disk_free_bytes": usage.free,
        "encrypted_archives_bytes": sum(p.stat().st_size for p in archives),
        "latest_archive_bytes": max(archives, key=lambda p: p.stat().st_mtime)
        .stat()
        .st_size
        if archives
        else None,
    }


def space(metrics, raw):
    headroom = max(
        int(raw.get("BACKUP_MIN_FREE_BYTES", 2147483648)),
        metrics["disk_total_bytes"] // 10,
    )
    if headroom < 64 * 1024 * 1024:
        raise ValueError("Disk headroom is too small")
    estimate = (
        3
        * (
            metrics["database_bytes"]
            + metrics["media_bytes"]
            + metrics["journal_bytes"]
        )
        + 64 * 1024 * 1024
    )
    available = metrics["disk_free_bytes"] - headroom
    budget = int(raw.get("BACKUP_MAX_BYTES") or metrics["disk_total_bytes"])
    room = min(available, budget - metrics["encrypted_archives_bytes"])
    if room < estimate:
        raise BackupError(
            "Недостаточно места: копия не начата, приложение не останавливалось"
        )
    return room, estimate, headroom


def cleanup(folder):
    if folder.parent != (ROOT / "backups") or not re.fullmatch(
        r"[0-9]{8}T[0-9]{6}Z-[0-9]+", folder.name
    ):
        raise ValueError("Unsafe temporary backup directory")
    if not folder.exists():
        return
    rows = list(folder.iterdir())
    if any(
        p.is_symlink() or not p.is_file() or p.name not in bundle.CORE | {"journal.tar"}
        for p in rows
    ):
        raise ValueError("Unexpected temporary files; operator cleanup required")
    for path in rows:
        path.unlink()
    folder.rmdir()


def execute(raw, args):
    if args.measure:
        print(json.dumps(measure()))
        return
    if args.retry_archive:
        raise ValueError("Local mode has no remote upload retry")
    recipients = Path(raw.get("BACKUP_RECIPIENTS_FILE", ""))
    envfile = Path(
        os.environ.get("POIDEM_PRODUCTION_ENV", ROOT / "deploy/production.env")
    ).absolute()
    backup_env = (args.env_file or ROOT / "deploy/backup.env").absolute()
    for path in (recipients, envfile, backup_env):
        if not path.is_absolute() or path.is_symlink() or not path.is_file():
            raise BackupError(
                "Не найден обязательный файл конфигурации или public age recipients"
            )
    public = recipients.read_text()
    if not any(n.startswith("age1") for n in public.splitlines()) or "SECRET" in public:
        raise ValueError("Only public age recipients are allowed on the VPS")
    if not shutil.which("age"):
        raise BackupError("age не установлен; приложение не останавливалось")
    validation = subprocess.run(
        ["age", "-R", str(recipients), "-o", os.devnull],
        input=b"",
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    if validation.returncode:
        raise BackupError(
            "Некорректный public age recipient; приложение не останавливалось"
        )
    if not args.trial:
        days = raw.get("BACKUP_LOCAL_RETENTION_DAYS", "")
        if (
            raw.get("BACKUP_POLICY_APPROVED") != "true"
            or not re.fullmatch(r"(?:[1-9]|1[0-4])", days)
            or not raw.get("BACKUP_MAX_BYTES")
        ):
            raise BackupError(
                "Измерьте пробную копию и задайте срок 1–14 дней и бюджет диска"
            )
    if args.check:
        space(measure(), raw)
        print(
            "Local configuration and free space checked; no backup or rotation performed"
        )
        return
    if os.name != "posix":
        raise ValueError("Local scheduled backup is Ubuntu-only")
    import fcntl

    lockpath = ROOT / "deploy/releases/backup.lock"
    lockpath.parent.mkdir(parents=True, exist_ok=True)
    with lockpath.open("a+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        metrics = measure()
        limit, estimate, headroom = space(metrics, raw)
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        folder = ROOT / "backups" / f"{stamp}-{int(uuid.uuid4().hex[:8], 16)}"
        target = folder.parent / f"poidem-{stamp}-{uuid.uuid4().hex}.tar.age"
        started = time.monotonic()
        environment = {
            **os.environ,
            "POIDEM_BACKUP_FULL": "true",
            "POIDEM_BACKUP_DIRECTORY": str(folder),
        }
        try:
            result = subprocess.run(
                [
                    "bash",
                    "deploy/production.sh",
                    "scheduled-backup",
                    "--confirm-local-bot-stopped",
                ],
                cwd=ROOT,
                env=environment,
                capture_output=True,
                check=False,
            )
            if result.returncode:
                raise BackupError(
                    "Создание снимка или возобновление API/бота не завершено; проверьте сервисы"
                )
            previous.verify_source(folder)
            match = re.search(rb"Backup downtime seconds: ([0-9]+)", result.stdout)
            if not match:
                raise RuntimeError("Backup resume/downtime confirmation missing")
            limit = min(limit, shutil.disk_usage(folder.parent).free - headroom)
            if limit < 1024 * 1024:
                raise BackupError(
                    "Недостаточно места для шифрования; API и бот уже возобновлены"
                )
            receipt = bundle.encrypt(
                folder, ROOT, envfile, backup_env, recipients, target, max_bytes=limit
            )
            receipt |= {
                "name": target.name,
                "created_at": datetime.now(UTC).isoformat(),
                "format": "poidem-full-v1",
                "downtime_seconds": int(match[1]),
                "elapsed_seconds": round(time.monotonic() - started, 2),
                "disk_free_before": metrics["disk_free_bytes"],
                "estimated_peak_bytes": estimate,
                "reserved_free_bytes": headroom,
            }
            target.with_name(target.name + ".sha256").write_text(
                receipt["sha256"] + "\n"
            )
            # Receipt is the final completion marker; downloads ignore partial jobs.
            marker = target.with_name(target.name + ".json")
            temporary_marker = marker.with_name(marker.name + ".partial")
            try:
                with temporary_marker.open("x") as output:
                    output.write(json.dumps(receipt))
                    output.flush()
                    os.fsync(output.fileno())
                os.link(temporary_marker, marker)
            finally:
                temporary_marker.unlink(missing_ok=True)
            if not args.trial:
                rotate(folder.parent, int(raw["BACKUP_LOCAL_RETENTION_DAYS"]), target)
            print(json.dumps(receipt))
        finally:
            cleanup(folder)


def rotate(root, days, newest, *, at=None):
    cutoff = (time.time() if at is None else at) - days * 86400
    for path in root.iterdir():
        if (
            path == newest
            or path.is_symlink()
            or not re.fullmatch(bundle.ARCHIVE_NAME, path.name)
        ):
            continue
        receipt = path.with_name(path.name + ".json")
        if (
            path.stat().st_mtime >= cutoff
            or not receipt.is_file()
            or receipt.is_symlink()
        ):
            continue
        previous.verify_encrypted(path)
        path.unlink()
        path.with_name(path.name + ".sha256").unlink()
        receipt.unlink()
