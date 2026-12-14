# Merchant Machine

Local-first engine that runs a portfolio of print-on-demand and digital-product
storefronts (Etsy, Amazon KDP/Merch, Walmart, and more), learns which niches
win, and spends effort on the winners. See `PLAN.md` for the full design and
`merchant_machine_prompt.md` for the build brief.

## Setup (on your own computer)

```bash
git clone https://github.com/belt2ass/merchant-machine
cd merchant-machine
pip install -e ".[dev]"
mm init      # creates folders + database, installs the secrets guard
mm doctor    # health check
```

Then copy `.env.example` to `.env` and add API keys as you get them. Never
commit `.env`; the pre-commit hook blocks it.

Set `paths.backup_dir` in `config/settings.yaml` to a synced folder (iCloud
Drive, Google Drive, Dropbox) and run `mm backup` weekly. The database *is*
the business's memory.

## Commands (so far)

| Command | What it does |
|---|---|
| `mm init` | Create folders, apply database migrations, install git hook |
| `mm doctor` | Check everything is healthy |
| `mm backup` | Snapshot the database (customer text purged) |
| `mm restore FILE` | Restore a snapshot |
| `mm ingest FILE.csv` | Import keyword/market data (eRank, Everbee, Helium 10, or `templates/niches_template.csv`) |
| `mm niches` | List niches and their latest data |
| `mm check "text"` | Compliance gate: blocks trademarks, franchises, misleading claims (`--file` for many lines, `--image` for pictures) |
| `mm flags` / `mm override` | Review flags; clear one only with a recorded human reason |
| `mm score` | Rank niches with a breakdown: demand, competition, margin, timing, risk |
| `mm plan --hours 10` | This week's design hours, split across the best niches |
| `mm propose NICHE_ID --product kdp_activity --theme valentines` | Turn a niche into a product idea. Needs a passing score, or `--reason "..."` (recorded). Checks margin and compliance first |
| `mm build HYP_ID [--names names.txt]` | Make the files (PDFs, listing images, KDP upload folder), then QA + compliance + OCR them |
| `mm hypotheses` | Every product idea and where it stands (approved_build / built / qa_failed / blocked) |

| `mm list HYP_ID [--personalized]` | Write the Etsy listing (title, 13 tags, description), compliance-check it |
| `mm listing ID` / `mm listings` | Read a listing in full / see all of them |
| `mm approve ID --reason "..."` | **Your** sign-off for that exact listing. Any change to the copy or files needs a new one |
| `mm publish ID` | Dry run: shows exactly what would be sent. Add `--live` to send it to Etsy |
| `mm etsy connect` / `status` / `taxonomy "cards"` | Link your Etsy shop (once), check it, find category ids |
| `mm orders pull` → `render ID` → `approve ID` → `sent ID` | Personalized orders: fetch, print the names, you check, you send |

| `mm research [NICHE_ID ...] [--reviews 5]` | Etsy market data: competition, prices, what top listings have in common (off until you confirm Etsy's API terms) |
| `mm intel NICHE_ID` | The research in plain words: price, formats, angles, how old the winners are, what buyers complain about |
| `mm gaps NICHE_ID --file reviews.txt` | Find complaints in competitor reviews you pasted (one per line); works with no API at all |
| `mm outcomes` / `pull` / `import FILE` / `add LISTING --views N` | How each live listing is doing. Etsy's API has no views: add them from Shop Stats (`templates/outcomes_template.csv`) |
| `mm fanout HYP_ID [--create]` | A winner (3+ orders) becomes every other product + grade/school packs. Built only; each listing still needs your OK |
| `mm propose ... --bulk grade` | Personalized cards for a whole grade (120 names, $12.99) or school (400, $29.99) |

Competitor research learns *patterns* ("60% of winners are personalized, median $4.99"), never anyone's titles,
tags or images, and the code that makes products can't read it (a test enforces that). Scoring now combines the
newest value of each number across sources, so your eRank demand + Etsy's competition score together.

### Before the first `mm publish --live`
1. Etsy approves your API app (etsy.com/developers). Put the **keystring** and **shared secret** in `.env`
   as `ETSY_API_KEY` and `ETSY_SHARED_SECRET`.
2. On the app page, add the redirect URI from `config/settings.yaml` (`https://localhost/mm-callback`).
3. `mm etsy connect` and follow the two steps it prints.
4. `mm etsy taxonomy "greeting cards"` (and "puzzles", "party games") → put the ids in `config/listing.yaml`.
5. Read Etsy's Creativity Standards, check the `disclosure` text in `config/listing.yaml`, set
   `disclosure_confirmed: true`.

What publishing checks, every time, before anything reaches Etsy: your approval of that exact listing, no open
compliance flags, disclosure confirmed, category set, the daily cap, the monthly spend ceiling ($0.20 fee), files
present and under 20 MB. A failed publish resumes where it stopped and never creates a second Etsy listing.
Etsy facts the code relies on (and the few it couldn't verify) are in `docs/etsy_api_notes.md`.

Products: `digital_cards`, `digital_word_search`, `digital_bingo` (Etsy instant downloads) and `kdp_activity`
(a 48-page KDP paperback: interior.pdf, cover.pdf, metadata.json and a CHECKLIST.md you follow when uploading by hand).
Themes live in `config/themes/` (valentines, st_patricks, easter, nurses_week). Set `shop.name` in
`config/settings.yaml` to the name you want printed on KDP covers.
| `mm calendar` | Events whose listing windows are open or opening soon (`--all` for every event) |

## Status

- [x] M0: skeleton, config, database, logging, secrets guard, backups, doctor
- [x] M1: CSV ingest + seasonal calendar
- [x] M2: compliance gate
- [x] M3: scoring + weekly allocator
- [x] M4: digital downloads + KDP books + QA
- [x] M5: listing writer + Etsy publishing + personalized-order queue (Printify waits for physical products)
- [x] M6: Etsy market research + patterns + review gaps + outcomes + fan-out + bulk packs
- [ ] M7–M12: see PLAN.md

`handmade/` holds the first products, made before the machine existed.
