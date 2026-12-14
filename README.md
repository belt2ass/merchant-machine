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
- [ ] M5: listing writer + Etsy/Printify publishing + fulfillment queue
- [ ] M6–M12: see PLAN.md

`handmade/` holds the first products, made before the machine existed.
