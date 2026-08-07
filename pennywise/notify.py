"""Push notifications via ntfy.sh.

One HTTP POST to `https://<server>/<topic>` becomes a push on every device
subscribed to that topic — no account, no API key, send-only. The message body
is the POST data; title / click-action / tags / priority ride along as headers.

Header values must stay ASCII (HTTP headers are latin-1), so emoji live in the
UTF-8 body, not in the Title header; the `Tags` header uses emoji *shortcodes*
(e.g. "clown_face") which ntfy renders as an icon on the notification.
"""
from __future__ import annotations

import logging

import requests

from . import watcher

log = logging.getLogger("pennywise.notify")

_BASE = "https://www.spirithalloween.com"


def _ascii_header(value: str) -> str:
    """HTTP headers must be latin-1; em-dashes/emoji/etc. aren't. Coerce to a
    safe ASCII form so a stray unicode char in a title can never crash a send
    (it would raise UnicodeEncodeError deep in the HTTP layer, bypassing the
    RequestException handling below)."""
    return value.encode("ascii", "replace").decode("ascii")


def send_message(
    server: str,
    topic: str,
    message: str,
    *,
    title: str | None = None,
    click: str | None = None,
    tags: str | None = None,
    priority: int | None = None,
    timeout: int = 15,
) -> bool:
    """POST a notification; return True on success. Network/HTTP errors are
    logged, not raised, so a flaky push never crashes a check cycle.
    """
    headers: dict[str, str] = {}
    if title:
        headers["Title"] = _ascii_header(title)
    if click:
        headers["Click"] = _ascii_header(click)
    if tags:
        headers["Tags"] = _ascii_header(tags)
    if priority:
        headers["Priority"] = str(priority)
    try:
        resp = requests.post(
            f"{server.rstrip('/')}/{topic}",
            data=message.encode("utf-8"),
            headers=headers,
            timeout=timeout,
        )
        resp.raise_for_status()
        return True
    except requests.RequestException as e:
        log.warning("ntfy send failed: %s", e)
        return False


def _product_url(product: dict) -> str:
    path = product.get("product_url") or ""
    if not path:
        return ""
    return _BASE + path if path.startswith("/") else path


def _stock_text(product: dict) -> str:
    qty = watcher.stock_qty(product)
    if product.get("_source") == "pdp":
        # A product page gives an in-stock boolean, not a count (and sometimes
        # nothing, if dataStore didn't parse) — don't show a misleading "(1)".
        if not product.get("_stock_known"):
            return "stock unknown — check the listing"
        return "✅ IN STOCK" if qty > 0 else "⚠️ listed but OUT of stock"
    return f"✅ IN STOCK ({qty})" if qty > 0 else "⚠️ listed but OUT of stock"


def send_match(server: str, topic: str, label: str, product: dict) -> bool:
    name = watcher.name_of(product)
    price = product.get("final_price") or product.get("price") or "?"
    url = _product_url(product)
    state = watcher.stock_state(product)

    # Title + tags make the in-stock alert unmistakable vs. the coming-soon one.
    if state == "in":
        title = f"{label}: IN STOCK NOW at Spirit!"
        tags = "rotating_light,clown_face"
    elif state == "oos":
        title = f"{label}: listed (coming soon, not buyable yet)"
        tags = "hourglass_flowing_sand,clown_face"
    else:
        title = f"{label} spotted at Spirit — check stock"
        tags = "clown_face"

    body = f"{name}\n${price} — {_stock_text(product)}"
    return send_message(
        server,
        topic,
        body,
        title=title,
        click=url or None,
        tags=tags,
        priority=5,   # max — this is the whole point of the watcher
    )


def send_startup(
    server: str,
    topic: str,
    *,
    ok: bool,
    target_label: str,
    detail: str,
    watch_count: int,
    interval_label: str,
) -> bool:
    """Push the startup self-test result: a confirmation that fetch+match+notify
    all work, or a warning if the control product failed."""
    if ok:
        title = "Pennywise watcher started - self-test OK"
        body = (
            f"✅ Pipeline healthy. Control '{target_label}' matched:\n{detail}\n\n"
            f"Now watching {watch_count} target(s) every {interval_label}."
        )
        return send_message(server, topic, body, title=title, tags="white_check_mark", priority=3)

    title = "Pennywise watcher started - SELF-TEST FAILED"
    body = (
        f"⚠️ Control '{target_label}' check failed:\n{detail}\n\n"
        "The watcher is running, but fetching/matching may be broken — it might "
        "not detect a real listing. Check the logs."
    )
    return send_message(server, topic, body, title=title, tags="warning", priority=5)


def send_heartbeat(server: str, topic: str, summary: list[dict]) -> bool:
    """summary entries: {label, products, matches, ok}. `ok=False` => fetch failed."""
    lines = []
    for s in summary:
        if not s["ok"]:
            lines.append(f"• {s['label']}: ⚠️ check failed")
        else:
            lines.append(f"• {s['label']}: {s['matches']} match / {s['products']} results")
    body = "\n".join(lines) if lines else "no targets checked"
    return send_message(
        server,
        topic,
        body,
        title="Pennywise watcher alive",
        tags="white_check_mark",
        priority=2,   # low — informational, shouldn't buzz
    )
