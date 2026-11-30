"""One writer on the existing journal volume; signed, version-audited WORM chain."""

import base64
import hashlib
import hmac
import json
import logging
import re
from datetime import UTC, datetime, timedelta

import anyio

from poidem.services import erasure_journal as journal
from poidem.services.b2_store import JournalError, Store, prefix

ZERO = "0" * 64


async def maintenance(settings, due, at):
    """Reuse the API maintenance loop; fresh network verification once a day."""
    if settings.erasure_journal_backend != "b2_s3" or at < due:
        return due
    try:
        await anyio.to_thread.run_sync(lambda: mirror(settings))
    except Exception:
        logging.getLogger("poidem.erasure").warning("b2_journal_maintenance_unavailable")
        return at + 300
    return at + 86400


def now():
    return datetime.now(UTC)


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def signing_key(settings):
    key = base64.urlsafe_b64decode(settings.erasure_journal_key.get_secret_value())
    return hmac.digest(key, b"poidem-b2-chain-v1", "sha256")


def node(settings, seq, previous, kind, data, until):
    body = {
        "format": "poidem-b2-v1",
        "journal_id": settings.erasure_b2_journal_id,
        "sequence": seq,
        "previous": previous,
        "kind": kind,
        "data": data,
        "protected_until": until.isoformat(),
    }
    raw = canonical(
        {**body, "mac": hmac.digest(signing_key(settings), canonical(body), "sha256").hex()}
    )
    if len(raw) > 65536:
        raise JournalError("B2_CAPACITY")
    return raw


def decode(settings, raw):
    value = json.loads(raw)
    mac = value.pop("mac")
    if (
        not hmac.compare_digest(
            mac, hmac.digest(signing_key(settings), canonical(value), "sha256").hex()
        )
        or canonical({**value, "mac": mac}) != raw
    ):
        raise JournalError("B2_SIGNATURE")
    if value["format"] != "poidem-b2-v1" or value["journal_id"] != settings.erasure_b2_journal_id:
        raise JournalError("B2_IDENTITY")
    until = datetime.fromisoformat(value["protected_until"])
    if until.tzinfo is None:
        raise JournalError("B2_CHAIN")
    value["until"] = until
    return value


def key(settings, seq):
    return prefix(settings) + f"records/{seq:020d}.json"


def scan(store, settings, *, genesis=None, partial=False):
    versions = store.versions()
    if not versions:
        return {"nodes": [], "entries": {}, "payloads": {}, "versions": [], "raw": []}
    grouped, protections, total = {}, [], 0
    for name, version in versions:
        match = re.fullmatch(re.escape(prefix(settings)) + r"records/([0-9]{20})\.json", name)
        if not match:
            raise JournalError("B2_CHAIN")
        raw, retention = store.get(name, version)
        total += len(raw)
        if total > 16 * 1024 * 1024:
            raise JournalError("B2_CAPACITY")
        value = decode(settings, raw)
        seq = int(match[1])
        if value["sequence"] != seq or type(value["sequence"]) is not int:
            raise JournalError("B2_CHAIN")
        if seq in grouped and grouped[seq][0] != raw:
            raise JournalError("B2_FORK")
        grouped[seq] = (raw, value)
        protections.append((name, version, retention))
    if sorted(grouped) != list(range(len(grouped))):
        raise JournalError("B2_GAP")
    raws = [grouped[i][0] for i in range(len(grouped))]
    nodes = [grouped[i][1] for i in range(len(grouped))]
    if nodes[0]["kind"] != "genesis" or nodes[0]["previous"] != ZERO:
        raise JournalError("B2_CHAIN")
    if genesis and digest(raws[0]) != genesis:
        raise JournalError("B2_IDENTITY")
    entries, payloads, imported = {}, {}, {}
    count = nodes[0]["data"]["initial_count"]
    if type(count) is not int or count < 0 or count > settings.erasure_b2_max_versions:
        raise JournalError("B2_CHAIN")
    for seq, value in enumerate(nodes):
        if seq and (
            value["previous"] != digest(raws[seq - 1]) or value["until"] < nodes[seq - 1]["until"]
        ):
            raise JournalError("B2_CHAIN")
        if seq == 0:
            continue
        if value["kind"] == "receipt":
            row = value["data"]
            identity = row["request_id"]
            import uuid

            if str(uuid.UUID(identity)) != identity or identity in entries:
                raise JournalError("B2_DUPLICATE")
            encrypted = base64.b64decode(row["ciphertext"], validate=True)
            if digest(encrypted) != row["sha256"]:
                raise JournalError("B2_HASH")
            receipt = json.loads(journal.configured(settings)[1].decrypt(encrypted))
            if receipt["request_id"] != identity or receipt["policy"] != "D73-v1":
                raise JournalError("B2_SIGNATURE")
            uuid.UUID(receipt["user_id"])
            entries[identity], payloads[identity] = digest(encrypted), encrypted
            if seq <= count:
                imported[identity] = digest(encrypted)
        elif value["kind"] != "renewal" or value["data"] or seq <= count:
            raise JournalError("B2_CHAIN")
    if len(nodes) > count:
        if digest(canonical(imported)) != nodes[0]["data"]["initial_sha256"]:
            raise JournalError("B2_INITIAL_IMPORT")
    elif not partial:
        raise JournalError("B2_INITIAL_IMPORT")
    horizon = nodes[-1]["until"]
    if horizon <= now():
        raise JournalError("B2_EXPIRED")
    for _, _, retention in protections:
        if (
            retention.get("Mode") != "COMPLIANCE"
            or retention.get("RetainUntilDate", now()) < horizon
        ):
            raise JournalError("B2_RETENTION")
    # A paginated enumeration is not a snapshot. Fail closed if its frontier changes.
    if versions != store.versions():
        raise JournalError("B2_UNSTABLE")
    return {
        "nodes": nodes,
        "entries": entries,
        "payloads": payloads,
        "versions": protections,
        "raw": raws,
    }


