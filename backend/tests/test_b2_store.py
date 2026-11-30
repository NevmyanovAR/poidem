"""Pinned boto3 request contracts; Stubber is NOT a real COMPLIANCE test."""

import io
from copy import deepcopy

import pytest
from botocore.exceptions import ClientError
from botocore.stub import Stubber
from test_b2_journal import storage as storage
from test_production import load

from poidem.services import b2_store
from poidem.services.b2_store import CAPABILITIES, JournalError, Store, prefix


@pytest.fixture
def contract(storage, monkeypatch):
    settings, _ = storage
    store = Store(settings)
    auth = {
        "accountId": "synthetic",
        "authorizationToken": "synthetic-private-token",
        "apiInfo": {
            "storageApi": {
                "allowed": {
                    "capabilities": sorted(CAPABILITIES),
                    "buckets": [{"id": "synthetic-bucket-id", "name": settings.erasure_b2_bucket}],
                    "namePrefix": prefix(settings),
                },
                "apiUrl": "https://api003.backblazeb2.com",
            }
        },
    }
    bucket = {
        "bucketName": settings.erasure_b2_bucket,
        "bucketType": "allPrivate",
        "lifecycleRules": [],
    }
    monkeypatch.setattr(
        b2_store,
        "native_json",
        lambda url, **kw: auth if "authorize_account" in url else {"buckets": [bucket]},
    )
    return store, settings, auth, bucket


def preflight_stubs(stub, store, *, mode="COMPLIANCE", version="Enabled"):
    stub.add_response(
        "get_object_lock_configuration",
        {
            "ObjectLockConfiguration": {
                "ObjectLockEnabled": "Enabled",
                "Rule": {"DefaultRetention": {"Mode": mode, "Days": 365}},
            }
        },
        {"Bucket": store.bucket},
    )
    if mode == "COMPLIANCE":
        stub.add_response("get_bucket_versioning", {"Status": version}, {"Bucket": store.bucket})


def test_sdk_preflight_uses_backblaze_not_iam_and_required_checksum_mode(contract):
    store, _, _, _ = contract
    with Stubber(store.s3) as stub:
        preflight_stubs(stub, store)
        store.preflight()
        stub.assert_no_pending_responses()
    assert store.s3.meta.config.retries["total_max_attempts"] == 1
    assert store.s3.meta.config.request_checksum_calculation == "when_required"


@pytest.mark.parametrize(
    "extra",
    ["deleteFiles", "writeKeys", "writeBuckets", "bypassGovernance", "writeBucketRetentions"],
)
def test_overprivileged_application_key_is_rejected(contract, extra):
    store, _, auth, _ = contract
    auth["apiInfo"]["storageApi"]["allowed"]["capabilities"].append(extra)
    with pytest.raises(JournalError, match="B2_PERMISSIONS"):
        store.preflight()


@pytest.mark.parametrize(
    "problem",
    [
        "missing_permission",
        "wrong_prefix",
        "all_buckets",
        "public",
        "lifecycle",
        "multiple_buckets",
        "wrong_bucket",
        "empty_buckets",
    ],
)
def test_missing_permissions_or_insecure_bucket_fail_closed(contract, problem):
    store, _, auth, bucket = contract
    allowed = auth["apiInfo"]["storageApi"]["allowed"]
    if problem == "missing_permission":
        allowed["capabilities"].remove("readFileRetentions")
    elif problem == "wrong_prefix":
        allowed["namePrefix"] = None
    elif problem == "all_buckets":
        allowed["buckets"] = None
    elif problem == "multiple_buckets":
        allowed["buckets"].append({"id": "another", "name": "another-bucket"})
    elif problem == "wrong_bucket":
        allowed["buckets"][0]["name"] = "another-bucket"
    elif problem == "empty_buckets":
        allowed["buckets"] = []
    elif problem == "public":
        bucket["bucketType"] = "allPublic"
    else:
        bucket["lifecycleRules"] = [{"daysFromUploadingToHiding": 14}]
    with pytest.raises(JournalError):
        store.preflight()


