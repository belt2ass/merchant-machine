-- 0001_init: initial schema (see PLAN.md section 2)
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
