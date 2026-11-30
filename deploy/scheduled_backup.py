"""Ubuntu scheduler: existing consistent backup → age → verified off-host copy.

No decryption identity on the application VPS. No retention defaults. No secrets
or raw subprocess errors in logs. A failed off-host copy never prunes backups.
"""

import argparse
import hashlib
import os
import re
import subprocess
import sys
import tarfile
import uuid
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def configuration(env):
    if env.get("BACKUP_POLICY_APPROVED") != "true":
        raise ValueError("Backup retention policy is not approved")
    if env.get("BACKUP_APPEND_ONLY_APPROVED") != "true":
        raise ValueError("Restricted append-only storage has not been verified")
    values = {
        name: env.get(name, "")
        for name in (
            "BACKUP_RECIPIENTS_FILE",
            "BACKUP_SSH_CONFIG",
            "BACKUP_SSH_HOST",
            "BACKUP_REMOTE_DIRECTORY",
            "BACKUP_LOCAL_RETENTION_DAYS",
            "BACKUP_REMOTE_RETENTION_DAYS",
        )
    }
    for key in ("BACKUP_LOCAL_RETENTION_DAYS", "BACKUP_REMOTE_RETENTION_DAYS"):
        if not re.fullmatch(r"[1-9][0-9]{0,3}", values[key]):
            raise ValueError("Explicit positive backup retention is required")
        if values[key] != "14":
            raise ValueError("The approved pilot retention is 14 days")
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,79}", values["BACKUP_SSH_HOST"]):
        raise ValueError("Use a dedicated SSH host alias")
    remote = values["BACKUP_REMOTE_DIRECTORY"]
    if (
        not re.fullmatch(r"/[A-Za-z0-9_./-]+", remote)
        or ".." in remote.split("/")
        or remote in ("/", "/tmp", "/home")
    ):
        raise ValueError("Use an explicitly named private remote directory")
    for key in ("BACKUP_RECIPIENTS_FILE", "BACKUP_SSH_CONFIG"):
        file = Path(values[key])
        if not file.is_absolute() or not file.is_file() or file.is_symlink():
            raise ValueError("Backup key/config file is unavailable")
        if sys.platform == "linux" and file.stat().st_mode & 0o022:
            raise ValueError("Backup config must not be writable by group/others")
    recipients = Path(values["BACKUP_RECIPIENTS_FILE"]).read_text().splitlines()
    if not any(line.startswith("age1") for line in recipients) or any(
        "SECRET" in line for line in recipients
    ):
        raise ValueError(
            "Use public age recipients; never put a decryption identity on the VPS"
        )
    return values


def run(args):
    completed = subprocess.run(args, cwd=ROOT, capture_output=True, check=False)
    if completed.returncode:
        raise RuntimeError(
            "Backup step failed; application and archive status require inspection"
        )
    return completed.stdout


def source_folder(output):
    rows = output.decode("utf-8", "replace").splitlines()
    names = [
        line.removeprefix("Backup complete: ")
        for line in rows
        if line.startswith("Backup complete: ")
    ]
    if len(names) != 1:
        raise ValueError("Cannot identify the completed backup")
    path = Path(names[0])
    if (
        path.is_symlink()
        or path.resolve().parent != (ROOT / "backups").resolve()
        or not (path / "COMPLETE").is_file()
    ):
        raise ValueError("Completed backup is outside the expected directory")
    return path.resolve()


def upload(archive, values):
    sys.path.insert(0, str(ROOT / "backend/src"))
    from poidem.ssh_transport import upload as append_upload

    return append_upload(
        archive, values["BACKUP_SSH_CONFIG"], values["BACKUP_SSH_HOST"]
    )


def verify_source(folder):
    expected = {"database.dump", "media.tar", "erasure-reference.json"}
    checked = set()
    for line in (folder / "SHA256SUMS").read_text().splitlines():
        match = re.fullmatch(r"([a-f0-9]{64}) [ *]([a-zA-Z0-9_.-]+)", line)
        if not match or match[2] not in expected or match[2] in checked:
            raise ValueError("Invalid backup checksum manifest")
        path = folder / match[2]
        if path.is_symlink():
            raise ValueError("Backup material cannot be a symlink")
        with path.open("rb") as source:
            if hashlib.file_digest(source, "sha256").hexdigest() != match[1]:
                raise ValueError("Backup source integrity mismatch")
        checked.add(match[2])
    if checked != expected:
        raise ValueError("Incomplete backup checksum manifest")


def verify_encrypted(archive):
    manifest = archive.with_name(archive.name + ".sha256")
    if manifest.is_symlink():
        raise ValueError("Invalid encrypted checksum")
    with archive.open("rb") as source:
        if (
            hashlib.file_digest(source, "sha256").hexdigest()
            != manifest.read_text().strip()
        ):
            raise ValueError("Encrypted archive was damaged before retry")