def descriptor(settings):
    return {
        "endpoint": settings.erasure_b2_endpoint,
        "bucket": settings.erasure_b2_bucket,
        "prefix": prefix(settings),
        "journal_id": settings.erasure_b2_journal_id,
    }


def read_meta(root, cipher, name):
    path = root / name
    if path.is_symlink():
        raise JournalError("B2_LOCAL_STATE")
    return json.loads(cipher.decrypt(path.read_bytes())) if path.exists() else None


def save_meta(root, cipher, name, value):
    journal.atomic(root / name, cipher.encrypt(canonical(value)))


def bound(settings, root, cipher, chain):
    if not settings.erasure_b2_genesis_sha256 or not chain["nodes"]:
        raise JournalError("B2_NOT_CONNECTED")
    state = read_meta(root, cipher, ".b2-state")
    if (
        not state
        or state["store"] != descriptor(settings)
        or state["genesis"] != settings.erasure_b2_genesis_sha256
    ):
        raise JournalError("B2_NOT_CONNECTED")
    if (
        state["sequence"] >= len(chain["raw"])
        or digest(chain["raw"][state["sequence"]]) != state["head"]
    ):
        raise JournalError("B2_ROLLBACK")


def checkpoint(settings, root, cipher, chain):
    value = {
        "store": descriptor(settings),
        "genesis": digest(chain["raw"][0]),
        "sequence": len(chain["raw"]) - 1,
        "head": digest(chain["raw"][-1]),
        "entries_sha256": digest(canonical(chain["entries"])),
    }
    save_meta(root, cipher, ".b2-state", value)
    return value


def append(store, settings, chain, raw, *, partial=False):
    value = decode(settings, raw)
    horizon = value["until"]
    for name, version, retention in chain["versions"]:
        if retention["RetainUntilDate"] < horizon:
            store.extend(name, version, horizon)
    try:
        store.put(key(settings, value["sequence"]), raw, horizon)
    except Exception:
        # A lost response is not proof of failure. Read explicit versions again.
        result = scan(store, settings, partial=partial)
        seq = value["sequence"]
        if len(result["raw"]) <= seq or result["raw"][seq] != raw:
            raise JournalError("B2_WRITE_UNCONFIRMED") from None
        return result
    result = scan(store, settings, partial=partial)
    if len(result["raw"]) <= value["sequence"] or result["raw"][value["sequence"]] != raw:
        raise JournalError("B2_WRITE_UNCONFIRMED")
    return result


