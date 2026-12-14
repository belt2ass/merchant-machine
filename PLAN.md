# Merchant Machine: Build Plan (awaiting approval)

Status: PLAN ONLY. No implementation code until you approve.
Date: 2026-12-14

---

## 0. Key technical decisions (short)

| Decision | Choice | Why |
|---|---|---|
| Language | Python 3.11+ | Requested; standard library covers most needs |
| CLI | `argparse` (stdlib) | No dependency needed; `typer` is nicer but optional |
| HTTP | `urllib` (stdlib), wrapped in `mm/http.py` | One place for timeout, retry with jitter, and caching; no `requests` dependency |
| DB | `sqlite3` (stdlib) | Requested. Plain-SQL migrations, no ORM |
| Config | YAML via **PyYAML** | Weights must be hand-editable; JSON is the stdlib alternative but has no comments |
| Images / PDF | **Pillow** | Builds multi-page 300 DPI PDFs from images and handles all image QA. Avoids also needing reportlab |
| Duplicate detection | Own dHash/pHash on Pillow (~30 lines) | Avoids the `imagehash` dependency |
| Fuzzy matching | `difflib` (stdlib) to start | `rapidfuzz` is faster; switch only if speed becomes a problem |
| Tests | **pytest + pytest-cov** (dev only) | Coverage gate of 80% or more on business logic |
| Secrets check | Plain git pre-commit hook script, stdlib | Avoids the `pre-commit` framework dependency |

**Core dependencies to approve now:** PyYAML, Pillow. **Dev:** pytest, pytest-cov.
**Asked for later, at the milestone that needs them:** OCR (pytesseract + the
tesseract binary, M2), an LLM SDK (M5/M6), image provider SDKs (M4), pytrends (M6, optional).

---

## 1. File tree

```
merchant-machine/
├── pyproject.toml                # package + `mm` console entry point
├── README.md
├── .env.example                  # names of secrets, never values
├── .gitignore                    # data/, logs/, out/, cache/, .env
├── hooks/pre-commit              # blocks .env, keys, tokens from commits
├── config/
│   ├── settings.yaml             # spend ceiling, publish caps, windows, source max-age
│   ├── scoring.yaml              # all scoring weights + normalization constants
│   ├── events.yaml               # seed seasonal calendar
│   ├── styles.yaml               # named art styles (line weight, palette, negatives)
│   ├── mockups.yaml              # named mockup/thumbnail styles
│   └── blocklist/                # hand-extendable compliance lists
│       ├── characters.txt  franchises.txt  sports.txt  universities.txt
│       ├── brands.txt  celebrities.txt  lyrics_phrases.txt
│       └── custom.txt
├── migrations/
│   └── 0001_init.sql
├── src/mm/
│   ├── cli.py                    # `mm doctor|ingest|calendar|score|plan|build|approve|
│   │                             #  spotcheck|publish|package-kdp|outcomes|learn|report`
│   ├── config.py                 # load + validate YAML and .env
│   ├── log.py                    # structured JSON logs, run_id
│   ├── http.py                   # timeout, retry+jitter, TTL cache
│   ├── cost.py                   # spend ledger + monthly ceiling guard
│   ├── approvals.py              # decisions table writes; approval checks
│   ├── db/
│   │   ├── migrate.py
│   │   ├── models.py             # dataclasses for every table
│   │   └── repo.py               # ONLY place with SQL
│   ├── sensing/                  # L1
│   │   ├── base.py               # SignalSource protocol
│   │   ├── csv_import.py         # eRank/Everbee/Helium10/BSR/Redbubble/ad-library CSVs
│   │   ├── etsy.py               # Etsy Open API v3 (disabled until ToS confirmed)
│   │   └── trends.py             # Google Trends (optional, isolated)
│   ├── intel/                    # L1.5–L1.9
│   │   ├── patterns.py           # winner -> winner_patterns (never assets)
│   │   ├── review_gaps.py
│   │   ├── gap_scanner.py
│   │   └── lexicon.py
│   ├── calendar/events.py        # L1.7 lead windows
│   ├── scoring/                  # L2
│   │   ├── scoring.py            # pure, versioned score()
│   │   ├── allocator.py
│   │   └── commitment.py         # persona-commit proposals
│   ├── compliance/               # L4
│   │   ├── gate.py
│   │   ├── matcher.py            # normalization + fuzzy matching
│   │   └── ocr.py                # text-in-image check
│   ├── production/               # L3
│   │   ├── base.py               # ProductAdapter protocol
│   │   ├── digital_bundle.py  kdp.py  pod.py  personalize.py  bulk.py
│   │   ├── prompts.py            # templates + lint (bans filler words, competitor refs)
│   │   ├── qa.py                 # DPI, size, color mode, grayscale, phash, legibility
│   │   └── providers/base.py     # ImageProvider protocol (+ concrete providers later)
│   ├── llm/base.py               # LLMProvider protocol (pluggable)
│   ├── listing/                  # L5
│   │   ├── writer.py
│   │   └── cs_templates.py
│   ├── publish/                  # L6
│   │   ├── base.py               # Publisher protocol
│   │   ├── etsy.py  printify.py  pinterest.py
│   │   └── kdp_package.py        # human-upload packages only
│   ├── learning/                 # L7
│   │   ├── outcomes.py  refit.py  calibration.py  strategy_audit.py
│   └── report.py                 # L8
├── tests/
│   ├── fixtures/                 # synthetic niches, trap terms, sample CSVs, images
│   └── test_*.py
├── data/   logs/   out/   cache/  # all gitignored
```

---

## 2. SQLite schema (`migrations/0001_init.sql`)

```sql
PRAGMA foreign_keys = ON;
PRAGMA journal_mode = WAL;

