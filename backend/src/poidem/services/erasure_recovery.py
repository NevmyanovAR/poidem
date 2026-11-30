"""Повторное применение удалений перед запуском восстановленного снимка."""

import hashlib
import json
import uuid
from datetime import datetime

import anyio
from cryptography.fernet import Fernet
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError

from poidem.db.models import (
    AnalyticsEvent,
    AuthSession,
    BotBinding,
    ErasureRequest,
    Photo,
    Profile,
    User,
)
from poidem.services import erasure_journal as journal
from poidem.services import plans
from poidem.services.erasure_execution import preserve_quota, wipe
from poidem.services.media import drain_deletions, media_path, queue_deletions

RESTORE_KEY = "system:erasure-restore"


def reference(settings):
    from poidem.services.journal_remote import mirror

    anchor, receipts = journal.read(settings)
    journal.assert_known_sync(settings, receipts)
    mirror(settings)
    return {"journal_id": anchor["journal_id"], "entries": anchor["entries"]}


async def mark_restored(session):
    statement = insert(AnalyticsEvent).values(
        event_key=RESTORE_KEY,
        event_type="system_restore_gate",
        actor_id=None,
        allowed_dimensions={
            "state": "pending",
            "nonce": str(uuid.uuid4()),
            "restored_at": plans.now().isoformat(),
        },
    )
    await session.execute(
        statement.on_conflict_do_update(
            index_elements=[AnalyticsEvent.event_key],
            set_={"allowed_dimensions": statement.excluded.allowed_dimensions},
        )
    )


def proof_path(settings):
    root, _ = journal.configured(settings)
    address = make_url(settings.database_url.get_secret_value())
    fingerprint = hashlib.sha256(
        f"{address.host}:{address.port}/{address.database}".encode()
    ).hexdigest()
    return root / (".restore-proof-" + fingerprint)


async def verify_rows(database, settings, receipts):
    async with database.sessions() as session:
        await journal.assert_known(session, receipts)
        for receipt in receipts:
            if await anyio.to_thread.run_sync(
                lambda receipt=receipt: any(
                    media_path(settings, key).exists() for key in receipt.get("media_keys", [])
                )
            ):
                raise ValueError("Receipt personal media remains")
            identity = uuid.UUID(receipt["user_id"])
            target = await session.get(User, identity)
            if target is None:
                continue  # Копия могла предшествовать самой регистрации.
            if not target.erased_at or target.telegram_user_id or target.private_username:
                raise ValueError("Restored account still has an identity")
            for model, field in (
                (Profile, Profile.user_id),
                (Photo, Photo.owner_id),
                (AuthSession, AuthSession.user_id),
                (BotBinding, BotBinding.user_id),
            ):
                if await session.scalar(
                    select(field).select_from(model).where(field == identity).limit(1)
                ):
                    raise ValueError("Restored account still has private records")
            row = await session.get(ErasureRequest, uuid.UUID(receipt["request_id"]))
            if not row or row.state != "completed":
                raise ValueError("Restored erasure is not completed")
            if await anyio.to_thread.run_sync(
                lambda row=row: any(media_path(settings, key).exists() for key in row.cleanup_keys)
            ):
                raise ValueError("Restored personal media remains")


