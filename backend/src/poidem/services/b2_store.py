"""Backblaze-only S3 transport and read-only Native capability inspection."""

import base64
import json
import logging
import re
from time import monotonic
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import boto3
from botocore.config import Config

CAPABILITIES = {
    "listBuckets",
    "readBuckets",
    "listFiles",
    "readFiles",
    "writeFiles",
    "readBucketRetentions",
    "readFileRetentions",
    "writeFileRetentions",
}


class JournalError(ValueError):
    """Only a stable diagnostic code, never SDK headers, credentials or payloads."""


def prefix(settings):
    return f"poidem-journal/{settings.erasure_b2_journal_id}/"


def native_account(auth):
    """Native v4 envelope only; never include provider data in diagnostics."""
    try:
        storage = auth["apiInfo"]["storageApi"]
        api, account, token = storage["apiUrl"], auth["accountId"], auth["authorizationToken"]
        allowed = storage["allowed"]
    except (KeyError, TypeError):
        raise JournalError("B2_AUTH_RESPONSE") from None
    if not all(isinstance(v, str) and v.strip() for v in (api, account, token)) or not isinstance(
        allowed, dict
    ):
        raise JournalError("B2_AUTH_RESPONSE")
    if not re.fullmatch(r"https://api[0-9]+\.backblazeb2\.com", api):
        raise JournalError("B2_PERMISSIONS")
    return api, account, token, allowed


def native_scope(auth, *, bucket, name_prefix, capabilities):
    """Require exact v4 capabilities and one explicit id/name bucket restriction."""
    api, account, token, allowed = native_account(auth)
    try:
        caps, buckets, scope_prefix = (
            allowed["capabilities"],
            allowed["buckets"],
            allowed["namePrefix"],
        )
    except KeyError:
        raise JournalError("B2_AUTH_RESPONSE") from None
    if (
        not isinstance(caps, list)
        or not all(isinstance(c, str) for c in caps)
        or len(caps) != len(set(caps))
        or buckets is not None
        and not isinstance(buckets, list)
        or scope_prefix is not None
        and not isinstance(scope_prefix, str)
    ):
        raise JournalError("B2_AUTH_RESPONSE")
    if buckets is not None and any(
        not isinstance(row, dict)
        or not all(isinstance(row.get(k), str) and row[k].strip() for k in ("id", "name"))
        for row in buckets
    ):
        raise JournalError("B2_AUTH_RESPONSE")
    if (
        set(caps) != capabilities
        or not buckets
        or len(buckets) != 1
        or buckets[0]["name"] != bucket
        or scope_prefix != name_prefix
    ):
        raise JournalError("B2_PERMISSIONS")
    return api, account, token, buckets[0]["id"]


def validate_config(settings):
    import uuid

    try:
        identity = str(uuid.UUID(settings.erasure_b2_journal_id))
    except ValueError:
        raise JournalError("B2_CONFIG") from None
    region = settings.erasure_b2_region
    if (
        identity != settings.erasure_b2_journal_id
        or not re.fullmatch(r"[a-z]{2}-[a-z]+-[0-9]{3}", region)
        or settings.erasure_b2_endpoint != f"https://s3.{region}.backblazeb2.com"
        or not re.fullmatch(r"[a-z0-9][a-z0-9.-]{4,61}[a-z0-9]", settings.erasure_b2_bucket)
        or not settings.erasure_b2_key_id
        or not settings.erasure_b2_application_key
        or not settings.erasure_b2_policy_approved
        or settings.app_env == "production"
        and settings.erasure_b2_retention_days < 365
        or settings.app_env == "production"
        and settings.erasure_b2_renew_before_days < 1
        or settings.erasure_b2_renew_before_days >= settings.erasure_b2_retention_days
    ):
        raise JournalError("B2_CONFIG")


def native_json(url, *, token=None, key=None, body=None):
    headers = {"Content-Type": "application/json"}
    headers["Authorization"] = token if token else "Basic " + base64.b64encode(key).decode()
    request = Request(
        url, data=json.dumps(body).encode() if body is not None else None, headers=headers
    )
    try:
        with urlopen(request, timeout=15) as result:
            raw = result.read(131073)
    except HTTPError as error:
        if error.code in (401, 403):
            raise JournalError("B2_PERMISSIONS") from None
        raise JournalError("B2_UNAVAILABLE") from None
    if len(raw) > 131072:
        raise JournalError("B2_PERMISSIONS")
    try:
        result = json.loads(raw)
    except (ValueError, UnicodeError):
        raise JournalError("B2_RESPONSE") from None
    if not isinstance(result, dict):
        raise JournalError("B2_RESPONSE")
    return result


