"""Срок закрытой карточки и завершение контролируемой файловой очистки."""

import anyio
from cryptography.fernet import InvalidToken
from sqlalchemy import delete, select

from poidem.db.models import ErasureQuota, ErasureRequest, User
from poidem.services import erasure_journal, plans
from poidem.services.erasure_execution import finish


async def cleanup(database, settings):
    async with database.sessions() as session:
        rows = list(
            (
                await session.scalars(
                    select(ErasureRequest)
                    .where(
                        ErasureRequest.hold_key.is_not(None),
                        ErasureRequest.hold_expires_at <= plans.now(),
                    )
                    .with_for_update(skip_locked=True)
                    .limit(50)
                )
            ).all()
        )
        for row in rows:
            path = erasure_journal.hold_path(settings, row.hold_key)
            await anyio.to_thread.run_sync(lambda path=path: path.unlink(missing_ok=True))
            row.hold_key = None
        day, _ = plans.quota_calendar(plans.now())
        await session.execute(delete(ErasureQuota).where(ErasureQuota.quota_day < day))
        await session.commit()
    async with database.sessions() as session:
        rows = list(
            (
                await session.scalars(
                    select(ErasureRequest)
                    .join(User, User.id == ErasureRequest.requester_id)
                    .where(ErasureRequest.state == "processing", User.erased_at.is_not(None))
                    .order_by(ErasureRequest.created_at)
                    .limit(50)
                )
            ).all()
        )
        for row in rows:
            await finish(session, settings, row)
    # Незавершённая транзакция могла оставить только зашифрованный временный файл.
    root = settings.media_root / ".erasure-holds"
    if not root.is_dir() or root.is_symlink():
        return
    async with database.sessions() as session:
        known = set(
            (
                await session.scalars(
                    select(ErasureRequest.hold_key).where(ErasureRequest.hold_key.is_not(None))
                )
            ).all()
        )

    def collect():
        for path in root.glob("*.bin"):
            if path.is_symlink() or path.stem in known:
                continue
            # Оставляем запас для активной записи и ретрая исполнения.
            try:
                from datetime import datetime

                data = erasure_journal.read_hold(settings, path.stem)
                expired = datetime.fromisoformat(data["expires_at"]) <= plans.now()
            except (ValueError, OSError, InvalidToken):
                expired = path.stat().st_mtime < plans.now().timestamp() - 14 * 86400
            if expired:
                path.unlink(missing_ok=True)

    await anyio.to_thread.run_sync(collect)