def bootstrap(settings):
    """Explicit first connection; never initializes or regenerates local identity."""
    from sqlalchemy import create_engine, text

    from poidem.services.admin_permissions import TEAM_LOCK

    store = Store(settings)
    store.preflight()
    engine = create_engine(settings.database_url.get_secret_value(), hide_parameters=True)
    try:
        with engine.begin() as connection:
            if not connection.scalar(
                text("SELECT pg_try_advisory_xact_lock(:key)"), {"key": TEAM_LOCK}
            ):
                raise JournalError("B2_BUSY")
            root, cipher = journal.configured(settings)
            with journal.locked(root):
                anchor, receipts = journal.load_locked(root, cipher)
                if anchor["journal_id"] != settings.erasure_b2_journal_id:
                    raise JournalError("B2_IDENTITY")
                journal.validate_known(connection.execute(journal.KNOWN_ERASURES), receipts)
                return connect_locked(store, settings, root, cipher, anchor)
    finally:
        engine.dispose()


def connect_locked(store, settings, root, cipher, anchor):
    chain = scan(store, settings, partial=True)
    ticket = read_meta(root, cipher, ".b2-bootstrap")
    if not ticket:
        if chain["nodes"]:
            raise JournalError("B2_REMOTE_NOT_EMPTY")
        horizon = now().replace(microsecond=0) + timedelta(days=settings.erasure_b2_retention_days)
        raw = node(
            settings,
            0,
            ZERO,
            "genesis",
            {
                "initial_count": len(anchor["entries"]),
                "initial_sha256": digest(canonical(anchor["entries"])),
            },
            horizon,
        )
        ticket = {
            "store": descriptor(settings),
            "entries": anchor["entries"],
            "genesis": base64.b64encode(raw).decode(),
        }
        save_meta(root, cipher, ".b2-bootstrap", ticket)  # Durable intent BEFORE the first PUT.
    if ticket["store"] != descriptor(settings) or ticket["entries"] != anchor["entries"]:
        raise JournalError("B2_BOOTSTRAP_CHANGED")
    raw = base64.b64decode(ticket["genesis"])
    genesis = digest(raw)
    if settings.erasure_b2_genesis_sha256 and settings.erasure_b2_genesis_sha256 != genesis:
        raise JournalError("B2_IDENTITY")
    if chain["nodes"] and chain["raw"][0] != raw:
        raise JournalError("B2_REMOTE_NOT_EMPTY")
    if not chain["nodes"]:
        chain = append(store, settings, chain, raw, partial=True)
    horizon = chain["nodes"][0]["until"]
    for seq, identity in enumerate(sorted(anchor["entries"]), 1):
        payload = (root / (identity + ".receipt")).read_bytes()
        data = {
            "request_id": identity,
            "sha256": digest(payload),
            "ciphertext": base64.b64encode(payload).decode(),
        }
        record = node(settings, seq, digest(chain["raw"][seq - 1]), "receipt", data, horizon)
        if seq < len(chain["raw"]):
            if chain["raw"][seq] != record:
                raise JournalError("B2_REMOTE_NOT_EMPTY")
        else:
            chain = append(store, settings, chain, record, partial=True)
    chain = scan(store, settings, genesis=genesis)
    if chain["entries"] != anchor["entries"]:
        raise JournalError("B2_REMOTE_NOT_EMPTY")
    checkpoint(settings, root, cipher, chain)
    return {
        "verified": True,
        "journal_id": anchor["journal_id"],
        "genesis_sha256": genesis,
        "sequence": len(chain["raw"]) - 1,
        "receipts": len(chain["entries"]),
    }


