from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from poidem import photo_verification_config as diagnostic
from poidem.settings import Settings


@pytest.mark.parametrize(
    "field,value",
    [
        ("photo_verification_enabled", False),
        ("photo_verification_policy_approved", False),
        ("photo_verification_consent_version", ""),
        ("photo_verification_consent_text", " "),
        ("photo_verification_pending_hours", None),
        ("photo_verification_reviewed_retention_hours", None),
        (None, None),
    ],
)
def test_read_only_configuration_report_never_prints_values(field, value):
    settings = SimpleNamespace(
        photo_verification_enabled=True,
        photo_verification_policy_approved=True,
        photo_verification_consent_version="private-draft-version",
        photo_verification_consent_text="private-draft-consent",
        photo_verification_pending_hours=72,
        photo_verification_reviewed_retention_hours=0,
        photo_verification_challenge_seconds=600,
        photo_verification_attempts_per_day=3,
    )
    if field:
        setattr(settings, field, value)
    result = diagnostic.report(settings)
    assert result["collection_ready"] is (field is None)
    assert all(type(item) is bool for item in result["checks"].values())
    assert "private-draft" not in str(result)


def test_validation_error_reports_only_field_names(monkeypatch, capsys):
    def invalid():
        raise ValidationError.from_exception_data(
            "Settings",
            [
                {
                    "type": "int_parsing",
                    "loc": ("PHOTO_VERIFICATION_PENDING_HOURS",),
                    "input": "confidential-invalid-value",
                }
            ],
        )

    monkeypatch.setattr(diagnostic, "Settings", invalid)
    assert diagnostic.main() == 2
    output = capsys.readouterr().out
    assert "PHOTO_VERIFICATION_PENDING_HOURS" in output
    assert "confidential-invalid-value" not in output


def test_invalid_retention_is_rejected_without_using_a_production_policy():
    with pytest.raises(ValidationError):
        Settings(_env_file=None, photo_verification_pending_hours=-1)


def test_model_level_validation_error_is_redacted(monkeypatch, capsys):
    def invalid():
        raise ValidationError.from_exception_data(
            "Settings",
            [
                {
                    "type": "value_error",
                    "loc": (),
                    "input": "private-value",
                    "ctx": {"error": ValueError("private-detail")},
                }
            ],
        )

    monkeypatch.setattr(diagnostic, "Settings", invalid)
    assert diagnostic.main() == 2
    output = capsys.readouterr().out
    assert "configuration" in output and "private" not in output
