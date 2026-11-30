"""Container-only operations; stdout is reserved for the media archive."""

import argparse
import asyncio
import json
import os
import re
import sys
import tarfile
import uuid
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

from poidem.db.models import BotHeartbeat
from poidem.db.session import Database
from poidem.services.bot_health import status
from poidem.settings import load_settings
from sqlalchemy import create_engine, select, text, update


def bot_healthy(rows, at):
    healthy = {
        row["component"]
        for row in rows
        if status(SimpleNamespace(**row), at)["state"] == "ok"
    }
    return healthy == {"polling", "worker"}


def media_key(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-f0-9]{32}\.jpg", value):
        raise ValueError("Invalid media key")
    return value


def export_media(settings, allowed, output):
    root = settings.media_root.resolve()
    with tarfile.open(fileobj=output, mode="w|") as target:
        for key in sorted(allowed):
            source = root / media_key(key)
            if (
                source.is_symlink()
                or source.resolve().parent != root
                or not source.is_file()
            ):
                raise ValueError("Referenced photo missing; backup is incomplete")
            info = target.gettarinfo(str(source), arcname=key)
            if info.size > settings.photo_max_bytes:
                raise ValueError("Unexpected media size")
            info.uid = info.gid = 0
            info.uname = info.gname = ""
            info.mode = 0o600
            with source.open("rb") as stream:
                target.addfile(info, stream)


def ensure_empty_media(settings):
    root = settings.media_root.resolve()
    root.mkdir(parents=True, exist_ok=True)
    if any(root.iterdir()):
        raise ValueError("Restore requires an empty media directory")
    return root


def import_media(settings, allowed, source):
    root = ensure_empty_media(settings)
    expected = {media_key(key) for key in allowed}
    seen = set()
    os.umask(0o077)
    with tarfile.open(fileobj=source, mode="r|") as archive:
        for item in archive:
            key = media_key(item.name)
            if (
                not item.isfile()
                or item.issym()
                or item.islnk()
                or key not in expected
                or key in seen
            ):
                raise ValueError("Unexpected archive member")
            if not 0 < item.size <= settings.photo_max_bytes:
                raise ValueError("Unexpected archive size")
            payload = archive.extractfile(item)
            if payload is None:
                raise ValueError("Missing archive content")
            # No extractall, paths, links, metadata ownership or overwrite.
            with (root / key).open("xb") as target:
                content = payload.read(item.size + 1)
                if len(content) != item.size:
                    raise ValueError("Truncated media")
                target.write(content)
            seen.add(key)
    if seen != expected:
        raise ValueError("Archive is missing referenced photos")


