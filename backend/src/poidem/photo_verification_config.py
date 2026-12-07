"""Read-only readiness report. Never print environment values or validation input."""

import json

from pydantic import ValidationError

from poidem.services.photo_verification import enabled
from poidem.settings import Settings


def report(settings):
    checks = {
        "PHOTO_VERIFICATION_ENABLED": settings.photo_verification_enabled,
        "PHOTO_VERIFICATION_POLICY_APPROVED": settings.photo_verification_policy_approved,
        "PHOTO_VERIFICATION_CONSENT_VERSION": bool(
            settings.photo_verification_consent_version.strip()
        ),
        "PHOTO_VERIFICATION_CONSENT_TEXT": bool(settings.photo_verification_consent_text.strip()),
        "PHOTO_VERIFICATION_PENDING_HOURS": settings.photo_verification_pending_hours is not None,
        "PHOTO_VERIFICATION_REVIEWED_RETENTION_HOURS": (
            settings.photo_verification_reviewed_retention_hours is not None
        ),
        "PHOTO_VERIFICATION_CHALLENGE_SECONDS": 60
        <= settings.photo_verification_challenge_seconds
        <= 1800,
        "PHOTO_VERIFICATION_ATTEMPTS_PER_DAY": 1
        <= settings.photo_verification_attempts_per_day
        <= 20,
    }
    return {"collection_ready": enabled(settings), "checks": checks}


def main():
    try:
        result = report(Settings())
    except ValidationError as error:
        # ValidationError.__str__/errors input may contain credentials: output field names only.
        result = {
            "collection_ready": False,
            "invalid_fields": sorted(
                {
                    str(item["loc"][0]) if item.get("loc") else "configuration"
                    for item in error.errors()
                }
            ),
        }
    print(json.dumps(result, ensure_ascii=True))
    return 0 if result["collection_ready"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
