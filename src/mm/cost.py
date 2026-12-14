"""Spend ledger + monthly ceiling guard.

Contract:
    charge(repo, cfg, category, amount, ref, run_id) records spend only if it
    keeps this month's total at or under cost.monthly_ceiling_usd.

Failure modes:
    SpendCeilingExceeded is raised (and nothing is recorded) when the charge
    would cross the ceiling. Callers must call charge() BEFORE the paid
    action, so a refusal means the money is never spent.
"""
from __future__ import annotations

from .config import Config
from .db.repo import Repo


class SpendCeilingExceeded(Exception):
    pass


def remaining(repo: Repo, cfg: Config) -> float:
    return float(cfg.get("cost.monthly_ceiling_usd")) - repo.spend_this_month()


def charge(repo: Repo, cfg: Config, category: str, amount_usd: float,
           ref: str | None = None, run_id: str | None = None) -> None:
    if amount_usd < 0:
        raise ValueError("amount_usd must be >= 0")
    left = remaining(repo, cfg)
    if amount_usd > left + 1e-9:
        raise SpendCeilingExceeded(
            f"refused {category} ${amount_usd:.2f}: only ${max(left, 0):.2f} left of the monthly ceiling")
    repo.add_spend(category, amount_usd, ref, run_id)