-- Timestamps are ISO-8601 UTC TEXT. Booleans are INTEGER 0/1.
-- Nothing is ever deleted: rows carry a status column instead.

CREATE TABLE schema_migrations (
  version     TEXT PRIMARY KEY,
  applied_at  TEXT NOT NULL
);

CREATE TABLE runs (
  run_id      TEXT PRIMARY KEY,
  command     TEXT NOT NULL,
  started_at  TEXT NOT NULL,
  finished_at TEXT,
  status      TEXT NOT NULL DEFAULT 'running'   -- running|ok|failed
);

CREATE TABLE fetch_log (
  id          INTEGER PRIMARY KEY,
  run_id      TEXT REFERENCES runs(run_id),
  source      TEXT NOT NULL,
  request_key TEXT NOT NULL,
  fetched_at  TEXT NOT NULL,
  status      TEXT NOT NULL,                     -- ok|cached|error|refused
  detail      TEXT
);

CREATE TABLE personas (
  id           INTEGER PRIMARY KEY,
  name         TEXT NOT NULL UNIQUE,
  description  TEXT,
  status       TEXT NOT NULL DEFAULT 'exploring', -- exploring|committed|retired
  committed_at TEXT
);

CREATE TABLE niches (
  id          INTEGER PRIMARY KEY,
  persona_id  INTEGER REFERENCES personas(id),
  seed_term   TEXT NOT NULL,
  parent_term TEXT,
  source      TEXT NOT NULL,
  first_seen  TEXT NOT NULL,
  status      TEXT NOT NULL DEFAULT 'candidate'   -- candidate|active|blocked|killed
);
-- SQLite treats NULLs as distinct in UNIQUE constraints, so a plain
-- UNIQUE(seed_term, persona_id) would allow duplicate unassigned niches.
CREATE UNIQUE INDEX ux_niches_term_persona
  ON niches(lower(seed_term), IFNULL(persona_id, 0));

CREATE TABLE niche_features (
  id                  INTEGER PRIMARY KEY,
  niche_id            INTEGER NOT NULL REFERENCES niches(id),
  ts                  TEXT NOT NULL,
  source              TEXT NOT NULL,
  demand_proxy        REAL,
  competition_index   REAL,
  listing_count       INTEGER,
  median_price        REAL,
  median_review_count REAL,
  top10_review_share  REAL,
  review_velocity     REAL,
  seasonality_peak    TEXT,
  trend_slope         REAL,
  gap_ratio           REAL,
  cross_platform_gap  REAL,
  est_monthly_revenue REAL,
  raw_json            TEXT NOT NULL
);
CREATE INDEX ix_nf_niche_ts ON niche_features(niche_id, ts);

CREATE TABLE events (
  id                       INTEGER PRIMARY KEY,
  name                     TEXT NOT NULL UNIQUE,
  date_rule                TEXT NOT NULL,   -- e.g. 'fixed:05-06..05-12', 'nth:2:sun:05'
  category                 TEXT NOT NULL,   -- holiday|profession|awareness|season
  demand_onset_offset_days INTEGER,         -- days before event that demand starts rising
  lead_days                INTEGER NOT NULL DEFAULT 75,
  source                   TEXT NOT NULL
);

CREATE TABLE winner_patterns (
  id             INTEGER PRIMARY KEY,
  niche_id       INTEGER REFERENCES niches(id),
  source         TEXT NOT NULL,
  buyer_persona  TEXT,
  angle          TEXT,
  format         TEXT,
  price_point    REAL,
  personalized   INTEGER,
  style_tags     TEXT,               -- JSON array
  longevity_days INTEGER,
  gap_notes      TEXT,
  raw_json       TEXT NOT NULL,      -- reference only; NEVER passed to generation
  created_at     TEXT NOT NULL
);