async def finalize_restore(settings):
    from poidem.db.models import NotificationJob, PhotoVerification, SurveyRecipient
    from poidem.db.session import Database
    from poidem.services.photo_verification import clear_materials, expire

    database = Database(settings)
    try:
        async with database.sessions() as session:
            # Restored session cookies must not resurrect old access.
            await session.execute(
                text(
                    "UPDATE auth_sessions SET revoked_at=now() WHERE revoked_at IS NULL"
                )
            )
            # A restored outbox cannot know which messages were delivered after its snapshot.
            # Never replay pending/retry/leased jobs when the operator resumes polling.
            await session.execute(
                update(NotificationJob)
                .where(NotificationJob.state.in_(("pending", "retry", "leased")))
                .values(
                    state="suppressed",
                    safe_error_code="backup_restore",
                    lease_until=None,
                    lease_owner=None,
                )
            )
            # Old bot buttons must not authorize writes into a restored snapshot.
            await session.execute(
                update(SurveyRecipient).values(
                    callback_token_hash=None,
                    comment_prompt_message_id=None,
                )
            )
            for entry in await session.scalars(
                select(PhotoVerification).with_for_update()
            ):
                if entry.state == "pending":
                    entry.expires_at = datetime.now(UTC)
                    await expire(session, entry)
                    entry.reason_code = "backup_restore"
                await clear_materials(session, entry)
            from poidem.services.erasure_recovery import mark_restored

            await mark_restored(session)
            await session.commit()
    finally:
        await database.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "action",
        choices=[
            "backup",
            "restore",
            "finalize-restore",
            "bot-health",
            "schema-head",
            "check-empty-media",
            "init-erasure-journal",
            "erasure-reference",
            "reconcile-erasure",
            "verify-erasure",
            "repair-erasure-index",
            "backup-failure",
            "backup-size",
            "export-erasure-journal",
            "connect-b2-journal",
            "restore-b2-journal",
        ],
    )
    parser.add_argument("--reference", type=Path)
    parser.add_argument("--confirm-journal-current", action="store_true")
    parser.add_argument("--confirm-index-repair", action="store_true")
    parser.add_argument("--operation", type=uuid.UUID)
    parser.add_argument("--expected-journal-id", type=uuid.UUID)
    parser.add_argument("--confirm-writers-stopped", action="store_true")
    args = parser.parse_args()
    settings = load_settings()
    if args.action in ("connect-b2-journal", "restore-b2-journal"):
        if (
            settings.erasure_journal_backend != "b2_s3"
            or not args.confirm_writers_stopped
            or str(args.expected_journal_id) != settings.erasure_b2_journal_id
        ):
            raise ValueError(
                "Explicit stopped writers and original journal identity required"
            )
        from poidem.services.journal_remote import b2_operation

        print(
            json.dumps(
                b2_operation(
                    settings,
                    "bootstrap" if args.action == "connect-b2-journal" else "restore",
                )
            )
        )
    elif args.action == "export-erasure-journal":
        from poidem.services.journal_remote import export_current

        export_current(settings, sys.stdout.buffer)
    elif args.action == "backup-size":
        sys.path.insert(0, "/opt")
        from backup_local import backup_media_keys

        engine = create_engine(
            settings.database_url.get_secret_value(), hide_parameters=True
        )
        try:
            with engine.connect() as connection:
                database_bytes = connection.scalar(
                    text("SELECT pg_database_size(current_database())")
                )
        finally:
            engine.dispose()
        media_bytes = 0
        for key in backup_media_keys(settings):
            path = settings.media_root / media_key(key)
            if path.is_symlink() or not path.is_file():
                raise ValueError("Referenced photo missing")
            media_bytes += path.stat().st_size
        journal_root = settings.erasure_journal_root
        journal_bytes = (
            sum(p.stat().st_size for p in journal_root.glob("*") if p.is_file())
            if journal_root.exists()
            else 0
        )
        print(
            json.dumps(
                {
                    "database_bytes": database_bytes,
                    "media_bytes": media_bytes,
                    "journal_bytes": journal_bytes,
                }
            )
        )
    elif args.action == "init-erasure-journal":
        if settings.erasure_journal_backend == "b2_s3":
            raise ValueError(
                "Connect or restore the existing B2 journal; never reinitialize it"
            )
        from poidem.services.erasure_journal import (
            assert_bootstrap_database,
            initialize,
        )

        assert_bootstrap_database(settings)
        bootstrap = settings.model_copy(update={"app_env": "development"})
        initialize(bootstrap)
        from poidem.services.erasure_journal import read

        print(
            json.dumps(
                {"initialized": True, "journal_id": read(bootstrap)[0]["journal_id"]}
            )
        )
    elif args.action == "backup-failure":
        from poidem.services.moderation_notifications import backup_failure

        async def record_failure():
            database = Database(settings)
            try:
                async with database.sessions() as session:
                    await backup_failure(session, args.operation or uuid.uuid4())
            finally:
                await database.close()

        asyncio.run(record_failure())
        print("Owner alert queued; delivery requires available bot and binding")
    elif args.action == "repair-erasure-index":
        from poidem.services.erasure_journal import repair_index

        print(json.dumps(repair_index(settings, confirmed=args.confirm_index_repair)))
    elif args.action == "erasure-reference":
        from poidem.services.erasure_recovery import reference

        print(json.dumps(reference(settings)))
    elif args.action in ("reconcile-erasure", "verify-erasure"):
        from poidem.services import erasure_recovery

        async def operate():
            database = Database(settings)
            try:
                if args.action == "verify-erasure":
                    return await erasure_recovery.verify(
                        database, settings, force_remote=args.confirm_journal_current
                    )
                if not args.reference:
                    raise ValueError("Backup journal reference is required")
                return await erasure_recovery.reconcile(
                    database,
                    settings,
                    json.loads(args.reference.read_text()),
                    confirmed_current=args.confirm_journal_current,
                )
            finally:
                await database.close()

        print(json.dumps(asyncio.run(operate())))
    elif args.action == "check-empty-media":
        ensure_empty_media(settings)
    elif args.action == "schema-head":
        from poidem.api.routers.health import migration_heads

        print("\n".join(sorted(migration_heads())))
    elif args.action == "bot-health":
        engine = create_engine(
            settings.database_url.get_secret_value(),
            hide_parameters=True,
            connect_args={"connect_timeout": 5, "options": "-c statement_timeout=5000"},
        )
        try:
            with engine.connect() as connection:
                rows = (
                    connection.execute(select(BotHeartbeat.__table__)).mappings().all()
                )
            at = datetime.now(UTC)
            if not bot_healthy(rows, at):
                raise ValueError("Bot heartbeat is not fresh")
        finally:
            engine.dispose()
    elif args.action == "finalize-restore":
        asyncio.run(finalize_restore(settings))
    else:
        # Reuse the exact allowlist from the existing backup implementation.
        sys.path.insert(0, "/opt")
        from backup_local import backup_media_keys

        keys = backup_media_keys(settings)
        if args.action == "backup":
            export_media(settings, keys, sys.stdout.buffer)
        else:
            import_media(settings, keys, sys.stdin.buffer)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:  # noqa: BLE001 -- never print raw database/media failures
        from poidem.api.errors import AppError

        code = f" [{error.code}]" if isinstance(error, AppError) else ""
        raise SystemExit(
            f"Operation failed{code}; no sensitive details are logged"
        ) from None
