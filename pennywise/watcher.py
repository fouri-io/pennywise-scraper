"""Fetching + matching.

Spirit's search page (search.scmd) is server-rendered by Reflektion/Sitecore
Search: the full result set is embedded directly in the HTML as a global JS
assignment, `var reflektionAPIResponseJson = {...}`. Because it's in the raw
HTML (not built by client-side JS), we don't need a browser at all — we fetch
with `curl_cffi` impersonating Firefox (to clear Spirit's Akamai bot check the
way plain `requests` can't) and pull the JSON straight out of the source.
"""
from __future__ import annotations

import json
import logging
import re
import urllib.parse

from .config import MatchRule

log = logging.getLogger("pennywise.watcher")

SEARCH_URL = (
    "https://www.spirithalloween.com/catalog/search.scmd"
    "?query={query}&utm_search_group=direct_search"
)

# Spirit appends this to the URL when its search redirects a high-confidence
# query straight to a single product page — an explicit "this IS the product"
# flag. Its presence alone is treated as a hit (we still run is_target on the
# product to confirm it's the one we're watching for).
_REDIRECT_FLAG = "utm_search_redirect=true"

_TITLE_RE = re.compile(r"<title>(.*?)</title>", re.S | re.I)
_TITLE_SUFFIX_RE = re.compile(r"\s*-\s*Spirithalloween\.com\s*$", re.I)


def build_url(query: str) -> str:
    return SEARCH_URL.format(query=urllib.parse.quote(query))


def _grab_object(html: str, marker_regex: str):
    """Find `marker_regex`, then return the JSON object/array that follows it,
    brace-matched from the first `{`/`[`. The value spans many lines and can
    contain `;`/quotes, so a line-bounded regex won't do. None if absent or
    unparseable.
    """
    m = re.search(marker_regex, html)
    if not m:
        return None
    start = m.end()
    while start < len(html) and html[start] in " \t\r\n":
        start += 1
    if start >= len(html) or html[start] not in "{[":
        return None
    open_c = html[start]
    close_c = "}" if open_c == "{" else "]"

    depth, in_str, esc = 0, False, False
    for j in range(start, len(html)):
        c = html[j]
        if in_str:
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                in_str = False
        elif c == '"':
            in_str = True
        elif c == open_c:
            depth += 1
        elif c == close_c:
            depth -= 1
            if depth == 0:
                try:
                    return json.loads(html[start : j + 1])
                except json.JSONDecodeError:
                    return None
    return None


def extract_response_json(html: str) -> dict | None:
    """The search-results page embeds the full result set as
    `var reflektionAPIResponseJson = {...}`."""
    return _grab_object(html, r"var reflektionAPIResponseJson\s*=\s*")


def products_from(data: dict) -> list[dict]:
    products: list[dict] = []
    for widget in data.get("widgets", []):
        products.extend(widget.get("content") or [])
    return products


def _title_name(html: str) -> str:
    m = _TITLE_RE.search(html)
    if not m:
        return ""
    return _TITLE_SUFFIX_RE.sub("", m.group(1).strip())


def is_product_redirect(url: str) -> bool:
    """True when the search redirected us to a single product page."""
    return _REDIRECT_FLAG in url or "/product/" in url


def parse_pdp(html: str, url: str) -> dict | None:
    """When a query is a high-confidence single match, Spirit redirects
    search.scmd straight to the product detail page (e.g. "valak animatronic"
    -> the Valak PDP). That page has no reflektionAPIResponseJson; its data
    lives in `dataStore.pageData`. Return a product dict in the SAME shape as a
    search result (so is_target / notify work unchanged), or None if this isn't
    a product page.

    The URL redirect flag alone qualifies as a product page — if dataStore ever
    fails to parse we still alert, using the <title> for the name and marking
    stock unknown, rather than silently missing the listing.
    """
    ds = _grab_object(html, r"\bdataStore\s*=\s*")
    pd = (ds.get("pageData") or {}) if isinstance(ds, dict) else {}
    page_type = (ds.get("page") or {}).get("pageType") if isinstance(ds, dict) else None

    if not (is_product_redirect(url) or page_type == "product"):
        return None

    pricing = (pd.get("pricing") or [{}])[0]
    inventory = pd.get("inventory") or []
    stock_known = bool(inventory)
    in_stock = any(i.get("onlineInventory") for i in inventory)

    return {
        "name": pd.get("title") or _title_name(html),
        "sku": pd.get("masterSKU"),
        "final_price": pricing.get("sale") or pricing.get("original"),
        "price": pricing.get("original"),
        # PDP exposes a per-variant boolean, not a count — 1/0 preserves the
        # ">0 means in stock" semantics the rest of the code relies on.
        "online_stock_quantity": 1 if in_stock else 0,
        "product_url": urllib.parse.urlparse(url).path,
        "license_display_name": pd.get("license") or "",
        "_source": "pdp",
        "_stock_known": stock_known,
    }