async def reconcile(database, settings, backup_reference, *, confirmed_current=False):
    if not confirmed_current:
        raise ValueError(
            "Confirm the independent journal was obtained from its current trusted source"
        )
    anchor, receipts = await anyio.to_thread.run_sync(lambda: journal.read(settings))
    if anchor["journal_id"] != backup_reference.get("journal_id") or any(
        anchor["entries"].get(key) != value for key, value in backup_reference["entries"].items()
    ):
        raise ValueError("Journal does not extend the backup reference")
    async with database.sessions() as session:
        gate = await session.scalar(
            select(AnalyticsEvent).where(AnalyticsEvent.event_key == RESTORE_KEY)
        )
        if not gate:
            raise ValueError("Finalize the isolated restored snapshot first")
        await journal.assert_known(session, receipts)
        nonce = gate.allowed_dimensions["nonce"]
        restored_at = gate.allowed_dimensions.get("restored_at", plans.now().isoformat())
    from poidem.services.journal_remote import mirror

    await anyio.to_thread.run_sync(lambda: mirror(settings, force=True))
    for receipt in sorted(receipts, key=lambda item: (item["deleted_at"], item["request_id"])):
        async with database.sessions() as session:
            await preserve_quota(session, receipt)
            await queue_deletions(session, receipt.get("media_keys", []))
            identity = uuid.UUID(receipt["user_id"])
            target = await session.scalar(
                select(User).where(User.id == identity).with_for_update(key_share=True)
            )
            if target is None:
                await session.commit()
                continue
            row = await session.get(ErasureRequest, uuid.UUID(receipt["request_id"]))
            if row is None:
                row = ErasureRequest(
                    id=uuid.UUID(receipt["request_id"]),
                    requester_id=identity,
                    state="processing",
                    created_at=datetime.fromisoformat(receipt["deleted_at"]),
                )
                session.add(row)
                await session.flush()
            if not target.erased_at:
                if (
                    journal.identity_hash(settings, target.telegram_user_id)
                    != receipt["identity_hash"]
                ):
                    raise ValueError("Restored user does not match the receipt")
                row.cleanup_keys = await wipe(session, target, receipt, identity, notify=False)
                row.state = "processing"
                row.hold_expires_at = datetime.fromisoformat(receipt["hold_expires_at"])
                # Старую анкету из backup не превращаем в новый 14-дневный снимок.
                row.hold_key = (
                    str(row.id)
                    if journal.hold_path(settings, str(row.id)).exists()
                    and row.hold_expires_at > plans.now()
                    else None
                )
            await session.commit()
    await drain_deletions(database, settings)
    from poidem.services.erasure_maintenance import cleanup

    await cleanup(database, settings)
    await verify_rows(database, settings, receipts)
    proof = {"nonce": nonce, "journal_id": anchor["journal_id"], "entries": anchor["entries"]}
    cipher = Fernet(settings.erasure_journal_key.get_secret_value())
    await anyio.to_thread.run_sync(
        lambda: journal.atomic(proof_path(settings), cipher.encrypt(json.dumps(proof).encode()))
    )
    async with database.sessions() as session:
        await session.execute(
            update(AnalyticsEvent)
            .where(AnalyticsEvent.event_key == RESTORE_KEY)
            .values(
                allowed_dimensions={"state": "complete", "nonce": nonce, "restored_at": restored_at}
            )
        )
        await session.commit()
    return {"checked_receipts": len(receipts), "reconciled": True, "api_or_bot_started": False}


async def verify(database, settings, *, force_remote=False):
    from poidem.services.journal_remote import mirror

    await anyio.to_thread.run_sync(lambda: mirror(settings, force=force_remote))
    anchor, receipts = await anyio.to_thread.run_sync(lambda: journal.read(settings))
    async with database.sessions() as session:
        gate = await session.scalar(
            select(AnalyticsEvent).where(AnalyticsEvent.event_key == RESTORE_KEY)
        )
        if gate:
            if gate.allowed_dimensions.get("state") != "complete":
                raise ValueError("Erasure reconciliation is pending")
            cipher = Fernet(settings.erasure_journal_key.get_secret_value())
            proof = json.loads(cipher.decrypt(proof_path(settings).read_bytes()))
            if (
                proof["nonce"] != gate.allowed_dimensions["nonce"]
                or proof["journal_id"] != anchor["journal_id"]
                or any(
                    anchor["entries"].get(key) != value for key, value in proof["entries"].items()
                )
            ):
                raise ValueError("Reconciliation proof does not match the current snapshot")
    await verify_rows(database, settings, receipts)
    return {"verified": True, "checked_receipts": len(receipts)}


async def runtime_guard(database, settings, *, bot=False):
    try:
        async with database.sessions() as session:
            gate = await session.scalar(
                select(AnalyticsEvent).where(AnalyticsEvent.event_key == RESTORE_KEY)
            )
            if gate and gate.allowed_dimensions.get("state") != "complete":
                raise RuntimeError("Restored data requires erasure reconciliation before startup")
    except SQLAlchemyError:
        if settings.app_env == "production":
            raise RuntimeError("Production storage is not ready") from None
        return  # Локальный /health/ready по-прежнему диагностирует недоступную БД.
    if not bot and (settings.app_env == "production" or gate is not None):
        await verify(database, settings)