CREATE TABLE review_gaps (
  id                  INTEGER PRIMARY KEY,
  niche_id            INTEGER NOT NULL REFERENCES niches(id),
  gap                 TEXT NOT NULL,
  count               INTEGER NOT NULL,
  example_quotes_json TEXT NOT NULL,
  ts                  TEXT NOT NULL
);

CREATE TABLE lexicon (
  id                INTEGER PRIMARY KEY,
  persona_id        INTEGER NOT NULL REFERENCES personas(id),
  phrase            TEXT NOT NULL,
  meaning           TEXT,
  source_type       TEXT NOT NULL,
  compliance_status TEXT NOT NULL DEFAULT 'unchecked', -- unchecked|clear|blocked
  UNIQUE (persona_id, phrase)
);

CREATE TABLE scores (
  id              INTEGER PRIMARY KEY,
  niche_id        INTEGER NOT NULL REFERENCES niches(id),
  ts              TEXT NOT NULL,
  model_version   TEXT NOT NULL,
  score           REAL NOT NULL,
  components_json TEXT NOT NULL,     -- every component + the features used
  feature_row_ids TEXT NOT NULL      -- JSON array of niche_features ids (for back-tests)
);

CREATE TABLE hypotheses (
  id              INTEGER PRIMARY KEY,
  niche_id        INTEGER NOT NULL REFERENCES niches(id),
  persona_id      INTEGER REFERENCES personas(id),
  event_id        INTEGER REFERENCES events(id),
  parent_id       INTEGER REFERENCES hypotheses(id),   -- set by design fan-out
  product_type    TEXT NOT NULL,   -- digital_bundle|kdp|pod_shirt|pod_mug|...|bulk
  art_style_id    TEXT,
  mockup_style_id TEXT,
  price           REAL NOT NULL,
  cost_estimate   REAL NOT NULL,
  personalized    INTEGER NOT NULL DEFAULT 0,
  bulk_tier       TEXT,
  score_id        INTEGER REFERENCES scores(id),
  status          TEXT NOT NULL DEFAULT 'proposed',
  -- proposed|blocked|approved_build|built|qa_failed|awaiting_spotcheck|
  -- approved_publish|published|measuring|winner|killed
  created_at      TEXT NOT NULL
);

CREATE TABLE assets (
  id               INTEGER PRIMARY KEY,
  hypothesis_id    INTEGER NOT NULL REFERENCES hypotheses(id),
  kind             TEXT NOT NULL,   -- page|cover|design|mockup|bundle_pdf|pin|thumbnail
  path             TEXT NOT NULL,
  provider         TEXT,
  provider_license TEXT,
  prompt           TEXT,
  cost_usd         REAL NOT NULL DEFAULT 0,
  phash            TEXT,
  qa_status        TEXT NOT NULL DEFAULT 'pending', -- pending|pass|fail
  qa_detail        TEXT,
  status           TEXT NOT NULL DEFAULT 'active',
  created_at       TEXT NOT NULL
);
CREATE INDEX ix_assets_phash ON assets(phash);

CREATE TABLE listings (
  id               INTEGER PRIMARY KEY,
  hypothesis_id    INTEGER NOT NULL REFERENCES hypotheses(id),
  storefront       TEXT NOT NULL,   -- etsy|printify|kdp|merch|pinterest|shopify
  owner_system     TEXT NOT NULL,   -- which system owns the listing record
  idempotency_key  TEXT NOT NULL UNIQUE,
  external_id      TEXT,
  url              TEXT,
  title            TEXT NOT NULL,
  description      TEXT,
  tags_json        TEXT NOT NULL,
  keyword_set_json TEXT NOT NULL,   -- the demand data the keywords came from
  ai_disclosure    TEXT NOT NULL,
  auto_renew       INTEGER NOT NULL DEFAULT 1,
  published_at     TEXT,
  status           TEXT NOT NULL DEFAULT 'draft'  -- draft|live|inactive|killed
);

-- Outcomes are CUMULATIVE snapshots (totals as of ts). The learning layer
-- computes deltas. Never mix cumulative and per-period numbers in this table.
CREATE TABLE outcomes (
  id         INTEGER PRIMARY KEY,
  listing_id INTEGER NOT NULL REFERENCES listings(id),
  ts         TEXT NOT NULL,
  views      INTEGER, favorites INTEGER, clicks INTEGER,
  orders     INTEGER, units INTEGER,
  revenue    REAL, refunds REAL, rating REAL,
  source     TEXT NOT NULL,
  raw_json   TEXT NOT NULL
);
CREATE INDEX ix_outcomes_listing_ts ON outcomes(listing_id, ts);

