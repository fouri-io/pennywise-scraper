# pennywise-scraper

Watches Spirit Halloween's search for configured animatronics (e.g. a
**Pennywise** animatronic, which doesn't exist yet) and sends a phone push the
first time a new match appears — reporting whether it's actually in stock.

Runtime model mirrors the sibling `golfbot`: one long-running process that
self-schedules with APScheduler, kept awake under `caffeinate -i` on the Mac
mini. State is a local flat file (`data/state.json`); no cloud, no cron.

The fetch uses **`curl_cffi`** impersonating Firefox's TLS fingerprint — the
result set is embedded in the page source as `var reflektionAPIResponseJson`,
so no headless browser is needed; we pull the JSON straight out of the HTML.

See [SPEC.md](SPEC.md) for the original design notes.

## Setup

```bash
python3.12 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"

cp .env.example .env     # then set NTFY_TOPIC
```

Notifications use **ntfy.sh** — no account or API key. Pick a long, unguessable
topic string, put it in `.env` as `NTFY_TOPIC`, then subscribe to that same
topic in the [ntfy app](https://ntfy.sh/app) (or open `https://ntfy.sh/<topic>`
in a browser). Anyone who knows the topic can read your alerts, so make it
random — e.g. `spirit-pennywise-watch-7f3a9c2b1d4e`.

## What we're hunting

Targets live in [`config.yaml`](config.yaml) and are fully editable. Each has a
`role`:

- **`watch`** — a real target; fires an alert when a new match appears.
  - `pennywise` — the real watch. Matches 0 products until one is listed.
- **`control`** — a known-live product used only for self-testing the pipeline
  (the startup test + `check --target <key>`); **never fires alerts** in the
  scheduled loop, so you don't get pinged about products that already exist.
  - `art_the_clown` — exercises the normal search-results path.
  - `valak` — redirects straight to a product page (the PDP path); also the
    default startup self-test.

Add your own by copying a target block and editing `query` + the `match` rules.

### Startup self-test

On `run`, before the watch loop starts, the watcher fetches the `startup_test`
control (Valak by default) and pushes a **"self-test OK"** confirmation that
fetch + match + notify all work — or a ⚠️ warning if the control fails. So every
restart gives you a positive "pipeline healthy" signal, not just silence.
Configure under `startup_test:` in `config.yaml` (`enabled`, `target`).

## Usage

```bash
# Run all targets once, send real notifications, update state:
python -m pennywise check

# Dry run — print what WOULD notify, send nothing, touch no state:
python -m pennywise check --dry-run

# Test a single target (great for positive/negative checks):
python -m pennywise check --target art_the_clown --dry-run   # expect a match
python -m pennywise check --target pennywise     --dry-run   # expect 0 matches

# Start the long-running watcher (hourly). Wrap with caffeinate on a Mac so
# macOS never idle-sleeps the process:
caffeinate -i python -m pennywise run
```

## Tests

```bash
pytest        # matcher unit tests, incl. the false-positive guards
```