def mirror(settings):
    store = Store(settings)
    store.preflight()
    root, cipher = journal.configured(settings)
    with journal.locked(root):
        anchor, _ = journal.load_locked(root, cipher)
        if anchor["journal_id"] != settings.erasure_b2_journal_id:
            raise JournalError("B2_IDENTITY")
        chain = scan(store, settings, genesis=settings.erasure_b2_genesis_sha256)
        bound(settings, root, cipher, chain)
        if any(anchor["entries"].get(k) != v for k, v in chain["entries"].items()):
            raise JournalError("B2_LOCAL_ROLLBACK")
        pending = read_meta(root, cipher, ".b2-pending")
        if pending:
            raw = base64.b64decode(pending["record"])
            value = decode(settings, raw)
            if value["sequence"] < len(chain["raw"]):
                if chain["raw"][value["sequence"]] != raw:
                    raise JournalError("B2_FORK")
            elif value["sequence"] == len(chain["raw"]) and value["previous"] == digest(
                chain["raw"][-1]
            ):
                chain = append(store, settings, chain, raw)
            else:
                raise JournalError("B2_FORK")
            checkpoint(settings, root, cipher, chain)
            (root / ".b2-pending").unlink()
        identities = sorted(set(anchor["entries"]) - set(chain["entries"]))
        for identity in identities + (
            [None]
            if not identities
            and chain["nodes"][-1]["until"]
            <= now() + timedelta(days=settings.erasure_b2_renew_before_days)
            else []
        ):
            horizon = max(
                chain["nodes"][-1]["until"],
                now().replace(microsecond=0) + timedelta(days=settings.erasure_b2_retention_days),
            )
            data = {}
            if identity:
                payload = (root / (identity + ".receipt")).read_bytes()
                data = {
                    "request_id": identity,
                    "sha256": digest(payload),
                    "ciphertext": base64.b64encode(payload).decode(),
                }
            raw = node(
                settings,
                len(chain["raw"]),
                digest(chain["raw"][-1]),
                "receipt" if identity else "renewal",
                data,
                horizon,
            )
            save_meta(root, cipher, ".b2-pending", {"record": base64.b64encode(raw).decode()})
            chain = append(store, settings, chain, raw)
            checkpoint(settings, root, cipher, chain)
            (root / ".b2-pending").unlink()
        if chain["entries"] != anchor["entries"]:
            raise JournalError("B2_LOCAL_ROLLBACK")
        state = checkpoint(settings, root, cipher, chain)
        return {"verified": True, "sequence": state["sequence"], "sha256": state["head"]}


def restore(settings):
    """Recover the SAME journal, including after loss of local files; no DB writes."""
    store = Store(settings)
    store.preflight()
    if not re.fullmatch(r"[a-f0-9]{64}", settings.erasure_b2_genesis_sha256):
        raise JournalError("B2_NOT_CONNECTED")
    chain = scan(store, settings, genesis=settings.erasure_b2_genesis_sha256)
    if not chain["nodes"]:
        raise JournalError("B2_NOT_CONNECTED")
    root, cipher = journal.configured(settings)
    remote_receipts = [json.loads(cipher.decrypt(raw)) for raw in chain["payloads"].values()]
    journal.assert_known_sync(settings, remote_receipts)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    root.chmod(0o700)
    with journal.locked(root):
        if (root / ".anchor").exists():
            if (root / ".anchor").is_symlink():
                raise JournalError("B2_LOCAL_CONFLICT")
            old = json.loads(cipher.decrypt((root / ".anchor").read_bytes()))
            if old["journal_id"] != settings.erasure_b2_journal_id or any(
                chain["entries"].get(k) != v for k, v in old["entries"].items()
            ):
                raise JournalError("B2_LOCAL_CONFLICT")
        for path in root.glob("*.receipt"):
            if path.is_symlink() or chain["payloads"].get(path.stem) != path.read_bytes():
                raise JournalError("B2_LOCAL_CONFLICT")
        for identity, encrypted in chain["payloads"].items():
            journal.atomic(root / (identity + ".receipt"), encrypted)
        journal.atomic(
            root / ".anchor",
            cipher.encrypt(
                canonical(
                    {
                        "journal_id": settings.erasure_b2_journal_id,
                        "policy": "D73-v1",
                        "entries": chain["entries"],
                    }
                )
            ),
        )
        checkpoint(settings, root, cipher, chain)
        (root / ".b2-pending").unlink(missing_ok=True)
        anchor, receipts = journal.load_locked(root, cipher)
    journal.assert_known_sync(settings, receipts)
    return {
        "journal_id": anchor["journal_id"],
        "receipts": len(receipts),
        "restored": True,
        "api_or_bot_started": False,
        "reconciliation_required": True,
    }
