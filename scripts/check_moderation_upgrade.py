"""Isolated acceptance drill: precreated EMPTY localhost *_test databases only.

Uses real Alembic, PostgreSQL dump/restore and the current backup allowlist.
Remote journal transport is synthetic here; this is never a production readiness ACK.
No databases, volumes or previous artifacts are deleted.
"""

import argparse
import hashlib
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import tarfile
import uuid
from argparse import Namespace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from alembic import command
from alembic.config import Config
from cryptography.fernet import Fernet
from poidem.services import erasure_journal, erasure_recovery
from poidem.settings import Settings
from pydantic import SecretStr
from sqlalchemy import MetaData, create_engine, inspect, select, text

ROOT = Path(__file__).resolve().parents[1]


def module(relative):
    spec = importlib.util.spec_from_file_location("acceptance_ops", ROOT / relative)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


def docker(*args, payload=None):
    result = subprocess.run(
        ["docker", "compose", "--profile", "test", "exec", "-T", "db-test", *args],
        cwd=ROOT,
        input=payload,
        capture_output=True,
        check=False,
    )
    if result.returncode:
        raise RuntimeError("Isolated PostgreSQL command failed; raw output withheld")
    return result.stdout


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", required=True)
    parser.add_argument("--restore-database", required=True)
    args = parser.parse_args()
    assert args.database != args.restore_database
    for name in (args.database, args.restore_database):
        if not re.fullmatch(r"poidem_acceptance_[a-z0-9_]+_test", name):
            parser.error(
                "Only separately precreated acceptance *_test databases are allowed"
            )
    initial = Settings()
    runtime, migrator = initial.test_urls()
    assert runtime.host in ("localhost", "127.0.0.1") and migrator.host == runtime.host
    engines = [
        create_engine(
            migrator.set(database=name),
            hide_parameters=True,
            connect_args={"connect_timeout": 5},
        )
        for name in (args.database, args.restore_database)
    ]
    for engine in engines:
        if inspect(engine).get_table_names():
            raise RuntimeError(
                "Drill refuses a nonempty database; provision a NEW test database"
            )
        # Same per-database runtime grants as docker/postgres-init.sh, only on the fresh test DB.
        with engine.begin() as connection:
            connection.execute(text("GRANT USAGE ON SCHEMA public TO poidem_app"))
            connection.execute(
                text(
                    "ALTER DEFAULT PRIVILEGES FOR ROLE poidem_migrator IN SCHEMA public "
                    "GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO poidem_app"
                )
            )
    os.environ["DATABASE_URL_TEST"] = runtime.set(
        database=args.database
    ).render_as_string(hide_password=False)
    os.environ["MIGRATION_DATABASE_URL_TEST"] = migrator.set(
        database=args.database
    ).render_as_string(hide_password=False)
    config = Config(
        str(ROOT / "backend/alembic.ini"), cmd_opts=Namespace(x=["target=test"])
    )
    config.attributes["configure_logging"] = False
    command.upgrade(config, "0020")
    engine, restored = engines
    old = MetaData()
    old.reflect(engine)
    at = datetime.now(UTC)
    owner, participant, photo, plan, case = [uuid.uuid4() for _ in range(5)]
    profile_key, selfie_key, comparison_key = [
        uuid.uuid4().hex + ".jpg" for _ in range(3)
    ]
    with engine.begin() as connection:

        def add(table, **values):
            if "id" in old.tables[table].c and "id" not in values:
                values["id"] = uuid.uuid4()
            connection.execute(old.tables[table].insert().values(**values))

        add("users", id=owner, telegram_user_id=800000000001, role_code="owner")
        add("users", id=participant, telegram_user_id=800000000002)
        add(
            "photos",
            id=photo,
            owner_id=participant,
            storage_key=profile_key,
            media_type="image/jpeg",
            bytes=16,
            width=80,
            height=80,
            processing_status="ready",
        )
        add(
            "profiles",
            user_id=participant,
            name="Synthetic upgrade",
            age=24,
            gender_code="woman",
            preference_code="any",
            bio="Synthetic acceptance only",
            photo_id=photo,
        )
        add(
            "plans",
            id=plan,
            author_id=participant,
            title="Synthetic plan",
            category_code="art",
            description="Synthetic description",
            starts_at=at + timedelta(days=2),
            time_zone="Europe/Moscow",
            place="Synthetic public place",
            publication_status="published",
        )
        add(
            "daily_plan_usage",
            user_id=participant,
            quota_day=at.date(),
            used=2,
            calendar_zone="Europe/Moscow",
            policy_version="synthetic-policy",
        )
        add(
            "moderation_cases",
            id=case,
            target_user_id=participant,
            object_version=1,
            workflow_version="synthetic-old-case",
            state="approved",
        )
        add(
            "moderation_decisions",
            case_id=case,
            actor_id=owner,
            step_key="manual_report",
            action="dismiss",
            reason="Synthetic previous decision",
            object_version=1,
        )
        add(
            "user_restrictions",
            user_id=participant,
            imposed_by=owner,
            kind="administrative",
            reason="Synthetic legacy restriction",
        )
        add(
            "photo_verifications",
            user_id=participant,
            photo_id=photo,
            photo_revision=1,
            photo_content_version=1,
            gesture_code="open_palm",
            consent_version="synthetic-old-v1",
            consent_text="Synthetic original consent",
            consented_at=at,
            expires_at=at + timedelta(days=1),
            submitted_at=at,
            primary_key=comparison_key,
            selfie_key=selfie_key,
            review_retention_hours=0,
        )
    folder = ROOT / ".local/acceptance-moderation" / ("upgrade-" + uuid.uuid4().hex)
    media = folder / "media"
    media.mkdir(parents=True)
    for key in (profile_key, selfie_key, comparison_key):
        (media / key).write_bytes(b"synthetic-image")
    settings = initial.model_copy(
        update={
            "app_env": "testing",
            "database_url": SecretStr(
                runtime.set(database=args.database).render_as_string(
                    hide_password=False
                )
            ),
            "media_root": media,
            "erasure_journal_root": folder / "synthetic-journal",
            "erasure_journal_key": SecretStr(Fernet.generate_key().decode()),
            "erasure_hold_key": SecretStr(Fernet.generate_key().decode()),
        }
    )
    # Production bootstrap and remote ACKs are NOT substituted or used by this drill.
    erasure_journal.initialize(settings)
    with patch("poidem.services.journal_remote.mirror", return_value=None):
        reference = erasure_recovery.reference(settings)
    assert not reference["entries"]
    backup = module("scripts/backup_local.py")
    ops = module("deploy/ops/media.py")
    keys = backup.backup_media_keys(settings)
    assert keys == {profile_key}, "Temporary verification images must not be backed up"
    archive = io.BytesIO()
    ops.export_media(settings, keys, archive)
    archive_bytes = archive.getvalue()
    (folder / "media.tar").write_bytes(archive_bytes)
    with tarfile.open(fileobj=io.BytesIO(archive_bytes)) as exported:
        assert exported.getnames() == [profile_key]

    def snapshot(connection):
        # Compare exactly the old columns of every application table after migration/restore.
        return {
            name: sorted(
                json.dumps(dict(row), default=str, sort_keys=True)
                for row in connection.execute(select(table)).mappings()
            )
            for name, table in old.tables.items()
            if name != "alembic_version"
        }

    with engine.connect() as connection:
        before = snapshot(connection)
    dump = docker("pg_dump", "-U", "poidem_admin", "-d", args.database, "-Fc")
    (folder / "database.dump").write_bytes(dump)
    docker("pg_restore", "--list", payload=dump)
    docker(
        "pg_restore",
        "-U",
        "poidem_admin",
        "-d",
        args.restore_database,
        "--exit-on-error",
        "--single-transaction",
        payload=dump,
    )
    with restored.connect() as connection:
        assert snapshot(connection) == before
        assert (
            connection.scalar(text("SELECT version_num FROM alembic_version")) == "0020"
        )
    restored_settings = settings.model_copy(
        update={"media_root": folder / "restored-media"}
    )
    ops.import_media(restored_settings, keys, io.BytesIO(archive_bytes))
    assert (
        restored_settings.media_root / profile_key
    ).read_bytes() == b"synthetic-image"
    command.upgrade(config, "head")
    command.check(config)
    with engine.connect() as connection:
        assert snapshot(connection) == before
        assert (
            connection.scalar(text("SELECT version_num FROM alembic_version")) == "0021"
        )
        assert (
            connection.scalar(
                text("SELECT source FROM moderation_cases WHERE id=:id"), {"id": case}
            )
            == "report"
        )
        assert (
            connection.scalar(text("SELECT version FROM user_restrictions LIMIT 1"))
            == 1
        )
    report = {
        "source": "synthetic localhost PostgreSQL only",
        "old_revision": "0020",
        "head": "0021",
        "table_count": len(before),
        "all_old_columns_preserved": True,
        "new_code_backup_of_0020": True,
        "real_pg_dump_restore": True,
        "media_restored": True,
        "temporary_selfies_excluded": True,
        "old_backup_requires_matching_0020_image": True,
        "remote_journal_transport": "synthetic; production B2 not contacted or acknowledged",
        "sha256": {
            "database.dump": hashlib.sha256(dump).hexdigest(),
            "media.tar": hashlib.sha256(archive_bytes).hexdigest(),
        },
    }
    (folder / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report))
    for item in engines:
        item.dispose()


if __name__ == "__main__":
    try:
        main()
    except Exception as error:  # noqa: BLE001 -- never expose settings or SQL details
        print(
            f"Isolated drill failed ({type(error).__name__}); details withheld",
            file=sys.stderr,
        )
        raise SystemExit(1) from None
