"""Real provider contract test ONLY for a disposable Object-Lock test bucket."""

import argparse
import hashlib
import json
import sys
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "backend/src"), str(ROOT / "deploy")]
from botocore.exceptions import ClientError
from configure import read_env
from poidem.services.b2_store import (
    CAPABILITIES,
    JournalError,
    Store,
    native_json,
    native_scope,
    prefix,
)
from poidem.settings import Settings
from pydantic import SecretStr


def verify_delete_key_scope(auth, settings):
    return native_scope(
        auth,
        bucket=settings.erasure_b2_bucket,
        name_prefix=prefix(settings),
        capabilities=CAPABILITIES | {"deleteFiles"},
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--env-file", type=Path, required=True)
    parser.add_argument(
        "--confirm-disposable-test-bucket", action="store_true", required=True
    )
    parser.add_argument(
        "--confirm-compliance-retention", action="store_true", required=True
    )
    args = parser.parse_args()
    raw = read_env(args.env_file)
    bucket = raw["B2_TEST_BUCKET"]
    identity = str(uuid.UUID(raw["B2_TEST_JOURNAL_ID"]))
    if (
        not bucket.endswith("-poidem-journal-test")
        or raw["B2_TEST_BUCKET_ACK"] != bucket
        or identity == "37eeb5f9-df06-4d2d-81c1-496acc8099eb"
    ):
        raise ValueError("Only explicitly named dedicated test storage is allowed")
    s = Settings(
        _env_file=None,
        app_env="testing",
        database_url="postgresql+psycopg://synthetic:synthetic@127.0.0.1:1/synthetic_test",
        erasure_b2_endpoint=raw["B2_TEST_ENDPOINT"],
        erasure_b2_region=raw["B2_TEST_REGION"],
        erasure_b2_bucket=bucket,
        erasure_b2_journal_id=identity,
        erasure_b2_key_id=SecretStr(raw["B2_TEST_KEY_ID"]),
        erasure_b2_application_key=SecretStr(raw["B2_TEST_APPLICATION_KEY"]),
        erasure_b2_retention_days=1,
        erasure_b2_renew_before_days=0,
        erasure_b2_policy_approved=True,
    )
    store = Store(s)
    store.preflight()
    default = store.s3.get_object_lock_configuration(Bucket=bucket)[
        "ObjectLockConfiguration"
    ]["Rule"]["DefaultRetention"]
    if default != {"Mode": "COMPLIANCE", "Days": 1}:
        raise ValueError(
            "Only the dedicated ONE-DAY test bucket is permitted, never production365"
        )
    if store.versions():
        raise ValueError(
            "Test prefix must be empty; never overwrite existing remote data"
        )
    name = prefix(s) + "integration-probe.json"
    until = datetime.now(UTC).replace(microsecond=0) + timedelta(days=1)
    payload = b'{"synthetic":true,"personal_data":false}'
    store.put(name, payload, until)
    versions = store.versions()
    if len(versions) != 1:
        raise ValueError("Expected one protected version")
    version = versions[0][1]
    actual, retention = store.get(name, version)
    assert hashlib.sha256(actual).digest() == hashlib.sha256(payload).digest()
    assert retention["Mode"] == "COMPLIANCE" and retention["RetainUntilDate"] >= until
    # Confirm denial even with deleteFiles: separate TEST-only credential.

    delete_s = s.model_copy(
        update={
            "erasure_b2_key_id": SecretStr(raw["B2_TEST_DELETE_KEY_ID"]),
            "erasure_b2_application_key": SecretStr(
                raw["B2_TEST_DELETE_APPLICATION_KEY"]
            ),
        }
    )
    deletion = Store(
        delete_s
    ).s3  # Never passes runtime preflight; intentionally overprivileged TEST key.
    # Permission denial alone is not proof of Object Lock: verify the TEST key
    # actually has deleteFiles and is scoped to this same dedicated bucket.
    auth = native_json(
        "https://api.backblazeb2.com/b2api/v4/b2_authorize_account",
        key=f"{raw['B2_TEST_DELETE_KEY_ID']}:{raw['B2_TEST_DELETE_APPLICATION_KEY']}".encode(),
    )
    api, account, token, bucket_id = verify_delete_key_scope(auth, s)
    buckets = native_json(
        api + "/b2api/v4/b2_list_buckets",
        token=token,
        body={"accountId": account, "bucketId": bucket_id},
    )["buckets"]
    assert len(buckets) == 1 and buckets[0]["bucketName"] == bucket
    for client in (store.s3, deletion):
        try:
            client.delete_object(Bucket=bucket, Key=name, VersionId=version)
        except ClientError as error:
            assert error.response["ResponseMetadata"]["HTTPStatusCode"] == 403
        else:
            raise AssertionError(
                "Protected object deletion was accepted; contract test failed"
            )
    try:
        store.s3.put_object_retention(
            Bucket=bucket,
            Key=name,
            VersionId=version,
            Retention={
                "Mode": "COMPLIANCE",
                "RetainUntilDate": datetime.now(UTC) + timedelta(minutes=1),
            },
        )
    except ClientError as error:
        assert error.response["ResponseMetadata"]["HTTPStatusCode"] == 403
    else:
        raise AssertionError("COMPLIANCE retention was shortened")
    extended = until + timedelta(hours=1)
    store.extend(name, version, extended)
    assert store.get(name, version)[1]["RetainUntilDate"] >= extended
    store.put(name, payload + b"\n", extended)
    assert len(store.versions()) == 2
    # Force real pagination with one result per page, including historical versions.
    pages = list(
        store.s3.get_paginator("list_object_versions").paginate(
            Bucket=bucket, Prefix=prefix(s), PaginationConfig={"PageSize": 1}
        )
    )
    assert sum(len(p.get("Versions", [])) for p in pages) == 2
    marker_created = False
    try:
        store.s3.delete_object(Bucket=bucket, Key=name)
        marker_created = True
    except ClientError as error:
        assert error.response["ResponseMetadata"]["HTTPStatusCode"] == 403
    if marker_created:
        try:
            store.versions()
        except JournalError as error:
            assert str(error) == "B2_DELETE_MARKER"
        else:
            raise AssertionError("Delete marker was silently ignored")
    assert store.get(name, version)[0] == payload
    proof = {
        "real_backblaze_test": True,
        "compliance_delete_denied": True,
        "retention_shortening_denied": True,
        "extension_verified": True,
        "new_version_preserves_old": True,
        "pagination_verified": True,
        "delete_marker_created": marker_created,
        "production_bucket_used": False,
        "protected_test_versions_not_cleaned_up": True,
    }
    destination = ROOT / ".local/b2/live-integration.json"
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(proof, indent=2))
    print(
        "Real B2 contract checks passed; protected synthetic test versions remain until retention expires"
    )


if __name__ == "__main__":
    try:
        main()
    except JournalError as error:
        raise SystemExit(
            f"Real B2 contract check failed [{error}]; no secrets printed"
        ) from None
    except Exception:  # noqa: BLE001 -- no SDK credentials or payload diagnostics
        raise SystemExit(
            "Real B2 contract check failed/not configured; no secrets printed; do not mark production ready"
        ) from None
