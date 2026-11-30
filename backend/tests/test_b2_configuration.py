"""Secret handling and immutable production identity, using synthetic env only."""

import json
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from cryptography.fernet import Fernet
from test_production import config, load


def test_hidden_configuration_preserves_existing_keys_and_pins(tmp_path, monkeypatch, capsys):
    tool = load("deploy/configure.py")
    env = tmp_path / "production.env"
    original = config() | {
        "ERASURE_JOURNAL_KEY": Fernet.generate_key().decode(),
        "ERASURE_HOLD_KEY": Fernet.generate_key().decode(),
    }
    env.write_text("\n".join(k + "=" + json.dumps(v) for k, v in original.items()))
    env.chmod(0o600)
    monkeypatch.setattr(tool, "ENV", env)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    answers = iter(["synthetic-private-key-id", "synthetic-private-application-key"])
    monkeypatch.setattr(tool.getpass, "getpass", lambda prompt: next(answers))
    identity = str(uuid.uuid4())
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "configure.py",
            "set-b2",
            "--region",
            "eu-central-003",
            "--bucket",
            "synthetic-private",
            "--journal-id",
            identity,
            "--confirm-compliance-365",
        ],
    )
    tool.main()
    values = tool.read_env(env)
    assert values["ERASURE_JOURNAL_KEY"] == original["ERASURE_JOURNAL_KEY"]
    assert values["ERASURE_HOLD_KEY"] == original["ERASURE_HOLD_KEY"]
    assert values["ERASURE_JOURNAL_EXTERNAL_READY"] == "false"
    monkeypatch.setattr(sys, "argv", ["configure.py", "set-b2-pin", "a" * 64])
    tool.main()
    assert tool.read_env(env)["ERASURE_B2_GENESIS_SHA256"] == "a" * 64
    monkeypatch.setattr(sys, "argv", ["configure.py", "set-b2-pin", "b" * 64])
    with pytest.raises(ValueError):
        tool.main()
    output = capsys.readouterr().out
    assert (
        "synthetic-private-application-key" not in output
        and original["ERASURE_JOURNAL_KEY"] not in output
    )


def test_separate_recovery_envelope_includes_public_pin_not_cloud_keys(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).parents[2] / "deploy"))
    tool = load("deploy/seal_recovery_keys.py")
    identity = str(uuid.uuid4())
    values = {
        "ERASURE_JOURNAL_KEY": Fernet.generate_key().decode(),
        "ERASURE_HOLD_KEY": Fernet.generate_key().decode(),
        "ERASURE_JOURNAL_BACKEND": "b2_s3",
        "ERASURE_B2_JOURNAL_ID": identity,
        "ERASURE_B2_GENESIS_SHA256": "a" * 64,
        "ERASURE_B2_BUCKET": "synthetic",
        "ERASURE_B2_REGION": "eu-central-003",
        "ERASURE_B2_ENDPOINT": "https://s3.eu-central-003.backblazeb2.com",
        "ERASURE_B2_APPLICATION_KEY": "must-not-be-in-recovery-envelope",
    }
    env = tmp_path / "production.env"
    env.write_text("\n".join(k + "=" + v for k, v in values.items()))
    captured = []

    def run(*args, **kwargs):
        captured.append(json.loads(kwargs["input"]))
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(tool.subprocess, "run", run)
    tool.seal(env, tmp_path / "recipients", tmp_path / "new.age", identity)
    assert captured[0]["ERASURE_B2_GENESIS_SHA256"] == "a" * 64
    assert "ERASURE_B2_APPLICATION_KEY" not in captured[0]