def test_v4_preflight_uses_allowed_bucket_id_for_native_request(contract, monkeypatch):
    store, _, auth, bucket = contract
    calls = []

    def native(url, **kw):
        calls.append((url, kw))
        return auth if "authorize_account" in url else {"buckets": [bucket]}

    monkeypatch.setattr(b2_store, "native_json", native)
    with Stubber(store.s3) as stub:
        preflight_stubs(stub, store)
        store.preflight()
    assert calls[1][1]["body"] == {"accountId": "synthetic", "bucketId": "synthetic-bucket-id"}
    assert calls[1][1]["token"] == "synthetic-private-token"


@pytest.mark.parametrize(
    "problem",
    [
        "missing_api_info",
        "missing_storage",
        "missing_allowed",
        "legacy_shape",
        "bad_allowed",
        "missing_caps",
        "bad_caps",
        "duplicate_caps",
        "missing_prefix",
        "bad_prefix",
        "missing_buckets",
        "bad_buckets",
        "bad_bucket",
        "missing_id",
        "bad_id",
        "missing_name",
        "bad_token",
        "bad_api",
    ],
)
def test_unexpected_v4_shape_is_safe_for_runtime_and_test_key(contract, problem):
    store, settings, auth, _ = contract
    api = auth["apiInfo"]["storageApi"]
    allowed = api["allowed"]
    if problem == "missing_api_info":
        auth.pop("apiInfo")
    elif problem == "missing_storage":
        auth["apiInfo"].clear()
    elif problem == "missing_allowed":
        api.pop("allowed")
    elif problem == "legacy_shape":
        api.update(api.pop("allowed"))
        api["bucketId"] = "legacy-must-not-be-trusted"
    elif problem == "bad_allowed":
        api["allowed"] = []
    elif problem == "missing_caps":
        allowed.pop("capabilities")
    elif problem == "bad_caps":
        allowed["capabilities"] = "writeFiles"
    elif problem == "duplicate_caps":
        allowed["capabilities"].append("writeFiles")
    elif problem == "missing_prefix":
        allowed.pop("namePrefix")
    elif problem == "bad_prefix":
        allowed["namePrefix"] = 42
    elif problem == "missing_buckets":
        allowed.pop("buckets")
    elif problem == "bad_buckets":
        allowed["buckets"] = {"id": "wrong-shape"}
    elif problem == "bad_bucket":
        allowed["buckets"] = [None]
    elif problem == "missing_id":
        allowed["buckets"][0].pop("id")
    elif problem == "bad_id":
        allowed["buckets"][0]["id"] = 42
    elif problem == "missing_name":
        allowed["buckets"][0].pop("name")
    elif problem == "bad_token":
        auth["authorizationToken"] = None
    else:
        api["apiUrl"] = []
    test_script = load("scripts/check_b2_integration.py")
    for action in (store.preflight, lambda: test_script.verify_delete_key_scope(auth, settings)):
        with pytest.raises(JournalError, match="^B2_AUTH_RESPONSE$") as failure:
            action()
        assert "synthetic-private-token" not in str(failure.value)


@pytest.mark.parametrize(
    "problem",
    [None, "no_delete", "extra_admin", "wrong_prefix", "unrestricted", "multiple", "wrong_name"],
)
def test_integration_delete_key_uses_exact_v4_scope(contract, problem):
    _, settings, auth, _ = contract
    auth = deepcopy(auth)
    allowed = auth["apiInfo"]["storageApi"]["allowed"]
    allowed["capabilities"].append("deleteFiles")
    if problem == "no_delete":
        allowed["capabilities"].remove("deleteFiles")
    elif problem == "extra_admin":
        allowed["capabilities"].append("writeKeys")
    elif problem == "wrong_prefix":
        allowed["namePrefix"] += "other/"
    elif problem == "unrestricted":
        allowed["buckets"] = None
    elif problem == "multiple":
        allowed["buckets"].append({"id": "other", "name": "other-bucket"})
    elif problem == "wrong_name":
        allowed["buckets"][0]["name"] = "other-bucket"
    script = load("scripts/check_b2_integration.py")
    if problem:
        with pytest.raises(JournalError, match="^B2_PERMISSIONS$"):
            script.verify_delete_key_scope(auth, settings)
    else:
        assert script.verify_delete_key_scope(auth, settings) == (
            "https://api003.backblazeb2.com",
            "synthetic",
            "synthetic-private-token",
            "synthetic-bucket-id",
        )


