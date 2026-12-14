"""L4 compliance gate: hard blocker that runs before anything is made or listed.

Contract:
    load_terms(blocklist_dir) -> list[Term] from every *.txt in the folder
    (policy.txt -> category "policy", everything else -> "blocklist").
    Gate(terms, ocr).evaluate(texts, images) -> GateResult. blocked is True
    if ANY flag has severity >= high. Flags are returned, never filtered.
    record(repo, hypothesis_id, result) stores flags; is_blocked(repo, id)
    checks for unresolved high/critical flags; override(...) is the ONLY way
    to clear a flag and requires a human reason, recorded in decisions.

Failure modes:
    Fails closed: unreadable images, missing OCR, and fuzzy near-misses all
    produce flags. Critical flags cannot be overridden at all. A live USPTO
    lookup is intentionally not implemented: there's no clean official search
    API, so the local list is the primary defense (see PLAN.md section 4).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from ..db.repo import Repo
from .matcher import SEVERITY_RANK, Matcher, Term
from .ocr import OcrEngine, OcrUnavailable, UnavailableOcr

BLOCK_AT = SEVERITY_RANK["high"]
MIN_REASON_LEN = 15


class OverrideRefused(Exception):
    pass


@dataclass(frozen=True)
class Flag:
    flag_type: str      # blocklist | fuzzy | policy | ocr | ocr_unavailable
    term: str
    matched: str
    severity: str
    where: str          # "text" or the image path

    @property
    def blocks(self) -> bool:
        return SEVERITY_RANK.get(self.severity, 2) >= BLOCK_AT


@dataclass
class GateResult:
    flags: list[Flag] = field(default_factory=list)

    @property
    def blocked(self) -> bool:
        return any(f.blocks for f in self.flags)


def parse_line(line: str, category: str) -> Term | None:
    line = line.split("#", 1)[0].strip() if not line.lstrip().startswith("#") else ""
    if not line:
        return None
    text, _, sev = line.partition("|")
    sev = sev.strip().lower() or "high"
    if sev not in SEVERITY_RANK:
        raise ValueError(f"bad severity '{sev}' in line: {line!r}")
    return Term(text.strip(), sev, category)


def load_terms(blocklist_dir: Path) -> list[Term]:
    terms = []
    for p in sorted(Path(blocklist_dir).glob("*.txt")):
        category = "policy" if p.stem == "policy" else "blocklist"
        for line in p.read_text().splitlines():
            t = parse_line(line, category)
            if t:
                terms.append(t)
    return terms


class Gate:
    def __init__(self, terms: list[Term], ocr: OcrEngine | None = None):
        self.matcher = Matcher(terms)
        self.ocr = ocr or UnavailableOcr()

    def _flags_for(self, text: str, where: str, ocr: bool = False) -> list[Flag]:
        out = []
        for m in self.matcher.find(text):
            if ocr:
                ftype = "ocr"
            elif m.term.category == "policy":
                ftype = "policy"
            else:
                ftype = "fuzzy" if m.kind == "fuzzy" else "blocklist"
            out.append(Flag(ftype, m.term.text, m.matched, m.term.severity, where))
        return out

    def evaluate(self, texts: list[str], images: list[Path] = ()) -> GateResult:
        res = GateResult()
        for t in texts:
            res.flags += self._flags_for(t, "text")
        for img in images:
            try:
                extracted = self.ocr.extract(Path(img))
            except OcrUnavailable as e:
                res.flags.append(Flag("ocr_unavailable", "(image text)", str(e), "high", str(img)))
                continue
            except Exception as e:
                res.flags.append(Flag("ocr_unavailable", "(image text)", f"unreadable image: {e}", "high", str(img)))
                continue
            res.flags += self._flags_for(extracted, str(img), ocr=True)
        return res


def record(repo: Repo, hypothesis_id: int, result: GateResult) -> list[int]:
    return [repo.add_compliance_flag(hypothesis_id, f.flag_type, f.term, f.matched, f.severity, f.where)
            for f in result.flags]


def is_blocked(repo: Repo, hypothesis_id: int) -> bool:
    return any(SEVERITY_RANK.get(r["severity"], 2) >= BLOCK_AT
               for r in repo.unresolved_flags(hypothesis_id))


def override(repo: Repo, flag_id: int, reason: str) -> int:
    flag = repo.get_flag(flag_id)
    if flag is None:
        raise OverrideRefused(f"no flag #{flag_id}")
    if flag["resolved_by_decision_id"] is not None:
        raise OverrideRefused(f"flag #{flag_id} is already resolved")
    if flag["severity"] == "critical":
        raise OverrideRefused("critical flags can't be overridden; drop the hypothesis instead")
    if len(reason.strip()) < MIN_REASON_LEN:
        raise OverrideRefused(f"give a real reason (at least {MIN_REASON_LEN} characters); it's kept forever")
    repo.begin()
    try:
        did = repo.add_decision(flag["hypothesis_id"], "override_compliance",
                                f"flag #{flag_id} '{flag['term']}': {reason.strip()}", None, "human")
        repo.resolve_flag(flag_id, did)
        repo.commit()
    except Exception:
        repo.rollback()
        raise
    return did
