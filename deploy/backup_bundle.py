"""Existing snapshot packaged directly into age; never a plaintext outer tar."""

import hashlib
import io
import json
import os
import re
import subprocess
import tarfile
from contextlib import suppress
from pathlib import Path

CORE = {
    "database.dump",
    "media.tar",
    "erasure-reference.json",
    "SHA256SUMS",
    "revision.txt",
    "checkout.txt",
    "images.txt",
    "COMPLETE",
}
RECOVERY = {
    "recovery/journal.tar",
    "recovery/production.env",
    "recovery/compose.production.yaml",
    "recovery/backup.env",
    "recovery/nginx/app.conf.template",
}
ARCHIVE_NAME = r"poidem-[0-9]{8}T[0-9]{6}Z-[a-f0-9]{32}\.tar\.age"


def sha(path):
    with Path(path).open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def sources(root, folder, envfile, backup_env):
    result = {}
    for path in folder.iterdir():
        if (
            path.name not in CORE | {"journal.tar"}
            or path.is_symlink()
            or not path.is_file()
        ):
            raise ValueError("Unexpected snapshot material")
        if path.name != "journal.tar":
            result[f"{folder.name}/{path.name}"] = path
    required = CORE - {"images.txt"}
    if not all((folder / name).is_file() for name in required):
        raise ValueError("Incomplete snapshot")
    for name, path in {
        "recovery/journal.tar": folder / "journal.tar",
        "recovery/production.env": envfile,
        "recovery/compose.production.yaml": root / "compose.production.yaml",
        "recovery/backup.env": backup_env,
        "recovery/nginx/app.conf.template": root / "deploy/nginx/app.conf.template",
    }.items():
        if path.is_symlink() or not path.is_file():
            raise ValueError("Required recovery configuration unavailable")
        result[name] = path
    # The age decryption identity must never be bundled from a misplaced env.
    if (
        b"AGE-SECRET-KEY-" in envfile.read_bytes()
        or b"PRIVATE KEY-----" in envfile.read_bytes()
    ):
        raise ValueError("Offline private identity must not be on the VPS")
    return result


def encrypt(folder, root, envfile, backup_env, recipients, target, *, max_bytes):
    inputs = sources(root, folder, envfile, backup_env)
    manifest = {
        "format": "poidem-full-v1",
        "snapshot": folder.name,
        "files": {
            name: {"size": p.stat().st_size, "sha256": sha(p)}
            for name, p in inputs.items()
        },
    }
    temporary = target.with_name(target.name + ".partial")
    if temporary.exists() or target.exists():
        raise ValueError("Backup destination already exists")

    def limit():
        import resource

        resource.setrlimit(resource.RLIMIT_FSIZE, (max_bytes, max_bytes))

    process = subprocess.Popen(
        ["age", "-R", str(recipients), "-o", str(temporary)],
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        preexec_fn=limit if os.name == "posix" else None,  # noqa: PLW1509 -- standalone single-thread backup CLI
    )
    try:
        with tarfile.open(fileobj=process.stdin, mode="w|") as archive:
            for name, path in inputs.items():
                info = archive.gettarinfo(str(path), arcname=name)
                info.mode, info.uid, info.gid = 0o600, 0, 0
                info.uname = info.gname = ""
                with path.open("rb") as stream:
                    archive.addfile(info, stream)
            raw = json.dumps(manifest, sort_keys=True).encode()
            info = tarfile.TarInfo("bundle-manifest.json")
            info.size, info.mode = len(raw), 0o600
            archive.addfile(info, io.BytesIO(raw))
        with suppress(BrokenPipeError):
            process.stdin.close()
        if process.wait(timeout=1800) or temporary.stat().st_size > max_bytes:
            raise RuntimeError("Encryption failed or backup exceeded disk budget")
        with temporary.open("rb") as source:
            os.fsync(source.fileno())
        # Publish only after age exits successfully; no overwrite.
        os.link(temporary, target)
        return {"sha256": sha(target), "size": target.stat().st_size}
    finally:
        if not process.stdin.closed:
            with suppress(OSError):
                process.stdin.close()
        if process.poll() is None:
            process.kill()
            process.wait()
        temporary.unlink(missing_ok=True)


def unpack(archive, destination):
    """Validate all bytes and members before creating a new private destination."""
    destination = Path(destination)
    if destination.exists() or destination.is_symlink():
        raise ValueError("Recovery destination must not exist")
    with tarfile.open(archive, "r:") as source:
        members = source.getmembers()
        names = [m.name for m in members]
        if (
            len(names) > 30
            or len(set(names)) != len(names)
            or any(not m.isfile() for m in members)
        ):
            raise ValueError("Invalid recovery archive members")
        entry = source.getmember("bundle-manifest.json")
        if entry.size > 65536:
            raise ValueError("Invalid recovery manifest")
        with source.extractfile(entry) as payload:
            manifest = json.load(payload)
        snapshot = manifest.get("snapshot", "")
        if manifest.get("format") != "poidem-full-v1" or not re.fullmatch(
            r"[0-9]{8}T[0-9]{6}Z-[0-9]+", snapshot
        ):
            raise ValueError("Unsupported recovery archive")
        expected = manifest["files"]
        allowed = {f"{snapshot}/{n}" for n in CORE} | RECOVERY
        if (
            set(names) != set(expected) | {"bundle-manifest.json"}
            or not set(expected) <= allowed
        ):
            raise ValueError("Unexpected recovery path")
        if not RECOVERY <= set(expected) or not {
            f"{snapshot}/{n}" for n in CORE - {"images.txt"}
        } <= set(expected):
            raise ValueError("Incomplete recovery bundle")
        for name, row in expected.items():
            item = source.getmember(name)
            with source.extractfile(item) as content:
                digest = hashlib.file_digest(content, "sha256").hexdigest()
            if item.size != row["size"] or digest != row["sha256"]:
                raise ValueError("Recovery checksum mismatch")
        destination.mkdir(mode=0o700)
        for name in names:
            target = destination / name
            target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with source.extractfile(name) as content, target.open("xb") as output:
                os.chmod(target, 0o600)
                while chunk := content.read(1024 * 1024):
                    output.write(chunk)
        return destination / snapshot
