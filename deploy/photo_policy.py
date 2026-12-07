"""Operator-only, atomic PHOTO_VERIFICATION_* edits; never print env/policy values."""

import argparse
import json
import os
import re
import stat
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PREFIX = "PHOTO_VERIFICATION_"
FIELDS = {
    "support_contact",
    "consent_version",
    "consent_text",
    "pending_hours",
    "reviewed_retention_hours",
    "approved",
}


def policy_values(data, *, require_approval):
    if not isinstance(data, dict) or set(data) != FIELDS:
        raise ValueError("Complete operator policy required")
    for key in (
        "support_contact",
        "consent_version",
        "consent_text",
    ):
        value = data[key]
        if (
            not isinstance(value, str)
            or len(value.strip()) < 3
            or re.search(r"\[[^]]*\]|\$|TODO", value)
        ):
            raise ValueError(
                "Replace policy placeholders; interpolation is not supported"
            )
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{2,99}", data["consent_version"]):
        raise ValueError("Use a stable ASCII consent version")
    if re.search(
        r"(?:^|[-_.])(test|local|manual)(?:$|[-_.])",
        data["consent_version"],
        re.IGNORECASE,
    ):
        raise ValueError("Local test consent is not a production policy")
    for key, low, high in (
        ("pending_hours", 1, 336),
        ("reviewed_retention_hours", 0, 168),
    ):
        if type(data[key]) is not int or not low <= data[key] <= high:
            raise ValueError("Retention outside supported bounds")
    if type(data["approved"]) is not bool or require_approval and not data["approved"]:
        raise ValueError(
            "Operator approval is required; a draft cannot enable collection"
        )
    if (
        len(data["consent_text"]) < 200
        or data["support_contact"] not in data["consent_text"]
    ):
        raise ValueError("Notice must include the actual support contact")
    return {
        PREFIX + "ENABLED": "true",
        PREFIX + "POLICY_APPROVED": "true",
        PREFIX + "CONSENT_VERSION": data["consent_version"],
        PREFIX + "CONSENT_TEXT": data["consent_text"],
        PREFIX + "PENDING_HOURS": str(data["pending_hours"]),
        PREFIX + "REVIEWED_RETENTION_HOURS": str(data["reviewed_retention_hours"]),
    }


def patch_env(path, updates):
    if (
        path.is_symlink()
        or not path.is_file()
        or any(not k.startswith(PREFIX) for k in updates)
    ):
        raise ValueError("Existing regular env and photo-only edits required")
    original = path.read_bytes()
    source = original.decode("utf-8")
    lines, seen, old = source.splitlines(keepends=True), set(), {}
    for line in lines:
        match = re.match(r"^\s*(PHOTO_VERIFICATION_[A-Z_]+)\s*=(.*?)[\r\n]*$", line)
        if match:
            key, value = match.groups()
            if key in seen:
                raise ValueError("Duplicate photo env key; resolve manually")
            seen.add(key)
            old[key] = (
                json.loads(value) if value.startswith('"') else value.strip().strip("'")
            )
    version = PREFIX + "CONSENT_VERSION"
    if (
        version in updates
        and old.get(version) == updates[version]
        and any(
            old.get(key) != updates[key]
            for key in (
                PREFIX + "CONSENT_TEXT",
                PREFIX + "PENDING_HOURS",
                PREFIX + "REVIEWED_RETENTION_HOURS",
            )
        )
    ):
        raise ValueError("Changed consent or retention requires a new consent version")
    newline = "\r\n" if b"\r\n" in original else "\n"
    pending = dict(updates)
    result = []
    for line in lines:
        key = line.split("=", 1)[0].strip()
        if key in pending:
            result.append(
                key + "=" + json.dumps(pending.pop(key), ensure_ascii=False) + newline
            )
        else:
            result.append(line)
    if pending and result and not result[-1].endswith(("\n", "\r")):
        result.append(newline)
    result.extend(
        key + "=" + json.dumps(value, ensure_ascii=False) + newline
        for key, value in pending.items()
    )
    descriptor, temporary = tempfile.mkstemp(prefix=".photo-policy-", dir=path.parent)
    try:
        os.chmod(temporary, stat.S_IRUSR | stat.S_IWUSR)
        with os.fdopen(descriptor, "wb") as stream:
            stream.write("".join(result).encode("utf-8"))
            stream.flush()
            os.fsync(stream.fileno())
        if path.is_symlink() or path.read_bytes() != original:
            raise ValueError("Env changed concurrently; no replacement performed")
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("check", "apply", "disable"))
    parser.add_argument("--policy", type=Path)
    parser.add_argument("--confirm-approved", action="store_true")
    args = parser.parse_args()
    updates = {PREFIX + "ENABLED": "false"}
    if args.action != "disable":
        if not args.policy or args.policy.is_symlink():
            raise ValueError("Policy file required")
        updates = policy_values(
            json.loads(args.policy.read_text(encoding="utf-8-sig")),
            require_approval=args.action == "apply",
        )
    if args.action == "check":
        print("Policy structure valid; no approval, env update or collection performed")
        return
    if args.action == "apply" and not args.confirm_approved:
        raise ValueError("Explicit --confirm-approved requires actual policy approval")
    if os.name != "posix":
        raise ValueError("Production configuration edits are Ubuntu-only")
    import fcntl

    env = ROOT / "deploy/production.env"
    with (ROOT / "deploy/releases/operation.lock").open("a+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        patch_env(env, updates)
    print("Only photo configuration updated; recreate api/bot; no values printed")


if __name__ == "__main__":
    try:
        main()
    except Exception:  # noqa: BLE001 -- never expose env/policy values or exception inputs
        raise SystemExit(
            "Photo configuration refused; check policy, version, env and operation lock; values redacted"
        ) from None
