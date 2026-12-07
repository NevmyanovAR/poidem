"""Synthetic files only; never use the repository or VPS production.env."""

import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("photo_policy_ops", ROOT / "deploy/photo_policy.py")
ops = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ops)


def policy(**changes):
    return {
        "approved": True,
        "support_contact": "test.invalid/contact",
        "consent_version": "synthetic-production-v1",
        "consent_text": "test.invalid/contact; Synthetic isolated host. "
        + "Synthetic policy. " * 20,
        "pending_hours": 72,
        "reviewed_retention_hours": 0,
        **changes,
    }


def test_apply_preserves_all_other_lines_and_safe_quoted_text(tmp_path):
    path = tmp_path / "existing.env"
    preserved = (
        b'# unchanged\r\nUNRELATED="not-a-real-secret"\r\nPHOTO_VERIFICATION_ATTEMPTS_PER_DAY=5\r\n'
    )
    path.write_bytes(preserved + b"PHOTO_VERIFICATION_ENABLED=false\r\n")
    values = ops.policy_values(policy(), require_approval=True)
    ops.patch_env(path, values)
    assert path.read_bytes().startswith(preserved)
    assert 'PHOTO_VERIFICATION_ENABLED="true"' in path.read_text()
    assert (
        json.loads(
            next(
                line.split("=", 1)[1]
                for line in path.read_text().splitlines()
                if line.startswith("PHOTO_VERIFICATION_CONSENT_TEXT=")
            )
        )
        == values[ops.PREFIX + "CONSENT_TEXT"]
    )


def test_disable_changes_only_new_collection_flag(tmp_path):
    path = tmp_path / "existing.env"
    source = (
        'PHOTO_VERIFICATION_CONSENT_VERSION="unchanged-v1"\n'
        "PHOTO_VERIFICATION_POLICY_APPROVED=true\n"
    )
    path.write_text(source + "PHOTO_VERIFICATION_ENABLED=true\n", encoding="utf-8")
    ops.patch_env(path, {ops.PREFIX + "ENABLED": "false"})
    assert path.read_text().startswith(source)
    assert 'PHOTO_VERIFICATION_ENABLED="false"' in path.read_text()


@pytest.mark.parametrize(
    "changes",
    [
        {"approved": False},
        {"consent_version": "manual-local-d80-82-test-v1"},
        {"pending_hours": 0},
        {"pending_hours": True},
        {"reviewed_retention_hours": 169},
        {"support_contact": "[support]"},
        {"consent_text": "${TOKEN}"},
    ],
)
def test_unapproved_or_incomplete_policy_refused(changes):
    with pytest.raises(ValueError):
        ops.policy_values(policy(**changes), require_approval=True)


def test_changed_consent_requires_new_version(tmp_path):
    path = tmp_path / "existing.env"
    values = ops.policy_values(policy(), require_approval=True)
    path.write_text("UNRELATED=keep\n", encoding="utf-8")
    ops.patch_env(path, values)
    original = path.read_bytes()
    with pytest.raises(ValueError):
        ops.patch_env(path, {**values, ops.PREFIX + "PENDING_HOURS": "24"})
    assert path.read_bytes() == original


def test_duplicates_and_non_photo_changes_refused(tmp_path):
    path = tmp_path / "existing.env"
    path.write_text(
        "PHOTO_VERIFICATION_ENABLED=false\nPHOTO_VERIFICATION_ENABLED=true\n", encoding="utf-8"
    )
    original = path.read_bytes()
    with pytest.raises(ValueError):
        ops.patch_env(path, {ops.PREFIX + "ENABLED": "false"})
    with pytest.raises(ValueError):
        ops.patch_env(path, {"ERASURE_JOURNAL_KEY": "never"})
    assert path.read_bytes() == original


def test_agreed_production_notice_requires_real_contact_substitution():
    template = json.loads(
        (ROOT / "deploy/photo-policy.example.json").read_text(encoding="utf-8-sig")
    )
    with pytest.raises(ValueError):
        ops.policy_values(template, require_approval=True)
    template["consent_text"] = template["consent_text"].replace(
        template["support_contact"], "https://t.me/Synthetic_Support"
    )
    template["support_contact"] = "https://t.me/Synthetic_Support"
    values = ops.policy_values(template, require_approval=True)
    assert values[ops.PREFIX + "PENDING_HOURS"] == "72"
    assert values[ops.PREFIX + "REVIEWED_RETENTION_HOURS"] == "0"
    assert values[ops.PREFIX + "POLICY_APPROVED"] == "true"
    assert "operator_name" not in template