-- Orders that need work from us: personalized items and bulk/team orders.
-- Holds customer-supplied text, so: minimum data, never committed to git,
-- purged (text replaced with '[purged]') after retention_days in settings.yaml.
CREATE TABLE fulfillments (
  id                 INTEGER PRIMARY KEY,
  listing_id         INTEGER NOT NULL REFERENCES listings(id),
  external_order_id  TEXT NOT NULL UNIQUE,
  received_at        TEXT NOT NULL,
  personalization    TEXT,            -- customer text / name list (PII-light)
  compliance_status  TEXT NOT NULL DEFAULT 'unchecked', -- unchecked|clear|blocked
  output_asset_id    INTEGER REFERENCES assets(id),
  routed_to          TEXT,            -- printify|etsy_digital|manual
  status             TEXT NOT NULL DEFAULT 'new',
  -- new|rendered|needs_review|approved|sent|delivered|problem
  due_by             TEXT NOT NULL,   -- from listing processing time
  purged_at          TEXT
);

CREATE TABLE samples (
  id            INTEGER PRIMARY KEY,
  hypothesis_id INTEGER NOT NULL REFERENCES hypotheses(id),
  ordered_at    TEXT, received_at TEXT,
  quality_notes TEXT,
  verdict       TEXT                -- pass|fix|fail
);

CREATE TABLE pins (
  id              INTEGER PRIMARY KEY,
  listing_id      INTEGER NOT NULL REFERENCES listings(id),
  board           TEXT NOT NULL,
  image_asset_id  INTEGER REFERENCES assets(id),
  external_id     TEXT,
  published_at    TEXT,
  impressions     INTEGER, saves INTEGER, outbound_clicks INTEGER,
  status          TEXT NOT NULL DEFAULT 'draft'
);

CREATE TABLE decisions (
  id            INTEGER PRIMARY KEY,
  ts            TEXT NOT NULL,
  hypothesis_id INTEGER REFERENCES hypotheses(id),
  action        TEXT NOT NULL,
  -- approve_build|approve_publish|spotcheck_pass|spotcheck_fail|kill|
  -- override_compliance|commit_persona|refit_weights|spend_override
  reason        TEXT NOT NULL,
  model_version TEXT,
  actor         TEXT NOT NULL       -- 'human' or 'system'
);

CREATE TABLE compliance_flags (
  id                      INTEGER PRIMARY KEY,
  hypothesis_id           INTEGER REFERENCES hypotheses(id),
  lexicon_id              INTEGER REFERENCES lexicon(id),
  flag_type               TEXT NOT NULL,  -- blocklist|fuzzy|trademark|ocr|policy
  term                    TEXT NOT NULL,
  matched                 TEXT,
  source_url              TEXT,
  severity                TEXT NOT NULL,  -- low|medium|high|critical
  created_at              TEXT NOT NULL,
  resolved_by_decision_id INTEGER REFERENCES decisions(id)
);

CREATE TABLE spend (
  id         INTEGER PRIMARY KEY,
  ts         TEXT NOT NULL,
  category   TEXT NOT NULL,   -- image_gen|llm|api|listing_fee|renewal|sample|other
  amount_usd REAL NOT NULL,
  ref        TEXT,
  run_id     TEXT REFERENCES runs(run_id)
);

CREATE TABLE model_versions (
  version       TEXT PRIMARY KEY,
  created_at    TEXT NOT NULL,
  weights_json  TEXT NOT NULL,
  n_matured     INTEGER NOT NULL,
  target        TEXT NOT NULL,    -- early_signal|revenue
  calibration   REAL,
  notes         TEXT
);
```

---

## 3. Adapter interfaces (signatures only)

```python
# --- shared records ---------------------------------------------------------
@dataclass(frozen=True)
class SignalRecord:
    seed_term: str
    source: str
    fetched_at: datetime
    features: dict[str, float | int | str | None]
    raw: dict[str, Any]

@dataclass(frozen=True)
class ScoreResult:
    score: float
    components: dict[str, float]
    model_version: str
    blocked_reason: str | None

@dataclass(frozen=True)
class Flag:
    flag_type: str; term: str; matched: str; severity: Severity; source_url: str | None

@dataclass(frozen=True)
class GeneratedImage:
    path: Path; cost_usd: float; provider: str; license: str; prompt: str

@dataclass(frozen=True)
class QAResult:
    passed: bool; checks: dict[str, bool]; detail: dict[str, str]

@dataclass(frozen=True)
class ListingDraft:
    title: str; description: str; tags: list[str]; backend_keywords: list[str]
    keyword_set: list[KeywordEvidence]; ai_disclosure: str; storefront: str

@dataclass(frozen=True)
class PublishResult:
    external_id: str | None; url: str | None; status: str; idempotency_key: str

@dataclass(frozen=True)
class OutcomeRecord:
    external_id: str; ts: datetime; views: int | None; favorites: int | None
    clicks: int | None; orders: int | None; units: int | None
    revenue: float | None; refunds: float | None; rating: float | None
    raw: dict[str, Any]

