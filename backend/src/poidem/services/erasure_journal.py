"""Независимые от PostgreSQL шифрованные квитанции. Потеря/повреждение — отказ."""

import base64
import hashlib
import hmac
import json
import os
import time
import uuid
from contextlib import contextmanager

from cryptography.fernet import Fernet
from sqlalchemy import create_engine, text

from poidem.api.errors import AppError


def configured(settings):
    if not (
        settings
        and settings.erasure_journal_root
        and settings.erasure_journal_key
        and settings.erasure_hold_key
    ):
        raise AppError(
            503,
            "ERASURE_STORAGE_UNAVAILABLE",
            "Защищённое хранилище удаления ещё не настроено. Передай заявку администратору",
        )
    if (
        settings.app_env == "production"
        and settings.erasure_journal_backend == "ssh"
        and not settings.erasure_journal_external_ready
    ):
        raise AppError(
            503,
            "ERASURE_STORAGE_UNAVAILABLE",
            "Независимое внешнее хранение журнала ещё не проверено администратором",
        )
    root = settings.erasure_journal_root
    if not root.is_absolute() or root.is_symlink():
        raise ValueError("Invalid erasure journal directory")
    root = root.resolve()
    if root.is_relative_to(settings.media_root.resolve()):
        raise ValueError("Journal must be separate from media")
    from poidem.settings import REPOSITORY_ROOT

    if root.is_relative_to(REPOSITORY_ROOT) and not root.is_relative_to(REPOSITORY_ROOT / ".local"):
        raise ValueError("Journal inside the checkout must stay in ignored .local")
    if (
        settings.erasure_journal_key.get_secret_value()
        == settings.erasure_hold_key.get_secret_value()
    ):
        raise ValueError("Journal and retained profile require different keys")
    return root, Fernet(settings.erasure_journal_key.get_secret_value())


def identity_hash(settings, telegram_id):
    # Другой purpose отделяет защиту дневной квоты от шифрования квитанций.
    key = base64.urlsafe_b64decode(settings.erasure_journal_key.get_secret_value())
    return hmac.new(key, f"daily-quota:{telegram_id}".encode(), "sha256").hexdigest()


def assert_bootstrap_database(settings):
    """Новый журнал допустим только до первого исполнения, не вместо утраченного."""
    engine = create_engine(
        settings.database_url.get_secret_value(),
        hide_parameters=True,
        connect_args={"connect_timeout": settings.db_connect_timeout_seconds},
    )
    try:
        with engine.connect() as connection:
            exists = connection.scalar(text("SELECT to_regclass('public.erasure_requests')"))
            if exists and connection.scalar(
                text(
                    "SELECT EXISTS(SELECT 1 FROM public.erasure_requests "
                    "WHERE state IN ('processing','completed')) "
                    "OR EXISTS(SELECT 1 FROM public.users WHERE erased_at IS NOT NULL)"
                )
            ):
                raise ValueError("Restore the original independent journal; initialization refused")
    finally:
        engine.dispose()


KNOWN_ERASURES = text(
    "SELECT r.id, u.id FROM public.users u LEFT JOIN public.erasure_requests r "
    "ON r.requester_id=u.id AND r.state IN ('processing','completed') "
    "WHERE u.erased_at IS NOT NULL"
)


def validate_known(rows, receipts):
    indexed = {r["request_id"]: r["user_id"] for r in receipts}
    for request_id, user_id in rows:
        if indexed.get(str(request_id)) != str(user_id):
            raise ValueError("Independent journal does not cover known completed erasures")


async def assert_known(session, receipts):
    if await session.scalar(text("SELECT to_regclass('public.erasure_requests')")):
        validate_known(await session.execute(KNOWN_ERASURES), receipts)


def assert_known_sync(settings, receipts):
    engine = create_engine(
        settings.database_url.get_secret_value(),
        hide_parameters=True,
        connect_args={"connect_timeout": settings.db_connect_timeout_seconds},
    )
    try:
        with engine.connect() as connection:
            if connection.scalar(text("SELECT to_regclass('public.erasure_requests')")):
                validate_known(connection.execute(KNOWN_ERASURES), receipts)
    finally:
        engine.dispose()


@contextmanager
def locked(root):
    if os.name != "nt" and (root.stat().st_uid != os.geteuid() or root.stat().st_mode & 0o077):
        raise ValueError("Journal directory must be private and owned by the service")
    descriptor = os.open(root / ".lock", os.O_CREAT | os.O_RDWR, 0o600)
    with os.fdopen(descriptor, "r+b") as file:
        if file.seek(0, os.SEEK_END) == 0:
            file.write(b"0")
            file.flush()
        deadline = time.monotonic() + 5
        while True:
            try:
                file.seek(0)
                if os.name == "nt":
                    import msvcrt

                    msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise RuntimeError("Erasure journal is busy") from None
                time.sleep(0.05)
        try:
            yield
        finally:
            file.seek(0)
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(file.fileno(), fcntl.LOCK_UN)