class Store:
    def __init__(self, settings):
        validate_config(settings)
        self.settings = settings
        self.deadline = monotonic() + 120
        self.bucket = settings.erasure_b2_bucket
        self.prefix = prefix(settings)
        # Explicit credentials/endpoint: no EC2 metadata, AWS account or IAM fallback.
        for name in ("boto3", "botocore", "urllib3"):
            logging.getLogger(name).setLevel(logging.WARNING)
        self.s3 = boto3.client(
            "s3",
            endpoint_url=settings.erasure_b2_endpoint,
            region_name=settings.erasure_b2_region,
            aws_access_key_id=settings.erasure_b2_key_id.get_secret_value(),
            aws_secret_access_key=settings.erasure_b2_application_key.get_secret_value(),
            config=Config(
                signature_version="s3v4",
                connect_timeout=5,
                read_timeout=15,
                retries={"total_max_attempts": 1},
                request_checksum_calculation="when_required",
                response_checksum_validation="when_required",
                s3={"addressing_style": "path"},
            ),
        )

    def budget(self):
        if monotonic() >= self.deadline:
            raise JournalError("B2_TIMEOUT")

    def preflight(self):
        try:
            self._preflight()
        except (KeyError, TypeError, IndexError, AttributeError):
            raise JournalError("B2_RESPONSE") from None

    def _preflight(self):
        self.budget()
        s = self.settings
        auth = native_json(
            "https://api.backblazeb2.com/b2api/v4/b2_authorize_account",
            key=f"{s.erasure_b2_key_id.get_secret_value()}:{s.erasure_b2_application_key.get_secret_value()}".encode(),
        )
        api, account, token, bucket_id = native_scope(
            auth, bucket=self.bucket, name_prefix=self.prefix, capabilities=CAPABILITIES
        )
        buckets = native_json(
            api + "/b2api/v4/b2_list_buckets",
            token=token,
            body={"accountId": account, "bucketId": bucket_id},
        )["buckets"]
        if (
            len(buckets) != 1
            or buckets[0]["bucketName"] != self.bucket
            or buckets[0]["bucketType"] != "allPrivate"
            or buckets[0].get("lifecycleRules") != []
        ):
            raise JournalError("B2_BUCKET")
        lock = self.s3.get_object_lock_configuration(Bucket=self.bucket)["ObjectLockConfiguration"]
        default = lock.get("Rule", {}).get("DefaultRetention", {})
        duration = default.get("Days", default.get("Years", 0) * 365)
        if (
            lock.get("ObjectLockEnabled") != "Enabled"
            or default.get("Mode") != "COMPLIANCE"
            or duration < s.erasure_b2_retention_days
        ):
            raise JournalError("B2_BUCKET")
        if self.s3.get_bucket_versioning(Bucket=self.bucket).get("Status") != "Enabled":
            raise JournalError("B2_BUCKET")

    def versions(self):
        rows, marker, seen, pages = [], {}, set(), set()
        while True:
            self.budget()
            page = self.s3.list_object_versions(
                Bucket=self.bucket, Prefix=self.prefix, MaxKeys=1000, **marker
            )
            if page.get("DeleteMarkers"):
                raise JournalError("B2_DELETE_MARKER")
            for row in page.get("Versions", []):
                identity = (row["Key"], row["VersionId"])
                if (
                    identity in seen
                    or not identity[0].startswith(self.prefix)
                    or not identity[1]
                    or identity[1] == "null"
                ):
                    raise JournalError("B2_VERSIONS")
                seen.add(identity)
                rows.append(identity)
                if len(rows) > self.settings.erasure_b2_max_versions:
                    raise JournalError("B2_CAPACITY")
            if not page.get("IsTruncated"):
                return sorted(rows)
            following = {"KeyMarker": page.get("NextKeyMarker")}
            if page.get("NextVersionIdMarker"):
                following["VersionIdMarker"] = page["NextVersionIdMarker"]
            cursor = tuple(sorted(following.items()))
            if (
                not following["KeyMarker"]
                or cursor in pages
                or len(pages) >= self.settings.erasure_b2_max_versions
            ):
                raise JournalError("B2_PAGINATION")
            pages.add(cursor)
            marker = following

    def get(self, key, version):
        self.budget()
        result = self.s3.get_object(Bucket=self.bucket, Key=key, VersionId=version)
        try:
            raw = result["Body"].read(65537)
        finally:
            result["Body"].close()
        if len(raw) > 65536:
            raise JournalError("B2_CAPACITY")
        retention = self.s3.get_object_retention(Bucket=self.bucket, Key=key, VersionId=version)[
            "Retention"
        ]
        return raw, retention

    def extend(self, key, version, until):
        self.budget()
        self.s3.put_object_retention(
            Bucket=self.bucket,
            Key=key,
            VersionId=version,
            Retention={"Mode": "COMPLIANCE", "RetainUntilDate": until},
        )

    def put(self, key, raw, until):
        self.budget()
        import hashlib

        self.s3.put_object(
            Bucket=self.bucket,
            Key=key,
            Body=raw,
            ContentType="application/json",
            ContentMD5=base64.b64encode(hashlib.md5(raw, usedforsecurity=False).digest()).decode(),
            ObjectLockMode="COMPLIANCE",
            ObjectLockRetainUntilDate=until,
        )