# --- L1 sensing ---------------------------------------------------------------
class SignalSource(Protocol):
    name: str
    max_age: timedelta
    enabled: bool
    def fetch(self, terms: Sequence[str], run_id: str) -> list[SignalRecord]: ...

class CsvImporter(Protocol):
    def detect_format(self, path: Path) -> str: ...
    def load(self, path: Path, run_id: str) -> list[SignalRecord]: ...

# --- L1.5–L1.9 intel ----------------------------------------------------------
class PatternExtractor(Protocol):
    def extract(self, winner: dict[str, Any]) -> WinnerPattern: ...

class ReviewGapMiner(Protocol):
    def mine(self, niche_id: int, reviews: Sequence[str]) -> list[ReviewGap]: ...

class LexiconBuilder(Protocol):
    def build(self, persona_id: int, texts: Sequence[SourcedText]) -> list[LexiconEntry]: ...

def compute_gaps(features: NicheFeatures, cross: Mapping[str, float]) -> tuple[float, float]: ...

# --- L1.7 calendar ------------------------------------------------------------
def resolve_dates(event: Event, year: int) -> tuple[date, date]: ...
def lead_window(event: Event, year: int) -> tuple[date, date]: ...
def events_in_window(today: date, horizon_days: int) -> list[EventWindow]: ...

# --- L2 scoring ---------------------------------------------------------------
def score(features: NicheFeatures, ctx: ScoringContext, weights: Weights) -> ScoreResult: ...
def allocate(candidates: Sequence[Candidate], hours: float, cfg: AllocConfig,
             today: date) -> WeeklyPlan: ...
def propose_commitments(personas: Sequence[PersonaStats], cfg: CommitConfig
                        ) -> list[CommitProposal]: ...

# --- L4 compliance ------------------------------------------------------------
class ComplianceCheck(Protocol):
    name: str
    def check(self, texts: Sequence[str]) -> list[Flag]: ...

class ComplianceGate(Protocol):
    def evaluate(self, hypothesis_id: int, texts: Sequence[str],
                 images: Sequence[Path]) -> GateResult: ...   # blocked if any >= high

# --- L3 production ------------------------------------------------------------
class ImageProvider(Protocol):
    name: str
    license: str
    def estimate_cost(self, params: GenParams) -> float: ...
    def generate(self, prompt: str, params: GenParams, out: Path) -> GeneratedImage: ...

class LLMProvider(Protocol):
    name: str
    def complete(self, system: str, prompt: str, *, max_tokens: int,
                 json_schema: dict | None = None) -> LLMResult: ...

class ProductAdapter(Protocol):
    product_type: str
    def plan_cost(self, hyp: Hypothesis) -> float: ...
    def build(self, hyp: Hypothesis, provider: ImageProvider) -> list[Asset]: ...
    def qa(self, assets: Sequence[Asset]) -> QAResult: ...

def render_prompt(template_id: str, style_id: str, slots: Mapping[str, str]) -> str: ...
def lint_template(template: str) -> list[LintError]: ...

# --- L5 listing ---------------------------------------------------------------
class ListingWriter(Protocol):
    def write(self, hyp: Hypothesis, keywords: Sequence[KeywordEvidence],
              lexicon: Sequence[LexiconEntry], storefront: str) -> ListingDraft: ...

# --- L6 publishing ------------------------------------------------------------
class Publisher(Protocol):
    storefront: str
    automated: bool                         # False for kdp/merch
    def publish(self, draft: ListingDraft, assets: Sequence[Asset],
                idempotency_key: str) -> PublishResult: ...
    def deactivate(self, external_id: str) -> None: ...
    def set_auto_renew(self, external_id: str, on: bool) -> None: ...

class OutcomeSource(Protocol):
    storefront: str
    def fetch_outcomes(self, external_ids: Sequence[str], since: datetime
                       ) -> list[OutcomeRecord]: ...

def build_kdp_package(hyp: Hypothesis, out_dir: Path) -> PackageManifest: ...

# --- L7 learning --------------------------------------------------------------
def matured(hyps: Sequence[Hypothesis], today: date, window_days: int) -> list[Hypothesis]: ...
def choose_target(n_matured_by_type: Mapping[str, int], cfg: LearnConfig) -> Target: ...
def refit(dataset: TrainingSet, current: Weights, cfg: LearnConfig) -> RefitResult: ...
def calibration(scores: Sequence[float], outcomes: Sequence[float]) -> CalibrationReport: ...
def strategy_audit(db: Repo) -> list[AuditFinding]: ...