def atomic(path, content):
    temporary = path.with_name(uuid.uuid4().hex + ".tmp")
    try:
        descriptor = os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        if os.name != "nt":
            directory = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
    finally:
        temporary.unlink(missing_ok=True)


def initialize(settings):
    root, cipher = configured(settings)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    root.chmod(0o700)
    with locked(root):
        if (root / ".anchor").exists() or list(root.glob("*.receipt")):
            raise ValueError("Journal already exists; never reinitialize a lost index")
        atomic(
            root / ".anchor",
            cipher.encrypt(
                json.dumps(
                    {
                        "journal_id": str(uuid.uuid4()),
                        "entries": {},
                        "policy": "D73-v1",
                    }
                ).encode()
            ),
        )


def load_locked(root, cipher):
    anchor = json.loads(cipher.decrypt((root / ".anchor").read_bytes()))
    expected = anchor["entries"]
    files = {p.stem: p for p in root.glob("*.receipt")}
    if set(files) != set(expected):
        raise ValueError("Incomplete journal index; restore remains blocked")
    receipts = []
    for identity, file in files.items():
        raw = file.read_bytes()
        if file.is_symlink() or not hmac.compare_digest(
            hashlib.sha256(raw).hexdigest(), expected[identity]
        ):
            raise ValueError("Erasure receipt changed")
        row = json.loads(cipher.decrypt(raw))
        if row["request_id"] != identity or row["policy"] != "D73-v1":
            raise ValueError("Unexpected erasure receipt")
        uuid.UUID(row["user_id"])
        receipts.append(row)
    return anchor, receipts


def read(settings):
    root, cipher = configured(settings)
    if not (root / ".anchor").is_file():
        raise ValueError("Independent erasure journal is missing")
    with locked(root):
        anchor, receipts = load_locked(root, cipher)
        return anchor, receipts


def repair_index(settings, *, confirmed=False):
    if not confirmed:
        raise ValueError("Explicit index repair confirmation is required")
    root, cipher = configured(settings)
    with locked(root):
        anchor = json.loads(cipher.decrypt((root / ".anchor").read_bytes()))
        entries = dict(anchor["entries"])
        for identity, expected in entries.items():
            file = root / (str(uuid.UUID(identity)) + ".receipt")
            if file.is_symlink() or hashlib.sha256(file.read_bytes()).hexdigest() != expected:
                raise ValueError("Referenced receipt is missing or changed; cannot repair")
        for file in root.glob("*.receipt"):
            raw = file.read_bytes()
            row = json.loads(cipher.decrypt(raw))
            if file.is_symlink() or row["request_id"] != file.stem or row["policy"] != "D73-v1":
                raise ValueError("Unrecognized journal material")
            uuid.UUID(row["user_id"])
            entries[file.stem] = hashlib.sha256(raw).hexdigest()
        anchor["entries"] = entries
        atomic(root / ".anchor", cipher.encrypt(json.dumps(anchor, sort_keys=True).encode()))
        return {"indexed_receipts": len(entries), "journal_identity_preserved": True}


def append(settings, receipt):
    root, cipher = configured(settings)
    with locked(root):
        anchor, receipts = load_locked(root, cipher)
        for row in receipts:
            if row["request_id"] == receipt["request_id"]:
                if row["user_id"] != receipt["user_id"]:
                    raise ValueError("Receipt belongs to another account")
                return row
        name = str(uuid.UUID(receipt["request_id"]))
        raw = cipher.encrypt(json.dumps(receipt, sort_keys=True).encode())
        atomic(root / (name + ".receipt"), raw)
        anchor["entries"][name] = hashlib.sha256(raw).hexdigest()
        atomic(root / ".anchor", cipher.encrypt(json.dumps(anchor, sort_keys=True).encode()))
        return receipt


def hold_path(settings, key):
    if key != str(uuid.UUID(key)):
        raise ValueError("Invalid private hold reference")
    root = settings.media_root / ".erasure-holds"
    if root.is_symlink():
        raise ValueError("Invalid private hold directory")
    return root / (key + ".bin")


def save_hold(settings, key, payload):
    destination = hold_path(settings, key)
    destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not destination.exists():
        cipher = Fernet(settings.erasure_hold_key.get_secret_value())
        atomic(destination, cipher.encrypt(json.dumps(payload, ensure_ascii=True).encode()))


def read_hold(settings, key):
    cipher = Fernet(settings.erasure_hold_key.get_secret_value())
    return json.loads(cipher.decrypt(hold_path(settings, key).read_bytes()))
