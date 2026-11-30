"""Disposable Linux container only: real age + loopback SSH, synthetic bytes.

No VPS, production secrets, real photographs, or application database access.
Only the JSON result leaves the container; all generated keys are temporary.
"""

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path


def run(args):
    result = subprocess.run(args, capture_output=True, check=False)
    if result.returncode:
        raise RuntimeError("Synthetic transport command failed; raw output omitted")
    return result.stdout


def main():
    if (
        sys.platform != "linux"
        or os.environ.get("POIDEM_SYNTHETIC_BACKUP_DRILL") != "1"
    ):
        raise ValueError(
            "Only a disposable explicitly marked Linux test container is allowed"
        )
    os.umask(0o077)
    with tempfile.TemporaryDirectory(
        prefix="poidem-backup-drill-", dir="/run"
    ) as folder:
        root = Path(folder)
        key, host_key, client_key = root / "age.key", root / "host", root / "client"
        run(["age-keygen", "-o", str(key)])
        recipient = run(["age-keygen", "-y", str(key)]).decode().strip()
        plain, encrypted, decrypted = (
            root / "plain.tar",
            root / ("poidem-20261129T000000Z-" + "a" * 32 + ".tar.age"),
            root / "restored.tar",
        )
        plain.write_bytes(b"Synthetic Poidem backup fixture; no personal data\n" * 100)
        run(["age", "-r", recipient, "-o", str(encrypted), str(plain)])
        run(["age", "-d", "-i", str(key), "-o", str(decrypted), str(encrypted)])
        assert plain.read_bytes() == decrypted.read_bytes()
        print("Synthetic age roundtrip passed", flush=True)
        # Recovery keys travel separately, encrypted to an offline age identity.
        from cryptography.fernet import Fernet

        recovery_env = root / "synthetic.env"
        journal_key, hold_key = (
            Fernet.generate_key().decode(),
            Fernet.generate_key().decode(),
        )
        recovery_env.write_text(
            f"ERASURE_JOURNAL_KEY={journal_key}\nERASURE_HOLD_KEY={hold_key}\n"
            "TELEGRAM_BOT_TOKEN=not-a-real-token-must-not-be-sealed\n"
        )
        recipients = root / "recipients"
        recipients.write_text(recipient + "\n")
        sealed_keys = root / "recovery.age"
        run(
            [
                sys.executable,
                "/opt/seal_recovery_keys.py",
                "--env-file",
                str(recovery_env),
                "--recipients",
                str(recipients),
                "--output",
                str(sealed_keys),
                "--journal-id",
                "00000000-0000-0000-0000-000000000132",
            ]
        )
        recovered = json.loads(run(["age", "-d", "-i", str(key), str(sealed_keys)]))
        assert recovered == {
            "journal_id": "00000000-0000-0000-0000-000000000132",
            "ERASURE_JOURNAL_KEY": journal_key,
            "ERASURE_HOLD_KEY": hold_key,
        }
        print("Synthetic recovery keys roundtrip passed", flush=True)
        damaged = root / "damaged.age"
        content = bytearray(encrypted.read_bytes())
        content[-1] ^= 1
        damaged.write_bytes(content)
        rejected = (
            subprocess.run(
                ["age", "-d", "-i", str(key), str(damaged)],
                capture_output=True,
                check=False,
            ).returncode
            != 0
        )
        assert rejected
        for path in (host_key, client_key):
            run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(path)])
        run(["useradd", "-m", "-s", "/bin/sh", "syntheticbackup"])
        run(["usermod", "-p", "*", "syntheticbackup"])
        import pwd

        user = pwd.getpwnam("syntheticbackup")
        remote = Path(user.pw_dir) / "private-backups"
        remote.mkdir(mode=0o700)
        os.chown(remote, user.pw_uid, user.pw_gid)
        authorized = root / "authorized_keys"
        authorized.write_text(
            f'restrict,command="{sys.executable} /opt/backup_receiver.py --root {remote} --kind backup" '
            + client_key.with_suffix(".pub").read_text()
        )
        authorized.chmod(0o644)
        root.chmod(
            0o755
        )  # Only generated PUBLIC host material is referenced by sshd here.
        Path("/run/sshd").mkdir(exist_ok=True)
        server_config = root / "sshd.conf"
        server_config.write_text(
            "Port 2222\nListenAddress 127.0.0.1\n"
            f"HostKey {host_key}\nPidFile {root / 'sshd.pid'}\n"
            "PasswordAuthentication no\nKbdInteractiveAuthentication no\n"
            "PermitRootLogin no\nUsePAM no\nStrictModes yes\n"
            f"AllowUsers syntheticbackup\nAuthorizedKeysFile {authorized}\n"
            "Subsystem sftp internal-sftp\n"
        )
        run(["/usr/sbin/sshd", "-t", "-f", str(server_config)])
        print("Synthetic SSH configuration validated", flush=True)
        server = subprocess.Popen(
            ["/usr/sbin/sshd", "-D", "-f", str(server_config)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            known = root / "known_hosts"
            known.write_text(
                "[127.0.0.1]:2222 " + host_key.with_suffix(".pub").read_text()
            )
            config = root / "ssh_config"
            config.write_text(
                "Host synthetic-backup\n HostName 127.0.0.1\n Port 2222\n"
                f" User syntheticbackup\n IdentityFile {client_key}\n"
                f" IdentitiesOnly yes\n UserKnownHostsFile {known}\n"
            )
            recipients = root / "recipients"
            recipients.write_text(recipient + "\n")
            old = remote / ("poidem-20260101T000000Z-" + "b" * 32 + ".tar.age")
            old.write_bytes(encrypted.read_bytes())
            os.chown(old, user.pw_uid, user.pw_gid)
            os.utime(old, (time.time() - 15 * 86400, time.time() - 15 * 86400))
            spec = importlib.util.spec_from_file_location(
                "scheduler_drill", "/opt/scheduled_backup.py"
            )
            scheduler = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(scheduler)
            values = scheduler.configuration(
                {
                    "BACKUP_POLICY_APPROVED": "true",
                    "BACKUP_APPEND_ONLY_APPROVED": "true",
                    "BACKUP_LOCAL_RETENTION_DAYS": "14",
                    "BACKUP_REMOTE_RETENTION_DAYS": "14",
                    "BACKUP_RECIPIENTS_FILE": str(recipients),
                    "BACKUP_SSH_CONFIG": str(config),
                    "BACKUP_SSH_HOST": "synthetic-backup",
                    "BACKUP_REMOTE_DIRECTORY": str(remote),
                }
            )
            for _attempt in range(10):
                try:
                    scheduler.upload(encrypted, values)
                    break
                except RuntimeError:
                    time.sleep(0.2)
            else:
                raise RuntimeError("Synthetic SSH did not become available")
            print("Synthetic SSH upload passed", flush=True)
            scheduler.upload(encrypted, values)
            assert (remote / encrypted.name).read_bytes() == encrypted.read_bytes()
            assert old.exists()  # Upload credentials cannot prune existing copies.
            rejected_command = subprocess.run(
                ["ssh", "-F", str(config), "synthetic-backup", "rm -rf " + str(remote)],
                capture_output=True,
                check=False,
            )
            assert rejected_command.returncode != 0 and old.exists()
            (remote / (old.name + ".receipt.json")).write_text(
                json.dumps({"received_at": time.time() - 15 * 86400})
            )
            retention_spec = importlib.util.spec_from_file_location(
                "storage_retention", "/opt/storage_retention.py"
            )
            retention = importlib.util.module_from_spec(retention_spec)
            retention_spec.loader.exec_module(retention)
            assert retention.prune(remote) == 1
            assert not old.exists()
            assert not list(remote.glob(".upload-*"))
            known.write_text(
                "[127.0.0.1]:2222 " + client_key.with_suffix(".pub").read_text()
            )
            try:
                scheduler.upload(encrypted, values)
            except RuntimeError:
                pass
            else:
                raise AssertionError("Changed SSH host key was accepted")
            result = {
                "age_version": run(["age", "--version"]).decode().strip(),
                "encryption_roundtrip": True,
                "separate_recovery_keys_roundtrip_without_application_secrets": True,
                "tampering_rejected": True,
                "real_loopback_ssh_transfer_hash_verified": True,
                "strict_host_key_change_rejected": True,
                "storage_owner_retention_14_days": True,
                "append_only_forced_command": True,
                "upload_credential_cannot_delete": True,
                "retry_same_ciphertext_idempotent": True,
                "production_destination_not_contacted": True,
                "real_data_used": False,
            }
            Path("/proof/backup-transport.json").write_text(
                json.dumps(result, indent=2)
            )
            print(json.dumps(result))
        finally:
            server.terminate()
            server.wait(timeout=10)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:  # noqa: BLE001 -- redact all driver/key subprocess errors
        raise SystemExit(
            f"Synthetic transport drill failed ({type(error).__name__}); no secrets printed"
        ) from None