# --- guards -------------------------------------------------------------------
def require_approval(hypothesis_id: int, action: str) -> None: ...    # raises if absent
def charge(category: str, amount_usd: float, ref: str) -> None: ...   # raises over ceiling
```

---

## 4. Proposed `config/scoring.yaml`

```yaml
model_version: "v0.1-prior"     # hand-set prior; L7 replaces this with fitted versions

threshold:
  min_score: 0.15               # below this: no art is generated
  min_margin_pct: 0.25          # below this: blocked before scoring

exponents:
  a_demand: 1.0
  b_competition: 1.5
  c_margin: 0.5
bonuses:
  g_gap: 0.5                    # up to 1.5x
  t_timing: 0.5                 # up to 1.5x

demand:                         # -> 0..1
  w_demand_proxy: 0.7
  w_trend_slope: 0.3
  demand_proxy_saturation: 1000 # log-scaled; tune after your first CSVs
competition:                    # -> 0..1
  w_listing_count: 0.4
  listing_count_saturation: 50000
  w_median_reviews: 0.3
  median_reviews_saturation: 2000
  w_top10_share: 0.3
gap:
  w_gap_ratio: 0.5
  w_cross_platform: 0.3
  w_review_gaps: 0.2
timing:
  outside_window_half_life_days: 30
risk:
  # seasonality_mismatch = 1.0 when the niche's demand peak is closer than
  # min_days_before_peak (too late to get indexed), scaling down to 0 at
  # lead_days. The timing BONUS can't penalize, so this is what catches
  # "too late" niches.
  min_days_before_peak: 30
  w_seasonality_mismatch: 0.6
  w_staleness: 0.4
  cap: 0.9

fees:                           # used in margin; verify against current platform pricing
  etsy_listing: 0.20
  etsy_transaction_pct: 0.065
  etsy_processing_pct: 0.03
  etsy_processing_fixed: 0.25
