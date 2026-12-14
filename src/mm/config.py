"""Configuration loading and validation.

Contract:
    load(root) -> Config. Reads config/settings.yaml and config/scoring.yaml
    under `root`, plus `.env` (if present) for secrets. Paths in settings are
    resolved relative to `root`.

Failure modes:
    ConfigError: a file is missing, isn't valid YAML, or a required key is
    missing or has the wrong type. The message names the file and key.
    Secrets are never logged or printed; only their *names* are exposed
    through `Config.secret_names_present`.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


class ConfigError(Exception):
    pass


# (dotted key, expected type) pairs that must exist in settings.yaml
REQUIRED_SETTINGS: list[tuple[str, type | tuple[type, ...]]] = [
    ("paths.db", str),
    ("paths.logs", str),
    ("paths.out", str),
    ("paths.cache", str),
    ("paths.backup_dir", str),
    ("backup.max_age_days", int),
    ("backup.keep", int),
    ("cost.monthly_ceiling_usd", (int, float)),
    ("privacy.retention_days", int),
    ("publishing.caps_per_day", dict),
    ("learning.measurement_window_days", int),
    ("sources", dict),
]
REQUIRED_SCORING: list[tuple[str, type | tuple[type, ...]]] = [
    ("model_version", str),
    ("threshold.min_score", (int, float)),
    ("exponents.a_demand", (int, float)),
    ("exponents.b_competition", (int, float)),
    ("exponents.c_margin", (int, float)),
]


def _get(d: dict, dotted: str) -> Any:
    cur: Any = d
    for part in dotted.split("."):
        if not isinstance(cur, dict) or part not in cur:
            raise KeyError(dotted)
        cur = cur[part]
    return cur


def _validate(data: dict, required, fname: str) -> None:
    for key, typ in required:
        try:
            val = _get(data, key)
        except KeyError:
            raise ConfigError(f"{fname}: missing required key '{key}'") from None
        if isinstance(val, bool) or not isinstance(val, typ):
            raise ConfigError(f"{fname}: key '{key}' should be {typ}, got {type(val).__name__}")


def _read_yaml(path: Path) -> dict:
    if not path.exists():
        raise ConfigError(f"missing config file: {path}")
    try:
        data = yaml.safe_load(path.read_text())
    except yaml.YAMLError as e:
        raise ConfigError(f"{path.name}: invalid YAML: {e}") from None
    if not isinstance(data, dict):
        raise ConfigError(f"{path.name}: expected a mapping at top level")
    return data


def read_dotenv(path: Path) -> dict[str, str]:
    """Parse KEY=VALUE lines. Ignores comments/blank lines. Values may be quoted."""
    out: dict[str, str] = {}
    if not path.exists():
        return out
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        v = v.strip().strip('"').strip("'")
        out[k.strip()] = v
    return out


@dataclass
class Config:
    root: Path
    settings: dict
    scoring: dict
    _secrets: dict[str, str] = field(repr=False, default_factory=dict)

    def path(self, key: str) -> Path:
        p = Path(_get(self.settings, f"paths.{key}"))
        return p if p.is_absolute() else self.root / p

    def get(self, dotted: str, default: Any = None) -> Any:
        try:
            return _get(self.settings, dotted)
        except KeyError:
            return default

    def secret(self, name: str) -> str | None:
        """Environment variables win over .env. Empty values count as absent."""
        val = os.environ.get(name) or self._secrets.get(name)
        return val or None

    @property
    def secret_names_present(self) -> list[str]:
        names = set(k for k, v in self._secrets.items() if v)
        return sorted(names)


def load(root: Path) -> Config:
    root = Path(root).resolve()
    settings = _read_yaml(root / "config" / "settings.yaml")
    scoring = _read_yaml(root / "config" / "scoring.yaml")
    _validate(settings, REQUIRED_SETTINGS, "settings.yaml")
    _validate(scoring, REQUIRED_SCORING, "scoring.yaml")
    return Config(root=root, settings=settings, scoring=scoring, _secrets=read_dotenv(root / ".env"))


def find_root(start: Path | None = None) -> Path:
    """Walk up from `start` (default: cwd) to the directory holding config/settings.yaml."""
    cur = Path(start or Path.cwd()).resolve()
    for p in [cur, *cur.parents]:
        if (p / "config" / "settings.yaml").exists():
            return p
    raise ConfigError("not inside a Merchant Machine repo (no config/settings.yaml found)")
