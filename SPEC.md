# Spirit Halloween Pennywise Animatronic Watcher — Project Spec

## Goal

Notify me (push to phone) the moment a **Pennywise animatronic** is listed on
spirithalloween.com, and tell me whether it's actually in stock. As of this
writing no such product exists yet — the site's search fuzzy-matches "pennywise"
and "animatronic" separately — so the job is to detect the product **appearing**
in search results, not to track a SKU we already know.

Runs unattended, hourly, in the cloud (free), and pings only once per new match.

## Status: working v1 exists

Two files are already built and verified against the live page:

- `spirit_watch.py` — the checker (Playwright + ntfy notification)
- `watch.yml` — GitHub Actions workflow (hourly cron + state persistence)

This spec documents how they work and what's left to do, so Claude Code can
continue from here.

## Key technical finding (the crux)

The search results page is **server-rendered**. The entire result set is embedded
in the HTML as a global JS variable — there is no separate JSON API to call and no
need to parse product-card HTML.

- URL: `https://www.spirithalloween.com/catalog/search.scmd?query=pennywise+animatronic&utm_search_group=direct_search`
- Primary source: `window.reflektionAPIResponseJson`
- Slimmer mirror: `window.PLPdataStore`
- Backend is Reflektion / Sitecore Search (keys `rfk_id`, `rfkid_7`).

There's also a POST beacon to `send_reflektions_event.scmd` (`action:"view"` with
a list of entity IDs). **It is a tracking beacon, not a data source** — the browser
sends it; it returns nothing useful. Ignore it. The embedded JSON is the signal.

The site sits behind Akamai bot protection (mPulse / go-mpulse.net), so a plain
`requests` GET will likely hit a challenge/403. Use a headless browser. Headless
Chromium with a realistic UA/viewport clears it reliably.

### How to read it
```python
data = page.evaluate("() => window.reflektionAPIResponseJson || null")
products = []
for widget in data["widgets"]:
    products.extend(widget.get("content", []) or [])
```

## Data shape

`window.reflektionAPIResponseJson`:
- `widgets[]` — first widget's `content[]` is the product array
- `total_item` (e.g. 130), `total_page` (e.g. 3), `limit` (48 per page)

Each product object in `content[]` includes:

| field | meaning |
|---|---|
| `name` | display name, e.g. "6 Ft 2 In Art the Clown Animatronic - Terrifier" |
| `sku` / `id` | stable product id (use as dedupe key) |
| `product_group` | groups variants |
| `price` / `final_price` | list / current price (strings) |
| `online_stock_quantity` | **live stock count** (int) — 0 = listed but OOS |
| `product_url` | path, prefix with `https://www.spirithalloween.com` |
| `image_url` | thumbnail |
| `license_display_name` | e.g. "It", "Pennywise", "Terrifier" (often absent) |
| `category_names` | e.g. ["Animatronics", "View All Décor"] |

## Architecture

Three concerns, deliberately separated:

1. **Build** — done with Claude Code (this repo). Plain Python script.
2. **Run** — GitHub Actions scheduled cron. Free, cloud-hosted, no always-on
   machine. Alternative: any cron host / a Raspberry Pi.
3. **Notify** — ntfy.sh. One HTTP POST → push notification on the phone. No
   account, no API key. Pick a long unguessable topic and subscribe in the app.

State (`state.json`, list of `seen_skus`) is persisted so you're alerted only on
the absent→present transition for each new SKU, not every run.

## Match logic

A product is "the thing we're waiting for" when:
- its `name` contains **"animatronic"**, AND
- its `name` contains **"pennywise"** OR its `license_display_name` is **"It"** or **"Pennywise"**.

Important subtlety (already fixed): do **not** test `"it"` as a name substring —
it false-matches "S**it**ting Scarecrow Animatronic". Restrict `"it"` to the
license field. Verified against the live 48-product page: 0 false positives, and
a hypothetical "6 Ft Pennywise Animatronic - It" correctly matches.

`online_stock_quantity > 0` distinguishes "listed AND buyable" from "listed but
out of stock" — the alert reports which.

## Setup

```bash
pip install playwright requests
playwright install chromium

# local test (0 matches today is the correct, expected result):
NTFY_TOPIC=spirit-pennywise-watch-CHANGE-ME python spirit_watch.py
```

For the cloud runner: put `spirit_watch.py` at repo root, `watch.yml` under
`.github/workflows/`, and add `NTFY_TOPIC` as a repo Actions secret. The workflow
runs hourly, commits `state.json` back, and supports manual "Run workflow".

## Open items / next steps for Claude Code

1. **Pagination** — current matcher only reads page 1 (48 of ~130 results). A real
   Pennywise animatronic would rank near the top, so page 1 is probably enough,
   but optionally loop pages 2–3 (the page uses `limit`/`offset`; confirm whether
   the embedded JSON paginates on a query param or requires interaction).
2. **Stock-only mode** — optionally add a config flag to alert only when
   `online_stock_quantity > 0` (vs. on first appearance regardless of stock).
3. **Multiple queries / products** — generalize config to watch several
   search terms or target items, not just one.
4. **Resilience** — handle the occasional Akamai block gracefully (retry once,
   don't crash the run); consider a heartbeat so silence ≠ "it broke."
5. **Richer notifications** — include the thumbnail image in the ntfy push.
6. **Tests** — add a tiny unit test for `is_target()` using saved sample product
   dicts (the false-positive case is the one that matters).

## Caveats

- Scraping is mildly against the site's stated bot preferences; keep it to hourly,
  single-threaded, realistic UA. Don't hammer it.
- Page structure could change; the script raises if `reflektionAPIResponseJson`
  is missing rather than silently passing.
- ntfy topics are public to anyone who knows the name — use a random one.