def fetch_products(session, query: str, *, retries: int = 1) -> list[dict]:
    """Fetch results for `query` with a curl_cffi session. Handles both page
    shapes: the normal search-results grid, or a redirect to a single product
    detail page. Retries once on a transient block/empty payload before raising
    — callers treat a raise as "this target failed this cycle", not fatal.
    """
    url = build_url(query)
    last_err: Exception | None = None

    for attempt in range(retries + 1):
        try:
            resp = session.get(url, timeout=30)
            resp.raise_for_status()
            html = resp.text

            # High-confidence single match -> redirected to the product page.
            pdp = parse_pdp(html, str(resp.url))
            if pdp is not None:
                return [pdp]

            # Otherwise the normal search-results grid.
            data = extract_response_json(html)
            if data is not None:
                return products_from(data)

            last_err = RuntimeError(
                "neither a product page nor search JSON found — bot check or layout change"
            )
        except Exception as e:  # noqa: BLE001 — retry on anything (network, HTTP, parse)
            last_err = e

        if attempt < retries:
            log.warning(
                "fetch %r attempt %d failed (%s) — retrying",
                query, attempt + 1, last_err,
            )

    assert last_err is not None
    raise last_err


def fetch_pdp_url(session, url: str, *, retries: int = 1) -> list[dict]:
    """Fetch a known product page directly and return it as a one-item product
    list (same shape as a search result). Used when a target has a fixed `url`
    — the authoritative, live-rendered inventory for a SKU we already know,
    independent of how search happens to rank/redirect it. Raises on failure
    (caller may fall back to search)."""
    last_err: Exception | None = None
    for attempt in range(retries + 1):
        try:
            resp = session.get(url, timeout=30)
            resp.raise_for_status()
            pdp = parse_pdp(resp.text, str(resp.url))
            if pdp is not None:
                return [pdp]
            last_err = RuntimeError("product page not recognized (removed or layout change)")
        except Exception as e:  # noqa: BLE001 — retry on anything
            last_err = e
        if attempt < retries:
            log.warning("direct fetch %s attempt %d failed (%s) — retrying",
                        url, attempt + 1, last_err)
    assert last_err is not None
    raise last_err


def is_target(product: dict, rule: MatchRule) -> bool:
    name = (product.get("name") or "").lower()
    license_ = (product.get("license_display_name") or "").lower()

    if not all(term in name for term in rule.name_all):
        return False

    name_hit = any(term in name for term in rule.name_any)
    license_hit = license_ in rule.license_any if rule.license_any else False
    return name_hit or license_hit


def stock_qty(product: dict) -> int:
    try:
        return int(product.get("online_stock_quantity") or 0)
    except (TypeError, ValueError):
        return 0


def sku_of(product: dict) -> str:
    return str(product.get("sku") or product.get("id") or product.get("name") or "?")


def stock_state(product: dict) -> str:
    """'in' / 'oos' / 'unknown'. A PDP with no parseable inventory is 'unknown'
    (we couldn't tell), distinct from a confirmed out-of-stock."""
    if product.get("_source") == "pdp" and not product.get("_stock_known"):
        return "unknown"
    return "in" if stock_qty(product) > 0 else "oos"


def state_key(product: dict) -> str:
    """Dedup key combining SKU *and* stock state, so a product that first
    appears out-of-stock ("coming soon") and later flips to in-stock produces a
    NEW key — i.e. we alert again on the OOS->in-stock transition, not just on
    first appearance. Without this, the first (coming-soon) ping would mark the
    SKU seen and silence the in-stock ping that actually matters."""
    return f"{sku_of(product)}:{stock_state(product)}"


def name_of(product: dict) -> str:
    return product.get("name") or "Unknown product"
