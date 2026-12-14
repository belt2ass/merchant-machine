"""Image provider interface: generate(prompt, params) -> GeneratedImage.

Contract:
    Providers are pluggable so they can be A/B tested; each reports cost and
    the commercial-use license of what it makes (stored on every asset).
    Callers must call cost.charge() with estimate_cost() BEFORE generate().

Failure modes:
    ProviderError for any generation failure. A provider whose license
    hasn't been confirmed must not be registered (see PROVIDERS).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol


class ProviderError(Exception):
    pass


@dataclass(frozen=True)
class GenParams:
    width: int = 1200
    height: int = 1200
    color: bool = True
    palette: dict = field(default_factory=dict)


@dataclass(frozen=True)
class GeneratedImage:
    path: Path
    cost_usd: float
    provider: str
    license: str
    prompt: str


class ImageProvider(Protocol):
    name: str
    license: str

    def estimate_cost(self, params: GenParams) -> float: ...

    def generate(self, prompt: str, params: GenParams, out: Path) -> GeneratedImage: ...
