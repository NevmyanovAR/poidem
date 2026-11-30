"""Локальный аудит Git без вывода совпавших секретов и без изменения истории."""

import argparse
import hashlib
import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RULES = {
    "telegram-token": re.compile(rb"(?<![A-Za-z0-9_])[0-9]{8,12}:[A-Za-z0-9_-]{30,}"),
    "github-token": re.compile(
        rb"(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,})"
    ),
    "private-key": re.compile(
        rb"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----[\r\n]+[A-Za-z0-9+/=\r\n]{50,}"
    ),
    "aws-access-key": re.compile(rb"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"),
    "raw-init-data": re.compile(
        rb"auth_date=[0-9]{10}[^\r\n]{0,2000}&hash=[a-f0-9]{64}"
    ),
}


def git(*args):
    result = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, check=False)
    if result.returncode:
        raise RuntimeError("Git audit failed; raw output is not printed")
    return result.stdout


def findings(data, path, source):
    result = []
    for rule, expression in RULES.items():
        for match in expression.finditer(data):
            result.append(
                {
                    "source": source,
                    "path": path,
                    "rule": rule,
                    "fingerprint": hashlib.sha256(match.group()).hexdigest()[:16],
                    "review_required": True,
                }
            )
    return result


def scan():
    tracked = [
        p.decode("utf-8", "surrogateescape")
        for p in git("ls-files", "-z").split(b"\0")
        if p
    ]
    untracked = [
        p.decode("utf-8", "surrogateescape")
        for p in git("ls-files", "--others", "--exclude-standard", "-z").split(b"\0")
        if p
    ]
    result, missing = [], []
    for name in sorted(set(tracked + untracked)):
        path = ROOT / name
        if not path.is_file():
            missing.append(name)
            continue
        result.extend(findings(path.read_bytes(), name, "working-tree"))
    objects = {}
    for row in git("rev-list", "--objects", "--all").splitlines():
        identity, _, name = row.partition(b" ")
        objects[identity] = (
            name.decode("utf-8", "surrogateescape") or "<commit-or-tree>"
        )
    process = subprocess.Popen(
        ["git", "cat-file", "--batch"],
        cwd=ROOT,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )
    checked = 0
    try:
        for identity, name in objects.items():
            process.stdin.write(identity + b"\n")
            process.stdin.flush()
            header = process.stdout.readline().split()
            if len(header) != 3:
                raise RuntimeError("Cannot read a Git object")
            length = int(header[2])
            content = process.stdout.read(length)
            if len(content) != length or process.stdout.read(1) != b"\n":
                raise RuntimeError("Truncated Git object")
            if header[1] in (b"blob", b"commit", b"tag"):
                result.extend(findings(content, name, identity.decode()[:12]))
                checked += 1
    finally:
        process.stdin.close()
        process.stdout.close()
        process.wait(timeout=15)
    review = [name for name in tracked if name.startswith("references/review/")]
    return {
        "patterns_only_not_a_privacy_certificate": True,
        "working_files_checked": len(set(tracked + untracked)),
        "history_objects_checked": checked,
        "findings": result,
        "missing_tracked_files": missing,
        "tracked_review_materials": review,
        "publication_blocked": bool(result or review or missing),
        "history_changed": False,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    destination = args.report.resolve()
    if not destination.is_relative_to(ROOT / ".local"):
        parser.error("Audit report must stay in ignored .local")
    report = scan()
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(
        json.dumps(report, ensure_ascii=True, indent=2), encoding="utf-8"
    )
    print(
        json.dumps(
            {
                key: report[key]
                for key in (
                    "working_files_checked",
                    "history_objects_checked",
                    "publication_blocked",
                    "history_changed",
                )
            }
            | {
                "findings_count": len(report["findings"]),
                "tracked_review_count": len(report["tracked_review_materials"]),
            }
        )
    )


if __name__ == "__main__":
    main()
