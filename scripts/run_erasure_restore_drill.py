"""Run a new standalone Docker project. No working DB, real accounts or ports."""

import argparse
import base64
import json
import secrets
import subprocess
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--confirm-synthetic-standalone-project", action="store_true", required=True
    )
    parser.add_argument("--b2-isolated", action="store_true")
    args = parser.parse_args()
    stamp = datetime.now(UTC).strftime("%Y%m%d%H%M%S") + secrets.token_hex(2)
    directory = ROOT / ".local/stage131" / ("drill-" + stamp)
    directory.mkdir(parents=True, exist_ok=False)
    proof = directory / "proof"
    proof.mkdir()
    fields = {
        "DRILL_ADMIN_PASSWORD": secrets.token_urlsafe(32),
        "DRILL_APP_PASSWORD": secrets.token_urlsafe(32),
        "DRILL_MIGRATION_PASSWORD": secrets.token_urlsafe(32),
        "DRILL_JOURNAL_KEY": base64.urlsafe_b64encode(secrets.token_bytes(32)).decode(),
        "DRILL_HOLD_KEY": base64.urlsafe_b64encode(secrets.token_bytes(32)).decode(),
        "DRILL_PROOF_DIRECTORY": proof.as_posix(),
        "DRILL_B2_ADAPTER": "1" if args.b2_isolated else "0",
    }
    envfile = directory / "drill.env"
    envfile.write_text(
        "\n".join(f"{key}={value}" for key, value in fields.items()) + "\n",
        encoding="utf-8",
    )
    prefix = [
        "docker",
        "compose",
        "--project-name",
        "poidem-stage131-drill-" + stamp,
        "--env-file",
        str(envfile),
        "-f",
        str(ROOT / "deploy/compose.restore-drill.yaml"),
    ]

    def command(args, *, source=None, target=None):
        result = subprocess.run(
            prefix + args,
            cwd=ROOT,
            stdin=source,
            stdout=target or subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )
        if result.returncode:
            # Only isolated diagnostics, never generated keys or raw API payloads.
            (directory / "failure.log").write_bytes(result.stderr[-12000:])
            raise RuntimeError("Isolated step failed: " + " ".join(args[:3]))
        print(json.dumps({"docker_step": args[0], "passed": True}), flush=True)
        return result.stdout

    def operation(service, script, action, *args):
        return command(
            ["run", "--rm", "--no-deps", "-T", service, "python", script, action, *args]
        )

    command(["up", "-d", "--wait", "db"])
    command(["build", "ops"])
    command(
        [
            "run",
            "--rm",
            "--no-deps",
            "-T",
            "ops",
            "python",
            "-m",
            "alembic",
            "-c",
            "/app/backend/alembic.ini",
            "upgrade",
            "head",
        ]
    )
    script = (
        "/opt/b2_erasure_drill.py"
        if args.b2_isolated
        else "/opt/erasure_restore_drill.py"
    )
    if args.b2_isolated:
        command(
            [
                "run",
                "--rm",
                "--no-deps",
                "--user",
                "0",
                "ops",
                "python",
                "-c",
                "import os;from pathlib import Path;p=Path('/test-b2-store');p.chmod(0o700);os.chown(p,10001,10001)",
            ]
        )
    operation("ops", script, "seed")
    command(
        [
            "exec",
            "-T",
            "db",
            "sh",
            "-c",
            'exec pg_dump -U "$POSTGRES_USER" -d poidem_source_test -Fc -f /tmp/erasure.dump',
        ]
    )
    command(["cp", "db:/tmp/erasure.dump", str(proof / "database.dump")])
    with (proof / "media.tar").open("xb") as target:
        command(
            [
                "run",
                "--rm",
                "--no-deps",
                "-T",
                "ops",
                "python",
                "/opt/ops/media.py",
                "backup",
            ],
            target=target,
        )
    operation("ops", script, "erase")
    command(
        [
            "exec",
            "-T",
            "db",
            "sh",
            "-c",
            'exec createdb -U "$POSTGRES_USER" -O poidem_migrator poidem_restored_test',
        ]
    )
    command(
        [
            "exec",
            "-T",
            "db",
            "sh",
            "-c",
            'exec pg_restore --exit-on-error --single-transaction -U "$POSTGRES_USER" -d poidem_restored_test /tmp/erasure.dump',
        ]
    )
    with (proof / "media.tar").open("rb") as source:
        command(
            [
                "run",
                "--rm",
                "--no-deps",
                "-T",
                "restored",
                "python",
                "/opt/ops/media.py",
                "restore",
            ],
            source=source,
        )
    operation("restored", "/opt/ops/media.py", "finalize-restore")
    operation("restored", script, "restored")
    operation("restored", script, "peer")
    report = {
        **json.loads((proof / "erasure-restored.json").read_text()),
        **json.loads((proof / "erasure-peer.json").read_text()),
        "proof_directory": str(proof),
    }
    if args.b2_isolated:
        report.update(json.loads((proof / "b2-drill.json").read_text()))
    (directory / "result.json").write_text(
        json.dumps(report, indent=2), encoding="utf-8"
    )
    command(["stop", "db"])
    print(json.dumps(report))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as error:
        raise SystemExit(str(error)) from None