@pytest.mark.parametrize("raw", [b"not json", b"[]", b"null"])
def test_native_invalid_json_response_is_redacted(monkeypatch, raw):
    monkeypatch.setattr(b2_store, "urlopen", lambda *a, **kw: io.BytesIO(raw))
    with pytest.raises(JournalError, match="^B2_RESPONSE$"):
        b2_store.native_json("https://api.backblazeb2.com", key=b"synthetic-only")


@pytest.mark.parametrize("mode,version", [("GOVERNANCE", "Enabled"), ("COMPLIANCE", "Suspended")])
def test_governance_or_suspended_versioning_rejected(contract, mode, version):
    store = contract[0]
    with Stubber(store.s3) as stub:
        preflight_stubs(stub, store, mode=mode, version=version)
        with pytest.raises(JournalError, match="B2_BUCKET"):
            store.preflight()


@pytest.mark.parametrize("with_version_marker", [True, False])
def test_list_versions_reads_all_pages_and_honors_both_markers(contract, with_version_marker):
    store = contract[0]
    name = store.prefix + "records/00000000000000000000.json"
    first = {
        "IsTruncated": True,
        "NextKeyMarker": name,
        "Versions": [{"Key": name, "VersionId": "first"}],
    }
    marker = {"KeyMarker": name}
    if with_version_marker:
        first["NextVersionIdMarker"] = "first"
        marker["VersionIdMarker"] = "first"
    args = {"Bucket": store.bucket, "Prefix": store.prefix, "MaxKeys": 1000}
    with Stubber(store.s3) as stub:
        stub.add_response("list_object_versions", first, args)
        stub.add_response(
            "list_object_versions",
            {"IsTruncated": False, "Versions": [{"Key": name, "VersionId": "second"}]},
            args | marker,
        )
        assert store.versions() == [(name, "first"), (name, "second")]
        stub.assert_no_pending_responses()


def test_delete_marker_is_not_a_missing_journal_or_an_empty_bucket(contract):
    store = contract[0]
    with Stubber(store.s3) as stub:
        stub.add_response(
            "list_object_versions",
            {"DeleteMarkers": [{"Key": store.prefix + "records/0", "VersionId": "marker"}]},
        )
        with pytest.raises(JournalError, match="B2_DELETE_MARKER"):
            store.versions()


def test_get_downloads_explicit_version_and_checks_separate_retention(contract):
    from datetime import UTC, datetime

    store = contract[0]
    args = {"Bucket": store.bucket, "Key": store.prefix + "record", "VersionId": "locked-version"}
    with Stubber(store.s3) as stub:
        stub.add_response(
            "get_object", {"Body": io.BytesIO(b"synthetic"), "ETag": "not-a-sha256"}, args
        )
        stub.add_response(
            "get_object_retention",
            {
                "Retention": {
                    "Mode": "COMPLIANCE",
                    "RetainUntilDate": datetime(2030, 1, 1, tzinfo=UTC),
                }
            },
            args,
        )
        raw, retention = store.get(args["Key"], args["VersionId"])
        assert raw == b"synthetic" and retention["Mode"] == "COMPLIANCE"


@pytest.mark.parametrize("failure", ["403", "timeout"])
def test_transport_errors_never_trigger_delete_or_unprotected_put(contract, failure):
    from datetime import UTC, datetime

    store = contract[0]
    with Stubber(store.s3) as stub:
        stub.add_client_error(
            "put_object",
            service_error_code="AccessDenied" if failure == "403" else "RequestTimeout",
            http_status_code=403 if failure == "403" else 408,
        )
        with pytest.raises(ClientError):
            store.put(store.prefix + "record", b"synthetic", datetime(2030, 1, 1, tzinfo=UTC))
        stub.assert_no_pending_responses()
