"""Synchronous off-host acknowledgement before personal erasure, never keys."""

import hashlib
import io
import json
import tarfile
import tempfile
from pathlib import Path

from poidem.api.errors import AppError
from poidem.services import erasure_journal as journal
from poidem.ssh_transport import upload


def export_current(settings, output):
    """Encrypted journal materials; production still requires a fresh remote ACK."""
    mirror(settings, force=True)
    root, cipher = journal.configured(settings)
    with journal.locked(root):
        anchor, _ = journal.load_locked(root, cipher)
        if settings.erasure_journal_backend == "b2_s3":
            # mirror above performed a fresh independent scan; local state must cover this index.
            saved = json.loads(cipher.decrypt((root / ".b2-state").read_bytes()))
            if (
                saved.get("entries_sha256")
                != hashlib.sha256(
                    json.dumps(anchor["entries"], sort_keys=True, separators=(",", ":")).encode()
                ).hexdigest()
            ):
                raise ValueError("Journal changed after independent confirmation; retry")
        elif settings.app_env == "production" or settings.erasure_journal_ssh_config:
            saved = json.loads(cipher.decrypt((root / ".mirror-ack").read_bytes()))
            if saved["journal_id"] != anchor["journal_id"] or saved["entries"] != anchor["entries"]:
                raise ValueError("Journal changed after independent confirmation; retry")
        with tarfile.open(fileobj=output, mode="w|") as target:
            for name in [".anchor", *(i + ".receipt" for i in sorted(anchor["entries"]))]:
                path = root / name
                info = target.gettarinfo(str(path), arcname=name)
                info.mode, info.uid, info.gid = 0o600, 0, 0
                info.uname = info.gname = ""
                with path.open("rb") as source:
                    target.addfile(info, source)


def mirror(settings, *, force=False):
    if settings.erasure_journal_backend == "b2_s3":
        return b2_operation(settings, "mirror")  # No cached B2 readiness or local ACK.
    if not settings.erasure_journal_ssh_config:
        if settings.app_env == "production":
            raise AppError(
                503, "ERASURE_REMOTE_UNAVAILABLE", "Внешний журнал удаления ещё не настроен"
            )
        return
    if not settings.erasure_journal_external_ready:
        raise AppError(
            503, "ERASURE_REMOTE_UNAVAILABLE", "Внешнее хранение журнала ещё не подтверждено"
        )
    root, cipher = journal.configured(settings)
    try:
        with journal.locked(root):
            anchor, _ = journal.load_locked(root, cipher)
            acknowledgement = root / ".mirror-ack"
            if not force and acknowledgement.exists():
                saved = json.loads(cipher.decrypt(acknowledgement.read_bytes()))
                if (
                    saved.get("journal_id") == anchor["journal_id"]
                    and saved.get("entries") == anchor["entries"]
                ):
                    return saved["receipt"]
            manifest = json.dumps(
                {"journal_id": anchor["journal_id"], "entries": anchor["entries"]}, sort_keys=True
            ).encode()
            content = {"manifest.json": manifest, ".anchor": (root / ".anchor").read_bytes()}
            for identity in sorted(anchor["entries"]):
                name = identity + ".receipt"
                content[name] = (root / name).read_bytes()
            if sum(map(len, content.values())) > 60 * 1024 * 1024:
                raise ValueError("Journal requires operator capacity review")
            payload = io.BytesIO()
            with tarfile.open(fileobj=payload, mode="w", format=tarfile.USTAR_FORMAT) as archive:
                for name, raw in content.items():
                    item = tarfile.TarInfo(name)
                    item.size = len(raw)
                    item.mode = 0o600
                    archive.addfile(item, io.BytesIO(raw))
            digest = hashlib.sha256(payload.getvalue()).hexdigest()
            with tempfile.TemporaryDirectory(prefix=".mirror-", dir=root) as folder:
                target = Path(folder) / f"journal-{anchor['journal_id']}-{digest}.tar"
                target.write_bytes(payload.getvalue())
                receipt = upload(
                    target,
                    settings.erasure_journal_ssh_config,
                    settings.erasure_journal_ssh_host,
                    timeout=60,
                )
                if not isinstance(receipt.get("sequence"), int) or receipt["sequence"] < 1:
                    raise ValueError("Storage did not confirm journal generation")
                journal.atomic(
                    acknowledgement,
                    cipher.encrypt(
                        json.dumps(
                            {
                                "journal_id": anchor["journal_id"],
                                "entries": anchor["entries"],
                                "receipt": receipt,
                            }
                        ).encode()
                    ),
                )
            return receipt
    except AppError:
        raise
    except Exception:
        raise AppError(
            503,
            "ERASURE_REMOTE_UNAVAILABLE",
            "Внешний журнал не подтвердил запись. Удаление не завершено",
        ) from None


def b2_operation(settings, operation):
    from poidem.services import b2_journal
    from poidem.services.b2_store import JournalError

    try:
        return getattr(b2_journal, operation)(settings)
    except JournalError as error:
        raise AppError(
            503,
            str(error),
            "B2 не подтвердил журнал удаления. Проверь подключение и целостность журнала",
        ) from None
    except Exception:
        raise AppError(
            503, "B2_UNAVAILABLE", "B2 недоступен или не подтвердил журнал. Удаление не завершено"
        ) from None
