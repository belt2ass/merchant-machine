"""Template-driven, style-anchored prompt construction + lint.

Contract:
    load_library(path) -> (styles, templates, lint_cfg).
    lint_template(text, lint_cfg) -> list[str] problems: banned filler words
    ("beautiful", "8k", ...) or missing required slots.
    render(template_id, style_id, subject, library) -> prompt string. The
    subject is the ONLY free slot; everything else comes from the style.

Failure modes:
    PromptError for unknown template/style, lint failures, or a subject that
    contains banned words. The build fails rather than sending a vague prompt.
"""
from __future__ import annotations

import re
from pathlib import Path

import yaml


class PromptError(Exception):
    pass


def load_library(path: Path) -> tuple[dict, dict, dict]:
    data = yaml.safe_load(Path(path).read_text())
    return data["styles"], data["templates"], data["lint"]


def _banned_hits(text: str, banned: list[str]) -> list[str]:
    low = text.lower()
    return [w for w in banned if re.search(rf"(?<![a-z0-9]){re.escape(w.lower())}(?![a-z0-9])", low)]


def lint_template(text: str, lint_cfg: dict) -> list[str]:
    problems = [f"banned word '{w}'" for w in _banned_hits(text, lint_cfg["banned_words"])]
    for slot in lint_cfg["required_slots"]:
        if "{" + slot + "}" not in text:
            problems.append(f"missing slot {{{slot}}}")
    return problems


def lint_library(path: Path) -> list[str]:
    styles, templates, lint_cfg = load_library(path)
    out = [f"template '{k}': {p}" for k, t in templates.items() for p in lint_template(t, lint_cfg)]
    for k, st in styles.items():
        joined = " ".join(str(v) for v in st.values())
        out += [f"style '{k}': banned word '{w}'" for w in _banned_hits(joined, lint_cfg["banned_words"])]
        if not st.get("negatives"):
            out.append(f"style '{k}': no negatives")
    return out


def render(template_id: str, style_id: str, subject: str, library: tuple[dict, dict, dict]) -> str:
    styles, templates, lint_cfg = library
    if template_id not in templates:
        raise PromptError(f"unknown template '{template_id}'")
    if style_id not in styles:
        raise PromptError(f"unknown style '{style_id}'")
    problems = lint_template(templates[template_id], lint_cfg)
    if problems:
        raise PromptError(f"template '{template_id}' fails lint: {problems}")
    if hits := _banned_hits(subject, lint_cfg["banned_words"]):
        raise PromptError(f"subject uses banned words {hits}")
    st = styles[style_id]
    return templates[template_id].format(subject=subject.strip(), line_weight=st["line_weight"], fill=st["fill"],
                                         palette=st["palette"], composition=st["composition"],
                                         negatives=", ".join(st["negatives"]))