def prune(root, days):
    root = root.resolve()
    assert root == (ROOT / "backups").resolve()
    cutoff = datetime.now(UTC).timestamp() - int(days) * 86400
    allowed = {
        "database.dump",
        "media.tar",
        "images.txt",
        "checkout.txt",
        "revision.txt",
        "SHA256SUMS",
        "COMPLETE",
        "SCHEDULED_COPY_VERIFIED",
        "erasure-reference.json",
    }
    for path in root.iterdir():
        if path.is_symlink() or path.stat().st_mtime >= cutoff:
            continue
        if path.is_file() and re.fullmatch(
            r"poidem-[0-9TZ]+-[a-f0-9]{32}\.tar\.age", path.name
        ):
            path.unlink()
            path.with_name(path.name + ".sha256").unlink(missing_ok=True)
        elif (
            path.is_dir()
            and re.fullmatch(r"[0-9]{8}T[0-9]{6}Z-[0-9]+", path.name)
            and (path / "COMPLETE").is_file()
        ):
            contents = list(path.iterdir())
            if all(
                item.is_file() and not item.is_symlink() and item.name in allowed
                for item in contents
            ):
                for item in contents:
                    item.unlink()
                path.rmdir()


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--env-file", type=Path)
    parser.add_argument("--retry-archive", type=Path)
    parser.add_argument("--measure", action="store_true")
    parser.add_argument("--trial", action="store_true")
    args = parser.parse_args()
    if args.env_file:
        from configure import read_env

        raw = read_env(args.env_file)
    else:
        raw = os.environ
    if raw.get("BACKUP_DESTINATION", "ssh") == "local":
        from local_backup import execute

        execute(raw, args)
        return
    if args.measure or args.trial:
        raise ValueError("Measurement/trial requires the explicit local destination")
    values = configuration(raw)
    if args.check:
        print("Backup configuration checked; no transfer or pruning performed")
        return
    if args.retry_archive:
        archive = args.retry_archive.resolve()
        if archive.parent != (ROOT / "backups").resolve():
            raise ValueError("Retry archive is outside the backup directory")
        verify_encrypted(archive)
        upload(archive, values)
        print("Existing encrypted archive verified off-host; no new backup or pruning")
        return
    if sys.platform != "linux":
        raise ValueError("Scheduled production backup is Ubuntu-only")
    folder = source_folder(
        run(
            [
                "bash",
                "deploy/production.sh",
                "scheduled-backup",
                "--confirm-local-bot-stopped",
            ]
        )
    )
    verify_source(folder)
    name = (
        "poidem-"
        + datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        + "-"
        + uuid.uuid4().hex
    )
    plain = ROOT / "backups" / (name + ".tar")
    encrypted = plain.with_suffix(".tar.age")
    try:
        with tarfile.open(plain, "x") as target:
            for source in folder.iterdir():
                if not source.is_file() or source.is_symlink():
                    raise ValueError("Unexpected backup material")
                if source.name not in {
                    "database.dump",
                    "media.tar",
                    "images.txt",
                    "checkout.txt",
                    "revision.txt",
                    "SHA256SUMS",
                    "COMPLETE",
                    "erasure-reference.json",
                }:
                    raise ValueError("Unexpected backup material")
                target.add(
                    source, arcname=folder.name + "/" + source.name, recursive=False
                )
        run(
            [
                "age",
                "-R",
                values["BACKUP_RECIPIENTS_FILE"],
                "-o",
                str(encrypted),
                str(plain),
            ]
        )
        with encrypted.open("rb") as source:
            digest = hashlib.file_digest(source, "sha256").hexdigest()
        encrypted.with_name(encrypted.name + ".sha256").write_text(digest + "\n")
        upload(encrypted, values)
        (folder / "SCHEDULED_COPY_VERIFIED").write_text(
            "Encrypted remote SHA256 verified\n"
        )
        prune(ROOT / "backups", values["BACKUP_LOCAL_RETENTION_DAYS"])
        print("Encrypted off-host backup verified; approved retention applied")
    finally:
        # Only this task's explicitly created regular tar, never an arbitrary path.
        if plain.is_file() and not plain.is_symlink():
            plain.unlink()


if __name__ == "__main__":
    try:
        main()
    except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as error:
        if sys.platform == "linux" and "--check" not in sys.argv:
            try:
                from backup_alert import record

                record(uuid.uuid4())
            except Exception:  # noqa: BLE001 -- do not replace original backup error with secret output
                print(
                    "Owner alert unavailable; independent monitoring must check this failure",
                    file=sys.stderr,
                )
        message = (
            str(error)
            if getattr(error, "safe_backup_error", False)
            else "Backup failed; no secrets are printed. Check service/closed archive status"
        )
        raise SystemExit(message) from None