```

**Reasoning for the defaults:**
- **Competition b = 1.5 vs demand a = 1.0.** A new shop with no reviews can't
  outrank incumbents with thousands of reviews, however big the demand. So we
  punish competition harder than we reward demand. That pushes us toward long
  tails, which is the strategy.
- **Margin c = 0.5.** POD margins cluster in a narrow band, and rewarding high
  margin too strongly biases toward high prices, which hurt conversion. A
  square-root exponent still kills thin margins without over-rewarding fat ones.
- **Gap and timing are capped bonuses (up to 1.5x each)** instead of exponents.
  They should lift good niches, not rescue bad ones. A hot event can't save a
  niche with no demand.
- **Log scaling with saturation constants:** 50k vs 500k listings is "saturated"
  either way. The constants are guesses until your first CSV imports; M3 prints
  their distribution so we can set them from real data.
- **Fees** are listed so you can update them; I'll ask you to confirm current
  Etsy pricing rather than trust these numbers.

**Six test fixtures (M3):**
Winners: "retirement gift 911 dispatcher" (low competition, occasion, bulk);
"NICU nurse week gift personalized" (in lead window, gap); "beekeeper
inspection logbook" (KDP long tail, low reviews in top 10).
Traps: "funny cat shirt" (saturated); "christmas coloring book" bought 10 days
before Christmas (timing); a $4.99 mug (negative margin, blocked).

---

## 5. Three biggest risks and how the design handles them

**Risk 1: The learning loop has too little data and learns noise.**
Narrow niches sell slowly, and Etsy takes weeks to index listings.
Mitigations: publishing moved up to M5 so listings start aging early;
a 21–30 day measurement window before any judgment; learning from early
signals (views, favorites, CTR) until 50+ matured outcomes per product type;
pooled learning on presentation and pricing across all listings; shrinkage on
weight updates; an honest "insufficient data" state; and a calibration check
that flags the model loudly when it's broken.

**Risk 2: Losing the shop (trademarks, spam detection, ToS).**
One bad listing or burst can suspend the account, and that loses everything.
Mitigations: the compliance gate fails closed and runs before anything is
listed or published, including OCR on images; flags are never auto-cleared;
every publish and spend needs an approval row; per-platform publishing caps;
required AI-disclosure fields; no unofficial endpoints, no KDP/Merch
automation, no competitor assets in prompts (enforced by a lint); human
spot-checks of each batch.

**Risk 3: External data and APIs aren't what we assume.**
Etsy API access needs app approval and has usage terms, Etsy doesn't publish
search volume, Google Trends breaks, and USPTO has no clean search API.
Mitigations: CSV import is the first-class source from day one, so the system
works with no live API at all; every source sits behind one adapter interface
and ships disabled until you confirm its ToS; a max data age per source plus
fetch logs; raw payloads stored so features can be re-derived; and a "stop and
ask" rule wherever something can't be verified.

**Risk 4: Losing the data (the moat itself).**
This cloud container is wiped when the session ends, and `data/` is gitignored.
If `mm.db` lives only here, every score, outcome, and decision disappears.
Mitigations: run the machine on **your own computer** (or a small always-on
server), not in a temporary cloud session; `mm backup` writes a dated,
compressed DB snapshot, with customer text purged, to a backup folder you
choose (e.g. a synced Drive/iCloud folder); `mm doctor` warns if the last
backup is more than 7 days old.

(Also covered: runaway costs. Every paid action goes through `cost.charge()`
against the monthly ceiling, which includes listing fees and renewals.)

---

## 6. First 3 personas + events to test (as of Dec 14, 2026)

Christmas is too late. Valentine's Day is tight (demand starts rising in early
January), but **digital downloads** can go live within days, so it's worth one
small, fast test. The real targets are **spring profession weeks**, whose
60–90 day lead windows open right now:

| # | Persona | Event(s) | Event date | List by | Why |
|---|---|---|---|---|---|
| 1 | **Emergency dispatchers / 911 telecommunicators** | National Public Safety Telecommunicators Week | Apr 11–17, 2027 | mid-Jan to early Feb | Strong identity, far less competition than nurses or teachers, and center managers buy in **bulk** for whole shifts. Also: retirement and holidays. |
| 2 | **Specialty nurses** (start with NICU, L&D, ER, night shift; not "nurses" broadly) | Nurses Week; nursing graduation/pinning season | May 6–12, 2027; May–June | late Jan to Feb | Huge, repeat-buying group. "Nurse" is saturated, but specialty + personalized + **unit bulk orders** is not. Graduation is a second big occasion. |
| 3 | **Teachers, starting with specific roles** (special-ed, paraprofessionals, school counselors) | Valentine's classroom printables (fast test); Teacher Appreciation Week; end of school year | Feb 14; week of May 3, 2027; late May–June | Valentine's ASAP; TAW by mid-Feb | Teachers are among Etsy's biggest **digital-download** buyers, which fits M4 (digital first). PTAs and principals buy in bulk. |

Bonus watchlist (lower priority): Mother's Day (May 9, 2027), graduation
generally, and Administrative Professionals Day (Apr 21, 2027).

The milestone timeline matters here: for dispatchers and nurses to land in
their windows, we need M5 (publishing) working by roughly **late January**.
Until then, M4 output can be uploaded by hand.

---

## 7. Milestones (unchanged from the prompt, reordered as agreed)

M0 skeleton/doctor **+ `mm backup`** → M1 CSV ingest + calendar → M2 compliance →
M3 scoring + allocator → M4 digital downloads + personalization + QA →
M5 listing writer + Etsy/Printify publishing **+ fulfillment queue**
(`mm orders`: pull personalized/bulk orders, compliance-check customer text,
render, approve, send) → M6 live sources + intel + fan-out + bulk + outcomes
**(with a manual CSV/entry fallback for any stats the Etsy API doesn't expose)** →
M7 learning loop + report → M8 Pinterest + lexicon + persona commitment +
samples → M9 KDP/Merch packaging.

**Rule:** no personalized or bulk listing goes live until the M5 fulfillment
queue works. Selling a personalized item we can't fulfill on time damages
the shop's ratings, and ratings are the moat.

**Timeline reality:** M0–M5 by late January is about 6 weeks. If it slips, don't
wait for the machine: list the first products by hand (see section 9).

---

## 8. What I need from you before M0

1. **Approve the plan**, or tell me what to change.
2. **Approve dependencies:** PyYAML, Pillow (+ pytest, pytest-cov for tests).
3. **A GitHub repository.** Code in this session's container is deleted when
   the session ends. Create an empty repo (e.g. `merchant-machine`) and tell me
   its name, and I'll push to it after each milestone.
4. **Accounts:** an Etsy shop and a Printify account in your own name.
   Open the Etsy shop **now**, not at M5 (see section 9).
5. **Apply for Etsy API access now.** Etsy reviews app requests and it can
   take weeks. Register an app at etsy.com/developers. This is the most likely
   thing to block M5.
6. **Decide where the machine runs:** your own computer (recommended) or a
   small server. A temporary cloud session will lose the database.

---

## 8b. Earned autonomy (approvals shrink as trust is earned)

Approvals are tiered in `config/settings.yaml` and logged in `decisions`
(actor = `system` when auto-approved).

| Tier | Starts | Actions | Graduates when |
|---|---|---|---|
| 0: always human | forever | compliance overrides, raising the spend ceiling, entering a new persona, deleting/killing a winner | never |
| 1: supervised | day 1 | everything else needs `mm approve` (batch approve allowed) | see below |
| 2: autonomous | after graduation | new designs in proven niches, repricing within ±15%, renewals, pins, fan-out to new products for winners, routine fulfillment | – |

**Graduation rule (per action type):** 4+ weeks in tier 1, 25+ approvals with
≥ 95% approved unchanged, zero compliance incidents, zero spot-check failures in
the last 2 weeks. **Demotion is automatic:** any compliance flag, customer
complaint about content, or spot-check failure sends that action type back to
tier 1. Spot-checks continue at 10% even in tier 2.

`mm autonomy` shows each action type's tier and progress toward graduating.

---

## 9. Do these by hand this week (don't wait for code)

The machine needs weeks to build; the calendar won't wait. In parallel:

1. **Open the Etsy shop** and fill in the About page, policies, and processing
   times. If you use Printify, list it as a **production partner** (Etsy
   requires this for print-on-demand).
2. ✅ **Valentine's printables: done** (`handmade/valentines/`: 3 products,
   listing copy in `handmade/SETUP_KIT.md`). Upload them by ~Dec 28.
3. ✅ **Tracking:** none needed by hand. Before the API is connected there's
   no data to track; after it is, the machine pulls stats itself.
4. ✅ **Blocklist: started** (`handmade/blocklist_starter.txt`, 90+ terms).

---

## 10. Things to verify (don't trust the plan on these)

- Etsy API v3: which listing stats (views, favorites, traffic sources) it
  actually exposes. Anything it doesn't goes through the manual fallback.
- Etsy's current fees and its rules on AI disclosure and production partners.
- Printify's personalization support for Etsy orders, which decides whether
  personalized POD fulfillment can be automated or needs manual steps.
- Event dates for 2027 (dispatcher week, Teacher Appreciation Week) against
  official sources before building listings around them.
- Each image provider's commercial-use license.

---

## 11. Multi-platform rollout (Amazon, Walmart, and the rest)

Every platform is one `Publisher` adapter (section 3), so adding a platform
never touches the core. The order is set by **who will accept a brand-new
seller** and **what each platform allows us to sell**, not by preference.

| Platform | What we sell there | Official API? | New-seller reality | When |
|---|---|---|---|---|
| **Etsy** | Digital downloads + POD via Printify | Yes (Open API v3) | Accepts anyone | Now |
| **Amazon KDP** | Print activity books, puzzle books, logbooks, journals | **No**: machine builds the package, you click upload | Accepts anyone, free | Now (M9 moved up: see below) |
| **Amazon Merch on Demand** | Shirts, hoodies, mugs, phone cases | **No**: package + click upload | Invite/waitlist: **apply now** | When accepted |
| **Amazon Seller Central** | POD products via a POD partner integration | Yes (SP-API) | Open, but $39.99/mo Pro plan + ID verification | After Etsy shows winners |
| **Walmart Marketplace** | POD products via a POD partner integration | Yes (Walmart Marketplace API) | Application; often wants prior marketplace sales history | After 2–3 months of Etsy/Amazon sales |
| **eBay** | POD via Printify integration | Yes | Accepts anyone | With Etsy POD |
| **TikTok Shop** | POD via Printify integration | Yes | Application | After winners exist |
| **Redbubble / TeePublic / Zazzle** | Same designs, zero extra work | Mostly no: bulk upload packages | Accept anyone | Fan-out from winners |
| **Shopify (own store)** | Committed personas, email list | Yes | Yours | M8+ |
| **Pinterest** | Traffic, not sales | Yes (v5) | Accepts anyone | M8 |

**Key constraints:**
- **Digital downloads only sell on Etsy** (and own store). Amazon and Walmart
  don't sell printables. For Amazon, the same content becomes **KDP print
  books** (e.g. the Valentine word searches + bingo become a printed activity
  book).
- **Walmart and Amazon Seller Central reward sales history.** Applying with an
  Etsy track record (orders, ratings) materially improves acceptance odds.
  This is a reason to start Etsy now, not a reason to skip Walmart.
- **Cross-platform inventory sync:** POD and digital have no inventory, but
  prices and listing status must stay consistent. One hypothesis maps to N
  listings (one per platform); outcomes are tracked per platform so the
  learning loop knows *where* each design sells.
- **Verify before building each adapter:** which POD partner (Printify,
  Printful, others) currently integrates with Amazon and Walmart, the current
  seller fees, and each platform's rules on AI-generated designs.

**Revised milestone additions:**
- **M4b (with M4):** KDP package builder for activity/puzzle books (moved up
  from M9), because KDP accepts new sellers today and is our Amazon entry.
- **M6b:** eBay + Redbubble/TeePublic/Zazzle fan-out packages.
- **M10:** Amazon Seller Central adapter (SP-API) + Merch packages.
- **M11:** Walmart Marketplace adapter.
- **M12:** TikTok Shop adapter.

**Apply now (you, ~10 min each, free):** Amazon Merch on Demand waitlist,
Amazon KDP account. Walmart after we have sales history.
