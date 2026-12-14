"""Pre-commit secrets check: block secrets and private data from git.

Contract:
    scan(paths_with_content) -> list[Finding]. check_staged(repo_root) runs
    against `git diff --cached` content and returns findings. As a script
    (`python -m mm.secrets_check`), exits 1 if anything is found.

Blocks:
    .env files (but not .env.example), databases, backups, data/ and logs/
    contents, private keys, and token-shaped strings (GitHub, AWS, Anthropic,
    Slack, generic long key=value assignments).

Failure modes:
    False positives are possible by design (fail closed). Bypass is
    `git commit --no-verify`, which you should never need.
"""
from __future__ import annotations

import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

BLOCKED_NAME_PATTERNS = [
    re.compile(r"(^|/)\.env(\..+)?$"),
    re.compile(r"\.(db|sqlite|sqlite3)(-wal|-shm)?$"),
    re.compile(r"\.db\.gz$"),
    re.compile(r"(^|/)(data|logs|backups|cache)/"),
]
ALLOWED_NAMES = {".env.example"}

CONTENT_PATTERNS = [
    ("private key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("GitHub token", re.compile(r"\b(ghp|gho|ghs|ghu|github_pat)_[A-Za-z0-9_]{20,}")),
    ("AWS access key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("Anthropic key", re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{20,}")),
    ("OpenAI-style key", re.compile(r"\bsk-[A-Za-z0-9]{32,}")),
    ("Slack token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}")),
    ("assigned secret", re.compile(
        r"(?i)\b[A-Z0-9_]*(api_?key|secret|token|password)[A-Z0-9_]*\s*[:=]\s*['\"]?[A-Za-z0-9_\-/+]{16,}")),
]


@dataclass(frozen=True)
class Finding:
    path: str
    reason: str
    line: int | None = None


def blocked_name(path: str) -> str | None:
    name = path.replace("\\", "/")
    if Path(name).name in ALLOWED_NAMES:
        return None
    for pat in BLOCKED_NAME_PATTERNS:
        if pat.search(name):
            return f"file type/location not allowed in git ({pat.pattern})"
    return None


def scan(files: dict[str, str]) -> list[Finding]:
    findings: list[Finding] = []
    for path, content in files.items():
        reason = blocked_name(path)
        if reason:
            findings.append(Finding(path, reason))
            continue
        for i, line in enumerate(content.splitlines(), 1):
            for label, pat in CONTENT_PATTERNS:
                if pat.search(line):
                    findings.append(Finding(path, label, i))
    return findings


def _staged_files(root: Path) -> dict[str, str]:
    names = subprocess.run(["git", "diff", "--cached", "--name-only", "--diff-filter=ACMR"],
                           cwd=root, capture_output=True, text=True, check=True).stdout.split()
    files = {}
    for n in names:
        blob = subprocess.run(["git", "show", f":{n}"], cwd=root, capture_output=True, check=True).stdout
        try:
            files[n] = blob.decode("utf-8")
        except UnicodeDecodeError:
            files[n] = ""  # binary: name checks still apply
    return files


def check_staged(root: Path) -> list[Finding]:
    return scan(_staged_files(root))


def main() -> int:
    root = Path(subprocess.run(["git", "rev-parse", "--show-toplevel"],
                               capture_output=True, text=True, check=True).stdout.strip())
    findings = check_staged(root)
    for f in findings:
        loc = f"{f.path}:{f.line}" if f.line else f.path
        print(f"BLOCKED  {loc}  ({f.reason})", file=sys.stderr)
    if findings:
        print("\nCommit refused by Merchant Machine secrets check.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
