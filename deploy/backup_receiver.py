"""External SSH forced command. Upload keys cannot run a shell, overwrite or prune.

Install root-owned outside the receiver's writable directories. Never point this
at the application VPS. Retention is a separate storage-owner operation.
"""

import argparse
import hashlib
import json
import os
import re
import shlex
import sys
import tarfile
import uuid
from pathlib import Path

MAX_JOURNAL_BYTES = 64 * 1024 * 1024


def journal_manifest(path, journal_id):
    if path.stat().st_size > MAX_JOURNAL_BYTES:
        raise ValueError("Journal bundle is too large")
    with tarfile.open(path, "r:") as archive:
        members = archive.getmembers()
        names = [member.name for member in members]
        if len(names) != len(set(names)) or any(not m.isfile() for m in members):
            raise ValueError("Invalid journal bundle")
        manifest_member = archive.getmember("manifest.json")
        if manifest_member.size > 8 * 1024 * 1024:
            raise ValueError("Journal manifest is too large")
        with archive.extractfile(manifest_member) as source:
            manifest = json.load(source)
        if manifest.get("journal_id") != journal_id or not isinstance(
            manifest.get("entries"), dict
        ):
            raise ValueError("Journal identity mismatch")
        expected = {"manifest.json", ".anchor"}
        for identity, digest in manifest["entries"].items():
            if str(uuid.UUID(identity)) != identity or not re.fullmatch(
                r"[a-f0-9]{64}", digest
            ):
                raise ValueError("Invalid receipt identity")
            name = identity + ".receipt"
            expected.add(name)
            with archive.extractfile(name) as source:
                if hashlib.file_digest(source, "sha256").hexdigest() != digest:
                    raise ValueError("Receipt integrity mismatch")
        if set(names) != expected:
            raise ValueError("Unexpected journal material")
        return manifest


def atomic_json(path, value):
    temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    with temporary.open("x", encoding="utf-8") as output:
        json.dump(value, output, sort_keys=True)
        output.flush()
        os.fsync(output.fileno())
    os.replace(temporary, path)


def receive(root, kind, command, source, *, journal_id=None, maximum=8 * 1024**3):
    root = Path(root)
    if not root.is_absolute() or root.resolve() != root or not root.is_dir():
        raise ValueError("Invalid storage directory")
    # Runtime host is Ubuntu; tests also exercise all protocol branches on Windows.
    if os.name != "nt" and (
        root.stat().st_uid != os.geteuid() or root.stat().st_mode & 0o077
    ):
        raise ValueError("Storage directory must be private and owned by receiver")
    import contextlib

    with (root / ".receiver-lock").open("a+b") as lock:
        if os.name != "nt":
            import fcntl

            fcntl.flock(lock, fcntl.LOCK_EX)
        head_path = root / ".journal-head.json"
        head = (
            json.loads(head_path.read_text())
            if head_path.exists()
            else {"sequence": 0, "entries": {}}
        )
        tokens = shlex.split(command)
        if tokens == ["head"] and kind == "journal":
            return {
                key: head.get(key)
                for key in ("sequence", "name", "sha256", "journal_id")
            }
        if len(tokens) != 4 or tokens[0] != "put":
            raise ValueError("Only append-only put is allowed")
        _, name, size, digest = tokens
        pattern = (
            r"poidem-[0-9TZ]+-[a-f0-9]{32}\.tar\.age"
            if kind == "backup"
            else rf"journal-{re.escape(str(journal_id))}-[a-f0-9]{{64}}\.tar"
        )
        if (
            not re.fullmatch(pattern, name)
            or not re.fullmatch(r"[a-f0-9]{64}", digest)
            or not size.isdecimal()
            or not 0 < int(size) <= maximum
        ):
            raise ValueError("Invalid upload metadata")
        target = root / name
        temporary = root / (".upload-" + uuid.uuid4().hex)
        try:
            hasher = hashlib.sha256()
            remaining = int(size)
            with temporary.open("xb") as output:
                while remaining:
                    chunk = source.read(min(1024 * 1024, remaining))
                    if not chunk:
                        raise ValueError("Incomplete upload")
                    output.write(chunk)
                    hasher.update(chunk)
                    remaining -= len(chunk)
                if source.read(1):
                    raise ValueError("Unexpected trailing data")
                output.flush()
                os.fsync(output.fileno())
            if hasher.hexdigest() != digest:
                raise ValueError("Archive integrity mismatch")
            manifest = (
                journal_manifest(temporary, journal_id) if kind == "journal" else None
            )
            if manifest and any(
                manifest["entries"].get(key) != value
                for key, value in head["entries"].items()
            ):
                raise ValueError("Journal rollback refused")
            if target.exists():
                if target.is_symlink():
                    raise ValueError("Existing archive cannot be overwritten")
                with target.open("rb") as saved:
                    current_digest = hashlib.file_digest(saved, "sha256").hexdigest()
                if current_digest != digest:
                    raise ValueError("Existing archive cannot be overwritten")
            else:
                os.link(
                    temporary, target
                )  # Atomic no-overwrite, even after a failed acknowledgement.
            if os.name != "nt":
                target.chmod(0o400)
            if kind == "backup":
                receipt_path = root / (name + ".receipt.json")
                if not receipt_path.exists():
                    atomic_json(
                        receipt_path,
                        {"sha256": digest, "received_at": target.stat().st_mtime},
                    )
            if manifest and (head.get("sha256") != digest):
                head = {
                    **manifest,
                    "sequence": head["sequence"] + 1,
                    "name": name,
                    "sha256": digest,
                }
                atomic_json(head_path, head)
            # Directory fsync makes both the immutable archive and head durable.
            if os.name != "nt":
                descriptor = os.open(root, os.O_RDONLY)
                try:
                    os.fsync(descriptor)
                finally:
                    os.close(descriptor)
            return {"verified": True, "sha256": digest, "sequence": head["sequence"]}
        finally:
            with contextlib.suppress(FileNotFoundError):
                temporary.unlink()


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--kind", choices=("backup", "journal"), required=True)
    parser.add_argument("--journal-id")
    args = parser.parse_args()
    if args.kind == "journal" and str(uuid.UUID(args.journal_id)) != args.journal_id:
        raise ValueError("A fixed journal identity is required")
    print(
        json.dumps(
            receive(
                args.root,
                args.kind,
                os.environ.get("SSH_ORIGINAL_COMMAND", ""),
                sys.stdin.buffer,
                journal_id=args.journal_id,
            )
        )
    )


if __name__ == "__main__":
    try:
        main()
    except Exception:  # noqa: BLE001 -- CLI must not expose payload or SSH context
        raise SystemExit("Storage operation refused; details are not logged") from None
