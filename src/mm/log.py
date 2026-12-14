"""Structured JSON-lines logging with a run_id on every record.

Contract:
    start_run(logs_dir, command) -> RunLogger. Each run writes to
    logs/YYYY-MM-DD.jsonl; every line is a JSON object with ts, run_id,
    command, level, event, and any extra fields.

Failure modes:
    If the logs dir can't be created or written, OSError propagates: we never
    silently run without an audit trail. Values that look like secrets
    (keys containing 'key', 'token', 'secret', 'password') are redacted.
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SECRET_HINTS = ("key", "token", "secret", "password", "authorization")


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def new_run_id() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S") + "-" + uuid.uuid4().hex[:6]


def _redact(fields: dict[str, Any]) -> dict[str, Any]:
    return {k: ("[redacted]" if any(h in k.lower() for h in SECRET_HINTS) else v) for k, v in fields.items()}


class RunLogger:
    def __init__(self, logs_dir: Path, command: str, run_id: str | None = None):
        self.run_id = run_id or new_run_id()
        self.command = command
        logs_dir.mkdir(parents=True, exist_ok=True)
        self.path = logs_dir / (datetime.now(timezone.utc).strftime("%Y-%m-%d") + ".jsonl")

    def log(self, event: str, level: str = "info", **fields: Any) -> None:
        rec = {"ts": utcnow(), "run_id": self.run_id, "command": self.command,
               "level": level, "event": event, **_redact(fields)}
        with self.path.open("a") as f:
            f.write(json.dumps(rec, default=str) + "\n")

    def info(self, event: str, **fields: Any) -> None:
        self.log(event, "info", **fields)

    def warn(self, event: str, **fields: Any) -> None:
        self.log(event, "warn", **fields)

    def error(self, event: str, **fields: Any) -> None:
        self.log(event, "error", **fields)


def start_run(logs_dir: Path, command: str) -> RunLogger:
    return RunLogger(logs_dir, command)
