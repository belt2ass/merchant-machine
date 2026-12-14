# MISSION
Build "Merchant Machine": a local-first Python repo that runs a PORTFOLIO of
print-on-demand and digital-product storefronts. The unit of work is a
*hypothesis* (persona + occasion + product + price + art style + presentation).
The system's job is to run many cheap hypotheses, measure them, and put more
effort into the winners. Over time it narrows the portfolio into a small number
of deep, persona-owned brands.

# THE STRATEGY: WHY WE WIN (read this first)
Most sellers in this space run anonymous listing farms. They spray generic
AI designs across broad niches, copy whatever is trending, and compete on
volume. Marketplaces are flooding with that output and are starting to
penalize it. We do the opposite. These six advantages compound, and they are
hard to copy because each takes time, data, or care that farm sellers won't
spend:

1. PERSONA DEPTH, NOT NICHE BREADTH
   Explore broadly at first, then COMMIT. When a persona (e.g. "night-shift
   NICU nurse", "911 dispatcher", "backyard beekeeper") shows signal, build the
   best store on the internet for that person, covering every occasion in
   their year: their profession week, graduation, retirement, holidays,
   birthdays, inside jokes. One buyer becomes many purchases. A farm seller has
   one listing for that persona; we have the whole catalog.

2. AUTHENTICITY ENGINE
   Generic AI products feel generic. For each committed persona, build a
   lexicon from public community language (real slang, inside jokes, pain
   points, rituals) and from review text. Designs and copy are written in that
   language. Insiders recognize it instantly; outsiders can't fake it.
   Original phrasing only, and every phrase still goes through the
   compliance gate.

3. PERSONALIZATION + BULK/TEAM ORDERS
   Personalized items (names, dates, unit names, breeds, years) sell at higher
   prices and are tedious for farm sellers to make; our pipeline makes the
   variants automatically. We also target the BULK buyer most sellers ignore:
   the charge nurse buying 25 mugs for Nurses Week, the principal buying for
   staff, the office manager buying for a team. Team listings with name-list
   upload and tiered pricing. One bulk order is worth 20 normal ones.

4. QUALITY AS A MOAT
   Etsy and Amazon rank on conversion and customer experience. We optimize
   for conversion rate, review rating, and repeat purchase, not listing count:
   - human spot-check of every batch before publishing
   - physical sample orders of every winning design before scaling it
   - real product photos for winners, replacing mockups
   - fast, warm customer-service drafts
   High ratings raise our ranking, which raises sales, which brings more ratings.

5. BE EARLY (SEASONAL LEAD TIME)
   We list 60–90 days before each event's demand onset, so listings are
   indexed and have early sales when competitors arrive. The calendar includes
   profession/awareness weeks that most sellers never think about.

6. FREE, COMPOUNDING TRAFFIC WE PARTLY OWN
   No paid ads. Pinterest is a visual search engine whose pins keep sending
   traffic for months, and most Etsy sellers neglect it. Every winning design
   gets a set of pins. Later, a Shopify store per committed brand collects
   email subscribers WITH CONSENT (Etsy does not allow marketing to its
   buyers), so repeat sales stop depending on a marketplace algorithm.

Plus the closed learning loop below, which pools presentation and pricing data
across ALL listings so it starts learning in weeks, not months.

Honesty clause: none of this guarantees results. These advantages are the
reasons we should beat the average seller over 6–12 months. If the data says an
advantage isn't working, the weekly report must say so.

# THE THESIS (THE LOOP)
The commodity version is a linear pipeline: niche -> art -> listing -> publish.
Anyone can rebuild that in a weekend. Ours is a CLOSED LEARNING LOOP:

  sense demand -> score -> produce cheaply -> publish -> measure real outcomes
        ^                                                      |
        +---------- re-weight the scoring model <--------------+

Every architectural decision must serve at least one of:
  (A) The system gets measurably better at picking winners because of data
      only we have.
  (B) Near-zero marginal cost per test, and losers are killed fast (but not
      before they've had a fair measurement window).
  (C) It deepens one of the six strategic advantages above.
If a feature serves none of these, don't build it, and tell me why you skipped it.

# NON-GOALS
- Not a SaaS. Not multi-user. No auth. No web UI; text reports only.
- No scraping that violates any platform's ToS. Unofficial endpoints are not
  used; any source whose ToS I haven't confirmed ships DISABLED.
- One account per platform, created and owned by me. The system never
  creates accounts.
- No upload bots for KDP or Amazon Merch. Those are "prepare a package + human
  clicks upload."
- Never copy competitor assets. Competitor data is used to extract PATTERNS
  (who buys, what angle, what format, what's missing), never images, titles,
  or text.
- No fake reviews, fake orders, or review solicitation that breaks platform rules.
- No image model baked in. Use a pluggable provider interface.
- Don't build coloring-book-specific logic first. Build the spine.

# OPERATING PRINCIPLES
1. Research before generation. Never generate art for a hypothesis that hasn't
   passed the score threshold AND the compliance gate.
2. Every hypothesis has a recorded score, stored with the features that
   produced it, so it can be back-tested.
3. A human approves every irreversible, spending, or ToS-risky action. The
   machine drafts; I approve. Approval is one CLI command.
4. Cheap tests, fair measurement, fast kills. Small default batch size.
   Winners get scaled; scaling means more occasions and products for the
   same persona.
5. Fail closed on compliance. A false positive costs one niche. A false
   negative can cost the account.
6. Quality beats volume. If cutting a QA step would raise output but lower
   conversion or ratings, don't cut it.
7. Disclose AI use wherever a platform requires it (KDP and Etsy both do).

# ARCHITECTURE: build these layers (see BUILD ORDER for sequence)

L0. DATA SPINE
Single SQLite file at ./data/mm.db, schema in migrations/, accessed only
through a thin repository layer (no raw SQL outside it). Core tables:
  personas(id, name, description, status, committed_at)
  niches(id, persona_id, seed_term, parent_term, source, first_seen, status)
  niche_features(niche_id, ts, demand_proxy, competition_index, listing_count,
                 median_price, review_velocity, seasonality_peak, trend_slope,
                 gap_ratio, cross_platform_gap, est_monthly_revenue, source,
                 raw_json)
  events(id, name, date_rule, category, demand_onset_offset_days,
         lead_days, source)
  winner_patterns(id, niche_id, source, buyer_persona, angle, format,
                  price_point, personalized, style_tags, longevity_days,
                  gap_notes, raw_json)
  review_gaps(id, niche_id, gap, count, example_quotes_json, ts)
  lexicon(id, persona_id, phrase, meaning, source_type, compliance_status)
  scores(niche_id, ts, model_version, score, components_json)
  hypotheses(id, niche_id, persona_id, event_id, product_type, art_style_id,
             mockup_style_id, price, cost_estimate, personalized, bulk_tier,
             status, created_at)
  assets(id, hypothesis_id, kind, path, provider, provider_license, prompt,
         cost_usd, phash, qa_status)
  listings(id, hypothesis_id, storefront, owner_system, external_id, url,
           title, tags_json, keyword_set_json, ai_disclosure, auto_renew,
           published_at, status)
  outcomes(listing_id, ts, views, favorites, clicks, orders, units, revenue,
           refunds, rating, source)
  samples(id, hypothesis_id, ordered_at, received_at, quality_notes, verdict)
  pins(id, listing_id, board, image_asset_id, published_at, impressions,
       saves, outbound_clicks)
  decisions(id, ts, hypothesis_id, action, reason, model_version, actor)
  compliance_flags(id, hypothesis_id, flag_type, term, source_url, severity,
                   resolved_by_decision_id)
  spend(id, ts, category, amount_usd, ref)
Store every raw API payload/import in raw_json so features can be re-derived
later without re-fetching. Never delete rows; soft-delete with status.

L1. DEMAND SENSING
Adapters behind one interface that returns normalized signal records. Every
fetch is logged with timestamp + source; each source has a max data age, so
stale data is never silently used.
  - Manual CSV import (day one): eRank, Everbee, Helium 10, Amazon BSR,
    Redbubble, anything I export.
  - Etsy Open API v3: listings, review counts, review recency, review text.
    Rate-limit backoff + local cache. Confirm Etsy API terms allow this use
    before enabling; stop and ask me.
  - Google Trends: no official API, and the library breaks often. Optional,
    isolated, and the system runs fine without it.
NOTE: Etsy does not publish search volume. Call the demand feature
`demand_proxy` and build it from listing velocity, review velocity,
favorites, trends, and CSV estimates. Don't present it as true search volume.

L1.5 MARKET INTELLIGENCE (patterns, never assets)
  - Meta Ad Library + TikTok Creative Center (manual export first). Key signal:
    ad longevity in days (long-running ads are likely profitable), not ad count.
  - For each winner, an LLM extracts a winner_patterns record: buyer, angle,
    format, price point, personalization, gaps.
  - LINT RULE: generation prompts may reference only style_library entries,
    lexicon entries, and pattern fields. Any competitor image, title, or text
    reaching a prompt fails the build.

L1.6 REVIEW GAP MINER
Pull 1–3 star reviews for the top ~20 listings per niche. An LLM clusters
complaints into named gaps with counts -> review_gaps. Gaps become explicit
specs for new hypotheses ("bigger print", "add names", "more pages").

L1.7 SEASONAL CALENDAR
Seed events with US holidays plus profession/awareness weeks (Nurses Week,
Teacher Appreciation Week, Dispatcher Week, graduation season, etc.). Use
historical Trends data, when available, to find each event's demand ONSET
(not just peak), and set lead_days so listings publish 60–90 days before onset.
The allocator must reserve budget for events entering their lead window.

L1.8 GAP SCANNER
For long-tail candidate terms (from CSV exports, review gaps, lexicon), compute
gap_ratio = demand_proxy / etsy_listing_count, plus cross_platform_gap (sells
on Amazon/Redbubble but sparse on Etsy, or the reverse).

L1.9 AUTHENTICITY ENGINE
For committed personas only: build the lexicon from public community text
(review text, manual imports, and any community source whose API terms I've
confirmed). Store phrase + meaning + source. Every phrase goes through L4
compliance before use. Copy and design text for that persona must draw from
the lexicon.

L2. SCORING + PORTFOLIO ALLOCATION
Scoring is a pure, versioned function in scoring.py. All weights live in
config/scoring.yaml.
  demand      = normalized demand_proxy + trend_slope           (0..1)
  competition = f(listing_count, median_review_count,
                  top-10 review dominance)                      (0..1)
  margin      = clamp((price - platform_fees - cogs) / price, 0, 1)
  gap_bonus   = f(gap_ratio, cross_platform_gap, review_gaps)   (0..1)
  timing      = 1 if inside an event lead window, decays outside (0..1)
  risk        = seasonality_mismatch + data_staleness           (0..1)
  score = demand^a * (1-competition)^b * margin^c
          * (1 + g*gap_bonus) * (1 + t*timing) * (1 - risk)
Compliance is NOT in the score. It is a hard gate (L4), so it is never
counted twice. Hypotheses with zero or negative margin are blocked before
scoring. Log the component breakdown for every score.
Tests: synthetic fixtures for at least 6 hand-labeled cases (3 obvious winners,
3 obvious traps) must pass before moving on.
Allocation: given N design-hours this week, assign budget proportional to
score, with an exploration epsilon (default 15%) for untested niches, a
reserved slice for events in their lead window, and an exploit slice for
committed personas. Output the weekly plan as a table.
Persona commitment: when a persona's hypotheses beat the median on the early
signals (L7) across >= 3 distinct hypotheses, propose committing it. Committing
requires my approval.

L3. PRODUCTION
Product adapters, each exposing build(hypothesis) -> assets[]:
  (a) Etsy digital download (printable PDF/PNG bundle; screen + print sizes;
      no bleed)
  (b) KDP print interior + cover (trim, bleed, 24+ interior pages, 300 DPI)
  (c) POD physical design (shirt/mug/tote/sticker/poster) via Printify
  (d) Personalized variant generator: one template x N variants
  (e) Bulk/team listing: name-list upload spec + tiered pricing
These are separate product types with separate QA rules. Don't mix
digital-download and KDP specs.
- Image provider interface: generate(prompt, params) -> (file, cost_usd).
  At least 2 providers for A/B tests. Record each provider's commercial-use
  license on every asset; refuse providers whose license I haven't confirmed.
- Prompts are template-driven and anchored to a named style from the style
  library (line weight, fill density, palette, negatives). Default
  coloring/line-art negatives: no gray, no gradients, no text, no logos, no
  shading, white background, subject fills >70% of frame. Lint templates and
  fail the build on vague filler words ("beautiful", "8k", "masterpiece").
- Design fan-out: every approved design proposes hypotheses for every
  compatible product type.
- Thumbnail/mockup variants: every listing records mockup_style_id.
- Asset QA: file size, DPI, color mode, stray grayscale pixels (where
  relevant), perceptual-hash duplicate detection, and a thumbnail-legibility
  check (render at 300x300, contrast/edge heuristic).
- Human spot-check: before any batch publishes, I approve a random sample
  (default 20%, min 3 items) via one CLI command.

L4. COMPLIANCE GATE (hard blocker; runs before L5 and L6)
- Local blocklist that I can extend by hand: characters, franchises, sports
  teams, universities, brands, celebrities, song lyrics, known
  trademarked-phrase traps.
- Trademark screening: USPTO has no clean public search API since TESS was
  retired. The local list is the primary defense; live lookups are an extra,
  if a supported method exists. Stop and ask me before implementing one.
- Fuzzy matching catches plurals, spacing, leetspeak, and near-misses.
- Emits compliance_flags with severity. Severity >= high blocks the
  hypothesis. Flags are never auto-cleared; only my override, recorded in
  decisions, clears one.
- Also checks: lexicon phrases, listing text, tags, and any text inside images
  (OCR the rendered design).

L5. LISTING WRITER
Title, description, tags, and platform-specific fields (Etsy: 13 tags; KDP:
7 backend keyword slots). Keywords come from L1 demand data and the persona
lexicon, never invented. Every listing stores its keyword set for attribution.
Fills the AI-disclosure fields each platform requires.
Also drafts customer-service reply templates per product type (shipping,
personalization errors, bulk questions). I send them; the system doesn't.

L6. PUBLISHING
- Ownership rule: decide per product whether Printify or the Etsy adapter owns
  the listing (Printify pushes listings to Etsy itself). owner_system
  records it. Never both, so there are no duplicates and no double-counted
  outcomes.
- Etsy Open API v3: draft listings, images, inventory. Idempotency keys so a
  retry never double-posts.
- Printify API: product creation; order routing handled by Printify.
- Pinterest API v5: create pins for winning listings (multiple images per
  winner). Requires app approval; stop and ask me before implementing.
- KDP + Amazon Merch: no automation. Generate a complete upload package in
  ./out/{hypothesis_id}/upload/ (interior, cover, metadata sheet, keywords,
  AI-disclosure answers) plus a checklist.
- Per-platform publishing caps in config (KDP limits new titles per day; Etsy
  can treat sudden bursts as spam).
- Every publish requires `mm approve <hypothesis_id>` first.
- Killing a hypothesis turns off Etsy auto-renew (each renewal costs $0.20).

L7. LEARNING LOOP (the moat; do not stub)
Data will be sparse early. Design for that:
- Measurement window: no hypothesis is judged or killed before 21–30 days
  live (configurable), because Etsy takes weeks to index new listings.
- Staged targets: start by learning from early signals (views, favorites,
  click-through rate, pin saves). Switch to "beat $X revenue" only after a
  product type has >= 50 matured outcomes (configurable).
- Minimum sample size: don't refit until N hypotheses have matured. Below N,
  keep the default weights and have the report say "insufficient data".
- Shrinkage: move weights only partway toward each new fit, so one noisy week
  can't flip the model.
- POOLED learning: fit presentation effects (mockup_style, price point,
  personalization, bulk tier, title structure) across ALL listings. Pooling
  gives far more data than any single niche, so useful signal arrives weeks
  sooner.
- Model: simple grid search or logistic regression. Nothing fancier.
- Calibration: are high-scored hypotheses actually beating low-scored ones? If
  not, the report says LOUDLY that the model is broken.
- Strategy audit: the report also checks each of the six strategic advantages
  against the data (e.g. do personalized listings actually outsell
  non-personalized ones? do committed personas get repeat buyers?).
- Weekly output: new weights written to config with model_version bumped, and a
  one-page "what the model learned" report covering which features moved,
  which personas/niches were promoted, demoted, or killed and why, and which
  samples to order.

L8. REPORT
`mm report` prints: (a) status by storefront and persona, (b) top/bottom
performers, (c) spend vs revenue including listing fees and renewals,
(d) learning-loop + strategy-audit summary, (e) the approval queue,
(f) upcoming event lead windows, (g) winners awaiting a physical sample.

# HARD GUARDRAILS
- Secrets live in .env and are never committed; a pre-commit check enforces this.
- Every external call: timeout, retry with jitter, local cache with TTL.
- Cost guard: a global monthly spend ceiling in config, covering API calls,
  image generation, listing fees, renewals, and samples. Once it's exceeded,
  refuse paid calls and log the refusal.
- Nothing that creates a listing, spends money, or publishes happens without an
  approval record in decisions.
- Never delete rows. Soft-delete with status.
- Structured logs in ./logs/, with a run_id on every job.

# HOW TO WORK WITH ME
1. Start in plan mode. Produce the file tree, the SQLite schema, the
   interface signatures for every adapter, and the milestone breakdown. Wait for
   my approval. No implementation code in the first response.
2. Build ONE milestone at a time. At the end of each, run the tests, show the
   actual command output, and stop for review. Don't chain milestones.
3. Before adding any dependency, tell me what it's for and what the
   alternative is. Prefer the standard library and a few well-known packages.
4. Every module gets a docstring stating its contract and its failure modes.
5. Write tests before or alongside each module, not after. A milestone isn't
   done until its scoring/business logic has >= 80% test coverage.
6. When you can't verify something (an API's shape, a rate limit, a ToS clause,
   a license), stop and ask me. Don't guess confidently.
7. Commit after each milestone with a message that states what now works.

# BUILD ORDER + DEFINITION OF DONE
Calendar time is the scarcest resource: outcome data takes weeks to arrive.
So we publish early and build the sophisticated parts while listings age.

M0  Repo skeleton, config loader, DB + migrations, logging, secrets check.
    Done: `mm doctor` passes and prints environment status.
M1  L0 + L1 manual CSV importer + L1.7 seasonal calendar.
    Done: `mm ingest` loads my CSVs; `mm calendar` lists events whose lead
    windows open in the next 120 days.
M2  L4 compliance gate + tests.
    Done: it blocks a set of 20 trap terms I provide, and OCR catches text
    in images.
M3  L2 scoring (simple version) + allocator + tests.
    Done: `mm score` ranks 50 real seed terms with a breakdown I can argue with.
M4  Minimal production for Etsy digital downloads + personalized variants, with
    1 image provider, QA, prompt linting, and the human spot-check.
    Done: `mm build <id>` emits a QA-passed bundle.
M5  L5 listing writer + L6 Etsy/Printify publishing with approval gate and
    idempotency.
    Done: a listing I approved with one command is live on Etsy.
    >>> From here, listings start aging. Keep publishing weekly.
M6  L1 Etsy API source + L1.5 market intelligence + L1.6 review gaps +
    L1.8 gap scanner; second image provider; design fan-out; bulk/team
    listings; outcome ingestion.
    Done: new hypotheses carry review gaps and pattern data; outcomes ingest on
    a schedule.
M7  L7 learning loop + L8 report.
    Done: the weekly job produces a real (or correctly "insufficient data")
    weight update and a readable report from >= 2 weeks of outcomes.
M8  Pinterest pins + L1.9 authenticity engine + persona commitment flow +
    sample tracking.
    Done: winners get pins; one committed persona has a lexicon in use.
M9  KDP/Merch human-upload packaging.
    Done: `mm package-kdp <id>` emits a complete upload folder + checklist.

# FIRST ACTION
Enter plan mode and give me:
  1. The file tree.
  2. The full SQLite schema as SQL.
  3. Adapter interface signatures (Python type hints, no bodies).
  4. A proposed scoring.yaml with default weights and the reasoning for each.
  5. The 3 biggest risks in this build and how the architecture handles each.
  6. Which 3 personas + events you'd test first, given today's date, and why.
Then stop and wait.
