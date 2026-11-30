"""SSH-side descriptor: only completed encrypted full bundles, no secret output."""

import argparse
import json
import re
import subprocess
from pathlib import Path

import backup_bundle as bundle

ROOT = Path(__file__).resolve().parents[1]


def describe(root=ROOT):
    rows = []
    for marker in (root / "backups").glob("*.tar.age.json"):
        if marker.is_symlink():
            continue
        try:
            row = json.loads(marker.read_text())
        except (ValueError, OSError):
            continue  # An unfinished completion marker cannot be downloaded.
        if not isinstance(row, dict):
            continue
        name = row.get("name", "")
        if (
            not re.fullmatch(bundle.ARCHIVE_NAME, name)
            or row.get("format") != "poidem-full-v1"
        ):
            continue
        path = marker.parent / name
        if (
            path.is_symlink()
            or not path.is_file()
            or path.stat().st_size != row["size"]
        ):
            continue
        with path.open("rb") as source:
            if not source.read(32).startswith(b"age-encryption.org/v1\n"):
                continue
        rows.append((row["created_at"], path, row))
    if not rows:
        raise ValueError(
            "Готовая зашифрованная копия не найдена; используйте -CreateNew после настройки резервирования"
        )
    _, path, row = max(rows, key=lambda r: r[0])
    if bundle.sha(path) != row["sha256"]:
        raise ValueError("Контрольная сумма копии неверна; скачивание отменено")
    return {key: row[key] for key in ("name", "size", "sha256", "created_at", "format")}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["describe"])
    parser.add_argument("--create", action="store_true")
    args = parser.parse_args()
    if args.create:
        from configure import read_env

        path = ROOT / "deploy/backup.env"
        if read_env(path).get("BACKUP_DESTINATION") != "local":
            raise ValueError(
                "Для ручного создания настройте локальный режим резервирования"
            )
        result = subprocess.run(
            [
                "sudo",
                "-n",
                "/usr/bin/systemctl",
                "start",
                "poidem-backup.service",
            ],
            cwd=ROOT,
            capture_output=True,
            check=False,
        )
        if result.returncode:
            raise ValueError(
                "Резервирование не завершено; проверьте systemd unit, sudoers, место, ключи и журнал"
            )
    print(json.dumps(describe(), ensure_ascii=True))


if __name__ == "__main__":
    try:
        main()
    except Exception:  # noqa: BLE001 -- never print subprocess/configuration secrets
        raise SystemExit(
            "Backup unavailable; check configuration, disk and completed copy; no secrets printed"
        ) from None
