# Zonaprop Crawler / daily tracker

This repository started as a small Python scraper for [Zonaprop](https://www.zonaprop.com.ar/)
and now also runs as a **daily tracker**:

1. **NEW mode** — sort a named search by most recent publication, open only
   unknown listings, extract full details.
2. **LIVENESS mode** — walk every results page, collect posting IDs (and card
   prices), and mark stored listings as delisted when they disappear.

There is no public Zonaprop API, so both modes read the public HTML.
Results are stored in **Google BigQuery**. Daily reports are written to
BigQuery and to a **GCS bucket**.

The original one-shot JSON export is still available as `python main.py`.

VM provisioning and scheduling are intentionally left for a later change.

## Features

- Config-driven named searches (`config/searches.yaml`).
- Two crawl modes per search, as above.
- Random 3–7 second delay before each request (original anti-bot pacing).
- Simple retries on failed fetches.
- Headed Chromium via Playwright, because Cloudflare currently challenges
  plain `requests` and headless browsers.
- BigQuery tables for listings, daily observations, crawl runs and reports,
  plus a `listing_status` view.
- `--dry-run` writes local JSON instead of talking to GCP.

## Requirements

- Python 3.9+
- For live fetches: Chromium/Chrome and a display (`xvfb-run` on a server)

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
playwright install --with-deps chromium
```

## Configuration

Edit `config/searches.yaml`.

Search 1, `compra-depto`, is enabled:

- venta / departamentos and PH (`types: [departamentos, ph]`)
- Núñez, Saavedra, Las Cañitas, Palermo, Villa Crespo, Colegiales
- 3 or 4 ambientes
- at least 80 m² cubiertos (`m2_min: 80`, `m2_type: cubiertos`; `m2_max` optional)
- USD 250,000–360,000
- NEW mode only: published since yesterday (`published_within: 2` → `publicado-hace-menos-de-2-dias`)

A second search is left as a commented placeholder.

Environment variables:

| Variable | Purpose |
| --- | --- |
| `GCP_PROJECT` or `GOOGLE_CLOUD_PROJECT` | BigQuery / GCS project |
| `BQ_DATASET` | Dataset name (default `zonaprop`) |
| `GCS_BUCKET` | Reports bucket |
| `ZONAPROP_CONFIG` | Optional path to the YAML file |

On GCP, credentials come from Application Default Credentials
(for example the VM's attached service account). Do not put a JSON key
in the repository.

## Usage

### Daily tracker

```bash
# Production, with ADC
xvfb-run -a python -m zonaprop run --search all --mode all

# Only new listings
xvfb-run -a python -m zonaprop run --search compra-depto --mode new

# Only liveness
xvfb-run -a python -m zonaprop run --search compra-depto --mode liveness

# Local test, no BigQuery/GCS
xvfb-run -a python -m zonaprop run --search compra-depto --mode new --dry-run --max-pages 1
```

`--dry-run` stores state under `storage/local/` and reports under
`storage/reports/`.

Create BigQuery tables without crawling:

```bash
python -m zonaprop init-bq
```

Exit codes: `0` ok, `1` unexpected error, `2` config, `3` blocked/empty
fetch, `4` partial liveness crawl, `5` storage/report write failure.

### Original scraper

```bash
xvfb-run -a python main.py \
  --max_pages 2 \
  --output zonaprop_listings.json \
  --url "https://www.zonaprop.com.ar/casas-departamentos-ph-alquiler-caballito.html"
```

## BigQuery model

Dataset: `zonaprop` (configurable).

**`listings`** — one row per `(search_name, listing_id)` with full details:
id, search, url, title, barrio, address, price, currency, expensas, m²,
ambientes, dormitorios, baños, cochera, antigüedad, publisher, publication
date, photo, `property_type`, description, `scraped_at`, `first_seen`, `last_seen`, `delisted_date`.
The cover photo is taken from the search card as a full `https` URL.
Seen/delist fields are UTC timestamps. Startup adds missing columns and
migrates older DATE columns to TIMESTAMP.

**`listing_observations`** — daily snapshot:
`observation_date`, `listing_id`, `search_name`, `live`, `price`, `currency`,
`crawl_mode`, `observed_at`.

**`crawl_runs`** — success/failure and page counts for each mode.

**`daily_reports`** — `report_date`, `search_name`, `markdown`, `json_payload`,
`gcs_uri`.

**`listing_status`** (view) — current status, including `days_on_market`.

Writes use MERGE / upsert so re-running the same day does not duplicate rows.

Delisting rules:

- A listing is marked delisted only after a **complete** liveness crawl.
- If any page fails, missing IDs are **not** treated as delisted.
- `delist_after_missing_runs` (default `1`) can require several consecutive
  misses. `delisted_date` is the first day it was missing.

Liveness is scoped to the named search. If a listing leaves the search
filters (for example the price moves above USD 360,000), it is treated as
not live **for that search**.

## Daily report

Each run writes Markdown and JSON with only that day's new listings, even when there are zero. Delisting and price changes stay in BigQuery and are not included in the daily report.

In production the report is stored in:

- BigQuery `daily_reports`
- `gs://<GCS_BUCKET>/reports/YYYY-MM-DD.md`
- `gs://<GCS_BUCKET>/reports/YYYY-MM-DD.json`

`--dry-run` writes the same files locally under `storage/reports/`.

## Project structure

```text
main.py                     # Original one-shot JSON scraper
zonaprop/                   # python -m zonaprop ...
config/searches.yaml        # Named searches and GCP defaults
src/
  models.py                 # Listing dataclass
  repositories.py           # Zonaprop HTML parsing
  scraper_manager.py        # Original multi-page loop
  services.py               # Fetch client, random delays, retries
  utils.py                  # Text/HTML helpers
  url_builder.py            # Search URL + pagination
  config.py                 # YAML + env
  storage.py                # BigQuery / local dry-run / GCS
  tracker.py                # NEW and LIVENESS modes
  reports.py                # Markdown + JSON daily report
other scripts/              # Telegram / notebook helpers (unchanged)
```

## Anti-bot notes

- The original random wait (3–7 seconds) is still applied before every fetch.
- Failed fetches are retried a few times.
- `requests` and headless Chromium currently receive a Cloudflare challenge
  (`403` / "Just a moment...").
- The tracker therefore uses **headed** Chromium. On a server this runs under
  `xvfb-run`.
- Datacenter IPs can still be challenged. If a run exits with code 3, check
  the logs before trusting liveness/delist results.

## Limitations

- Selectors follow Zonaprop's current `data-qa` attributes. If the layout
  changes, update `ZonapropRepository`.
- NEW mode stops when a full results page contains only already-known IDs.
  It does not stop at the first known ID, because Zonaprop pins
  "Super destacado" cards at the top.
- First NEW run for a search treats every listing as new and will open many
  detail pages. Later daily runs should only touch the first pages.
- This project is for personal tracking. Respect Zonaprop's terms of use.

## Telegram helpers

The scripts under `other scripts/` are unchanged. Keep tokens in environment
variables, not in source.
