"""Однократные локальные ключи: только игнорируемый .env, без вывода значений."""

import argparse
import os
from pathlib import Path

from cryptography.fernet import Fernet

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--confirm-local", required=True, action="store_true")
    parser.parse_args()
    destination = ROOT / ".env"
    original = destination.read_text(encoding="utf-8-sig")
    values = dict(
        line.split("=", 1)
        for line in original.splitlines()
        if "=" in line and not line.startswith("#")
    )
    if values.get("APP_ENV", "development") != "development":
        raise ValueError("This helper is local development only")
    journal_root = Path(
        values.get("ERASURE_JOURNAL_ROOT") or ROOT / ".local/erasure-journal"
    )
    existing = (journal_root / ".anchor").exists() or any(
        journal_root.glob("*.receipt")
    )
    if existing and any(
        not values.get(key) for key in ("ERASURE_JOURNAL_KEY", "ERASURE_HOLD_KEY")
    ):
        raise ValueError(
            "Existing journal requires its original keys; refuse regeneration"
        )
    if not existing:
        from poidem.services.erasure_journal import assert_bootstrap_database
        from poidem.settings import Settings

        assert_bootstrap_database(Settings())
    additions = {}
    for name in ("ERASURE_JOURNAL_KEY", "ERASURE_HOLD_KEY"):
        if not values.get(name):
            additions[name] = Fernet.generate_key().decode()
    if not values.get("ERASURE_JOURNAL_ROOT"):
        additions["ERASURE_JOURNAL_ROOT"] = (ROOT / ".local/erasure-journal").as_posix()
    lines = [
        line for line in original.splitlines() if line.split("=", 1)[0] not in additions
    ]
    if additions:
        temporary = destination.with_name(".env.erasure-tmp")
        os.umask(0o077)
        with temporary.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(
                "\n".join(
                    lines + [key + "=" + value for key, value in additions.items()]
                )
                + "\n"
            )
        temporary.replace(destination)
    from poidem.services.erasure_journal import initialize, read
    from poidem.settings import Settings

    settings = Settings()
    root = settings.erasure_journal_root
    if root and not (root / ".anchor").exists():
        initialize(settings)
    read(settings)
    print("Local erasure configuration ready; secret values not printed")


if __name__ == "__main__":
    try:
        main()
    except Exception:  # noqa: BLE001 -- never expose environment/key failures
        raise SystemExit(
            "Erasure setup failed; existing secrets are not printed"
        ) from None
