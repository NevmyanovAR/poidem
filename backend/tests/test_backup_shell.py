"""Exercise the real Bash trap with synthetic commands, never a Docker daemon."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from test_production import config

pytestmark = pytest.mark.skipif(os.name != "posix", reason="Production Bash runs on Ubuntu")
ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def shell_app(tmp_path):
    app = tmp_path / "app"
    (app / "deploy/releases").mkdir(parents=True)
    tools = app / "bin"
    tools.mkdir()
    for name in ("production.sh", "configure.py"):
        shutil.copyfile(ROOT / "deploy" / name, app / "deploy" / name)
    values = config() | {"COMPOSE_PROJECT_NAME": "poidem-synthetic-shell"}
    envfile = app / "deploy/production.env"
    envfile.write_text("\n".join(k + "=" + json.dumps(v) for k, v in values.items()))
    envfile.chmod(0o600)
    git = tools / "git"
    git.write_text(
        '#!/bin/sh\nif [ "$1" = rev-parse ]; then '
        'printf "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\\n"; fi\n'
    )
    docker = tools / "docker"
    docker.write_text("""#!/bin/sh
case " $* " in
  *" config "*) exit 0;;
  *" ps "*) if [ -f running ]; then printf 'api\nbot\n'; fi; exit 0;;
  *" stop "*) rm -f running; exit 0;;
  *" up "*) touch running; exit 0;;
  *"pg_dump"*) exit 1;;
  *" erasure-reference "*) printf '{}\n'; exit 0;;
  *" verify-erasure "*) exit 0;;
  *" nginx "*) exit 0;;
esac
exit 1
""")
    for path in (git, docker):
        path.chmod(0o755)
    environment = {
        **os.environ,
        "PATH": str(tools) + os.pathsep + os.environ["PATH"],
        "POIDEM_PRODUCTION_ENV": str(envfile),
    }

    def run(*args):
        return subprocess.run(
            ["bash", "deploy/production.sh", *args], cwd=app, env=environment, capture_output=True
        )

    return app, run


def test_dump_failure_resumes_previous_application_and_reports_downtime(shell_app):
    app, run = shell_app
    (app / "running").touch()
    result = run("scheduled-backup", "--confirm-local-bot-stopped")
    assert result.returncode != 0
    assert (app / "running").exists()
    assert not (app / "deploy/releases/backup-resume-required").exists()
    assert b"Backup downtime seconds:" in result.stdout


def test_recovery_never_revives_an_intentionally_stopped_stack(shell_app):
    app, run = shell_app
    assert run("backup-recover").returncode == 0
    assert not (app / "running").exists()


def test_timeout_recovery_preserves_restore_gate(shell_app):
    app, run = shell_app
    marker = app / "deploy/releases/backup-resume-required"
    marker.touch()
    (app / "deploy/releases/restore-review-required").touch()
    assert run("backup-recover").returncode != 0
    assert marker.exists() and not (app / "running").exists()
