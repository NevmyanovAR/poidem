"""Finish the already seeded standalone Docker drill; never restore a working DB.

Run after compose restore-drill build/migrate/seed. Uses binary Python streams,
not PowerShell redirection. Refuses to overwrite an existing target database.
"""

import argparse
import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROOF = ROOT / ".local/stage13/restore"
COMPOSE = [
    "docker",
    "compose",
    "--project-name",
    "poidem-stage13-drill",
    "--env-file",
    str(ROOT / ".local/stage13/drill.env"),
    "-f",
    str(ROOT / "deploy/compose.restore-drill.yaml"),
]


def command(args, *, output=None):
    result = subprocess.run(
        COMPOSE + args,
        cwd=ROOT,
        stdout=output or subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if result.returncode:
        raise RuntimeError(
            "Isolated restore step failed; working databases were not addressed"
        )
    return result.stdout


def main():
    global PROOF, COMPOSE
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--confirm-synthetic-standalone-project", action="store_true", required=True
    )
    parser.add_argument("--project", default="poidem-stage13-drill")
    parser.add_argument("--run-directory", type=Path, default=ROOT / ".local/stage13")
    args = parser.parse_args()
    directory = args.run_directory.resolve()
    if not directory.is_relative_to(ROOT / ".local/stage13") or not re.fullmatch(
        r"poidem-stage13-drill(?:-[a-z0-9]+)?", args.project
    ):
        raise ValueError("Only explicitly named isolated drill projects are accepted")
    PROOF = directory / "restore"
    COMPOSE = [
        "docker",
        "compose",
        "--project-name",
        args.project,
        "--env-file",
        str(directory / "drill.env"),
        "-f",
        str(ROOT / "deploy/compose.restore-drill.yaml"),
    ]
    if (
        not (PROOF / "baseline.json").is_file()
        or not (PROOF / "performance.json").is_file()
    ):
        raise ValueError("Seed and benchmark the isolated source first")
    command(["stop", "-t", "15", "api"])
    command(
        [
            "exec",
            "-T",
            "db",
            "sh",
            "-c",
            'exec pg_dump -U "$POSTGRES_USER" -d poidem_source_test -Fc -f /tmp/stage13.dump',
        ]
    )
    command(["cp", "db:/tmp/stage13.dump", str(PROOF / "database.dump")])
    with (PROOF / "media.tar").open("xb") as output:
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
            output=output,
        )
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
            "run",
            "--rm",
            "--no-deps",
            "-T",
            "restored",
            "python",
            "/opt/ops/media.py",
            "check-empty-media",
        ]
    )
    command(
        [
            "exec",
            "-T",
            "db",
            "sh",
            "-c",
            (
                'exec pg_restore --exit-on-error --single-transaction -U "$POSTGRES_USER" '
                '-d poidem_restored_test /tmp/stage13.dump'
            ),
        ]
    )
    with (PROOF / "media.tar").open("rb") as source:
        result = subprocess.run(
            COMPOSE
            + [
                "run",
                "--rm",
                "--no-deps",
                "-T",
                "restored",
                "python",
                "/opt/ops/media.py",
                "restore",
            ],
            cwd=ROOT,
            stdin=source,
            capture_output=True,
            check=False,
        )
        if result.returncode:
            raise RuntimeError("Isolated media import failed")
    command(
        [
            "run",
            "--rm",
            "--no-deps",
            "-T",
            "restored",
            "python",
            "/opt/ops/media.py",
            "finalize-restore",
        ]
    )
    command(["run", "--rm", "--no-deps", "-T", "restored"])
    report = json.loads((PROOF / "restore-result.json").read_text())
    assert report["core_data_and_media_hashes_match"]
    print(json.dumps(report))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, RuntimeError, OSError, subprocess.SubprocessError):
        raise SystemExit(
            "Restore drill failed; inspect its isolated project only. No secrets printed"
        ) from None
